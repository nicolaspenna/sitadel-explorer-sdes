"""Client d'interrogation à la volée des fichiers Majic personnes morales (version unifiée, data.gouv.fr).

Utilise DuckDB + httpfs (HTTP Range requests) sur les deux fichiers Parquet nationaux triés par `code_insee` :
- `parcelles_personnes_morales_latest.parquet`
- `locaux_personnes_morales_latest.parquet`

Aucun téléchargement global des 560 Mo : chaque requête ne lit que le row-group de la commune (~0,2 à 1 s).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import httpx

from app.clients.inpi_parser import build_company_links
from app.core.cache import DiskCache, TTLCache
from app.core.config import (
    CACHE_DIR,
    FPMU_CACHE_TTL_SECONDS,
    FPMU_DATASET_URL,
    FPMU_LOCAUX_FALLBACK_URL,
    FPMU_LOCAUX_RESOURCE_ID,
    FPMU_PARCELLES_2019_FALLBACK_URL,
    FPMU_PARCELLES_2019_RESOURCE_ID,
    FPMU_PARCELLES_FALLBACK_URL,
    FPMU_PARCELLES_RESOURCE_ID,
)
from app.core.utils import clean_siren

logger = logging.getLogger(__name__)

_NUMERIC_SIREN_RE = re.compile(r"^\d{9}$")
_PARCEL_14_RE = re.compile(r"^(\d[\dAB]\d{3})(\d{3})([A-Z0-9]{2})(\d{4})$")
_URL_RESOLVE_TTL_SECONDS = 86400.0
_CACHE_NAMESPACE = "parcel_owners_pm"
_MAX_PARCELS_PER_CALL = 3

# Expansion parent PLM -> arrondissements (FPMU stocke 75101..75120, 69381..69389, 13201..13216)
_PLM_EXPANSION: dict[str, tuple[str, ...]] = {
    "75056": tuple(f"75{i:03d}" for i in range(101, 121)),
    "69123": tuple(f"69{i:03d}" for i in range(381, 390)),
    "13055": tuple(f"13{i:03d}" for i in range(201, 217)),
}

_PLM_ARR_TO_PARENT: dict[str, str] = {
    arr: parent for parent, arrs in _PLM_EXPANSION.items() for arr in arrs
}


_DROIT_GESTIONNAIRE = frozenset({"S", "G", "Z"})
_DROIT_DEMEMBREMENT = frozenset({"U", "N"})
_DROIT_BAIL_SPECIAL = frozenset({"E", "B", "R", "V", "W", "A", "O"})


def classify_droit_group(
    code_droit: str | None,
    forme_juridique: str | None = None,
    forme_juridique_abregee: str | None = None,
    groupe_personne_code: str | None = None,
) -> str:
    """Classe un droit Majic officiel en `pleine_propriete`, `demembrement`, `gestionnaire` ou `bail_special`.

    - `gestionnaire` : codes DGFiP S (Syndic), G (Gérant/mandataire/gestionnaire), Z (Gestion État),
      syndicat de copropriété (FJ 9110 / SYCO), ou groupe_personne_code '7' (copropriétaires).
    - `demembrement` : codes DGFiP U (Usufruitier), N (Nu-propriétaire).
    - `bail_special` : E (Emphytéote), B/R (Bail à construction), V/W (Bail à réhabilitation), A, O.
    - `pleine_propriete` : P (Propriétaire), H (Transparence fiscale), C (Fiduciaire).
    """
    cd = (str(code_droit).strip().upper() if code_droit is not None else "")
    fj = (str(forme_juridique).strip() if forme_juridique is not None else "")
    abr = (str(forme_juridique_abregee).strip().upper() if forme_juridique_abregee is not None else "")
    grp = (str(groupe_personne_code).strip() if groupe_personne_code is not None else "")

    if cd in _DROIT_GESTIONNAIRE or fj == "9110" or abr == "SYCO" or grp == "7":
        return "gestionnaire"
    if cd in _DROIT_DEMEMBREMENT:
        return "demembrement"
    if cd in _DROIT_BAIL_SPECIAL:
        return "bail_special"
    return "pleine_propriete"


def classify_owner_category(
    forme_juridique: str | None,
    forme_juridique_abregee: str | None = None,
    groupe_personne_code: str | None = None,
) -> str:
    """Classe une personne morale Majic en `sci`, `sccv`, `societe` ou `public`.

    NB : dans la nomenclature DGFiP Majic, `groupe_personne_code = '0'` signifie
    'personnes morales non remarquables' (sociétés privées SAS/SARL/SA) et NON public.
    """
    fj = (str(forme_juridique).strip() if forme_juridique is not None else "")
    abr = (str(forme_juridique_abregee).strip().upper() if forme_juridique_abregee is not None else "")
    grp = (str(groupe_personne_code).strip() if groupe_personne_code is not None else "")

    if fj == "6541":
        return "sccv"
    if fj == "6540" or abr == "SCI":
        return "sci"
    if grp in ("1", "2", "3", "4", "5", "9") or fj.startswith(("4", "7", "9")):
        return "public"
    if fj.startswith(("5", "6")):
        return "societe"
    return "societe"


def _build_parcel_ids(
    code_insee: str,
    prefixe: str | None,
    section: str | None,
    numero_parcelle: int | str | None,
) -> tuple[str, str | None] | None:
    """Construit `(parcel_id_exact, etalab_alt_id)` à 14 caractères pour le cadastre vectoriel."""
    insee = (code_insee or "").strip().upper()
    _, sec = _normalize_section_for_fpmu(section)
    num = _normalize_numero_int(numero_parcelle)
    if not (insee and sec and num):
        return None
    insee5 = f"{insee[:2]}{insee[-3:]}" if len(insee) == 6 else insee
    pfx_clean = (prefixe or "").strip()
    pfx3 = pfx_clean.zfill(3) if (pfx_clean and pfx_clean.isdigit() and pfx_clean != "000") else "000"
    sec2 = f"0{sec}" if len(sec) == 1 else sec
    exact_id = f"{insee5}{pfx3}{sec2}{num:04d}"
    parent = _PLM_ARR_TO_PARENT.get(insee5)
    alt_id = f"{parent}{pfx3}{sec2}{num:04d}" if parent else None
    return exact_id, alt_id


def _normalize_section_for_fpmu(raw_section: str | None) -> tuple[str | None, str | None]:
    """Normalise une section cadastrale vers `(prefixe_opt, section_fpmu)`.

    Dans FPMU, les sections 1 lettre sont stockées sans zéro initial (`"A"`, `"F"`),
    les sections 2 lettres telles quelles (`"AE"`, `"ZB"`).
    """
    if not raw_section:
        return None, None
    s = re.sub(r"\s+", "", str(raw_section).strip().upper())
    if not s:
        return None, None

    prefix: str | None = None
    if len(s) == 5 and s[:3].isdigit():
        prefix = None if s[:3] == "000" else s[:3]
        s = s[3:]
    elif len(s) == 4 and s[:2].isdigit():
        prefix = None if s[:2] == "00" else f"0{s[:2]}"
        s = s[2:]

    if len(s) == 2 and s[0] == "0" and s[1].isalpha():
        s = s[1]
    elif len(s) == 1 and s.isdigit():
        return prefix, None

    if not re.match(r"^[A-Z0-9]{1,2}$", s):
        return prefix, None
    return prefix, s


def _normalize_numero_int(raw_num: str | int | None) -> int | None:
    if raw_num is None or isinstance(raw_num, bool):
        return None
    if isinstance(raw_num, int):
        return raw_num if raw_num > 0 else None
    txt = str(raw_num).strip()
    if not txt:
        return None
    m = re.search(r"(\d+)", txt)
    if not m:
        return None
    val = int(m.group(1))
    return val if val > 0 else None


def _build_insee_candidates(comm_code: str) -> tuple[str, list[str]]:
    """Construit `(departement, code_insee_candidates)` compatible avec les conventions FPMU."""
    c = comm_code.strip().upper()
    if c.startswith(("971", "972", "973", "974", "976")):
        dep = c[:3]
        cands = [c]
        if len(c) == 5:
            # FPMU stocke parfois 6 caractères en DOM (ex. 971118 / 974401)
            cands.append(f"{dep}{c[2:]}")
        return dep, list(dict.fromkeys(cands))

    dep = c[:2]
    if c in _PLM_EXPANSION:
        return dep, list(_PLM_EXPANSION[c]) + [c]
    return dep, [c]


def parse_parcel_ref(
    *,
    parcel_id: str | None = None,
    comm_code: str | None = None,
    section: str | None = None,
    numero: str | int | None = None,
) -> dict[str, Any] | None:
    """Normalise une référence cadastrale (ID 14 car. Etalab ou triplet commune/section/numéro)."""
    raw_pid = re.sub(r"\s+", "", (parcel_id or "").strip().upper())
    parsed_comm = ""
    parsed_prefix: str | None = None
    parsed_sec: str | None = None
    parsed_num: int | None = None

    if raw_pid:
        m14 = _PARCEL_14_RE.match(raw_pid)
        if m14:
            parsed_comm = m14.group(1)
            pfx = m14.group(2)
            parsed_prefix = None if pfx == "000" else pfx
            _, parsed_sec = _normalize_section_for_fpmu(m14.group(3))
            parsed_num = _normalize_numero_int(m14.group(4))

    if not (parsed_comm and parsed_sec and parsed_num):
        clean_comm = re.sub(r"\s+", "", (comm_code or "").strip().upper())
        if re.match(r"^\d[\dAB]\d{3}$", clean_comm):
            pfx, sec_norm = _normalize_section_for_fpmu(section)
            num_norm = _normalize_numero_int(numero)
            if sec_norm and num_norm:
                parsed_comm = clean_comm
                parsed_prefix = pfx
                parsed_sec = sec_norm
                parsed_num = num_norm

    if not (parsed_comm and parsed_sec and parsed_num):
        return None

    dep, insee_cands = _build_insee_candidates(parsed_comm)
    canonical_sec2 = f"0{parsed_sec}" if len(parsed_sec) == 1 else parsed_sec
    display_id = raw_pid if _PARCEL_14_RE.match(raw_pid) else f"{parsed_comm}{parsed_prefix or '000'}{canonical_sec2}{parsed_num:04d}"
    cache_key = f"{parsed_comm}:{parsed_prefix or ''}:{parsed_sec}:{parsed_num}"
    return {
        "parcel_id": display_id,
        "comm_code": parsed_comm,
        "departement": dep,
        "code_insee_candidates": insee_cands,
        "prefixe": parsed_prefix,
        "section": parsed_sec,
        "numero_parcelle": parsed_num,
        "label": f"{parsed_sec} {parsed_num:04d}",
        "cache_key": cache_key,
    }


def _clean_text(val: Any) -> str | None:
    if val is None:
        return None
    txt = str(val).strip()
    return txt or None


def _normalize_owner_entry(
    raw_siren: str | None,
    denomination: str | None,
    code_droit: str | None,
    code_droit_libelle: str | None,
    groupe_libelle: str | None,
    forme_juridique_libelle: str | None,
    forme_juridique_abregee: str | None,
    city: str | None,
    *,
    applicant_siren: str | None = None,
    contenance_m2: int | None = None,
    nature_culture_libelle: str | None = None,
    lot_count: int | None = None,
) -> dict[str, Any]:
    siren_raw = _clean_text(raw_siren)
    siren_upper = siren_raw.upper() if siren_raw else None
    is_real_siren = bool(siren_upper and _NUMERIC_SIREN_RE.match(siren_upper))
    is_fictional = bool(siren_upper and siren_upper.startswith("U") and not is_real_siren)
    denom = _clean_text(denomination) or (siren_upper or "Personne morale sans dénomination")

    clean_app = clean_siren(applicant_siren)
    matches_applicant = bool(is_real_siren and clean_app and siren_upper == clean_app)

    links = build_company_links(
        denom,
        siren=siren_upper if is_real_siren else None,
        city=_clean_text(city),
    )

    droit_code = _clean_text(code_droit)
    droit_group = classify_droit_group(
        droit_code,
        None,
        forme_juridique_abregee,
    )

    out: dict[str, Any] = {
        "siren": siren_upper if is_real_siren else None,
        "raw_siren": siren_upper,
        "is_fictional_siren": is_fictional,
        "denomination": denom,
        "code_droit": droit_code,
        "code_droit_libelle": _clean_text(code_droit_libelle) or droit_code,
        "droit_group": droit_group,
        "groupe_personne_libelle": _clean_text(groupe_libelle),
        "forme_juridique_libelle": _clean_text(forme_juridique_libelle),
        "forme_juridique_abregee": _clean_text(forme_juridique_abregee),
        "matches_applicant": matches_applicant,
        "links": links,
    }
    if contenance_m2 is not None:
        out["contenance_m2"] = contenance_m2
    if nature_culture_libelle:
        out["nature_culture_libelle"] = nature_culture_libelle
    if lot_count is not None:
        out["lot_count"] = lot_count
    return out


def _aggregate_parcel_rows(rows: list[tuple[Any, ...]]) -> tuple[int | None, list[dict[str, Any]]]:
    """Déduplique les lignes `parcelles_personnes_morales` par `(siren, denomination, code_droit)`."""
    millesime: int | None = None
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        (
            mil,
            raw_siren,
            denom,
            code_droit,
            code_droit_lib,
            groupe_lib,
            fj_lib,
            fj_abr,
            nom_comm,
            contenance_ca,
            nature_cult,
        ) = row
        if mil is not None and (millesime is None or int(mil) > millesime):
            millesime = int(mil)
        key = (
            (_clean_text(raw_siren) or "").upper(),
            (_clean_text(denom) or "").upper(),
            (_clean_text(code_droit) or "").upper(),
        )
        cont_val = int(contenance_ca) if contenance_ca is not None else None
        if key not in grouped:
            grouped[key] = {
                "raw_siren": raw_siren,
                "denomination": denom,
                "code_droit": code_droit,
                "code_droit_libelle": code_droit_lib,
                "groupe_libelle": groupe_lib,
                "forme_juridique_libelle": fj_lib,
                "forme_juridique_abregee": fj_abr,
                "city": nom_comm,
                "contenance_m2": cont_val,
                "nature_culture_libelle": _clean_text(nature_cult),
            }
        else:
            existing = grouped[key]
            if cont_val is not None and existing["contenance_m2"] is None:
                existing["contenance_m2"] = cont_val
            if not existing["nature_culture_libelle"] and nature_cult:
                existing["nature_culture_libelle"] = _clean_text(nature_cult)
    return millesime, list(grouped.values())


def _aggregate_local_rows(rows: list[tuple[Any, ...]]) -> tuple[int | None, list[dict[str, Any]]]:
    """Déduplique les lignes `locaux_personnes_morales` et compte les lots (`lot_count`)."""
    millesime: int | None = None
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        (
            mil,
            raw_siren,
            denom,
            code_droit,
            code_droit_lib,
            groupe_lib,
            fj_lib,
            fj_abr,
            nom_comm,
        ) = row
        if mil is not None and (millesime is None or int(mil) > millesime):
            millesime = int(mil)
        key = (
            (_clean_text(raw_siren) or "").upper(),
            (_clean_text(denom) or "").upper(),
            (_clean_text(code_droit) or "").upper(),
        )
        if key not in grouped:
            grouped[key] = {
                "raw_siren": raw_siren,
                "denomination": denom,
                "code_droit": code_droit,
                "code_droit_libelle": code_droit_lib,
                "groupe_libelle": groupe_lib,
                "forme_juridique_libelle": fj_lib,
                "forme_juridique_abregee": fj_abr,
                "city": nom_comm,
                "lot_count": 1,
            }
        else:
            grouped[key]["lot_count"] += 1
    return millesime, list(grouped.values())


def _finalize_parcel_payload(
    ref: dict[str, Any],
    raw_entry: dict[str, Any],
    applicant_siren: str | None = None,
) -> dict[str, Any]:
    """Enrichit une entrée brute (cachée sans dépendre du demandeur) avec `matches_applicant` et `links`."""
    parcel_owners = [
        _normalize_owner_entry(
            item.get("raw_siren"),
            item.get("denomination"),
            item.get("code_droit"),
            item.get("code_droit_libelle"),
            item.get("groupe_libelle"),
            item.get("forme_juridique_libelle"),
            item.get("forme_juridique_abregee"),
            item.get("city"),
            applicant_siren=applicant_siren,
            contenance_m2=item.get("contenance_m2"),
            nature_culture_libelle=item.get("nature_culture_libelle"),
        )
        for item in (raw_entry.get("parcel_owners") or [])
    ]
    local_owners = [
        _normalize_owner_entry(
            item.get("raw_siren"),
            item.get("denomination"),
            item.get("code_droit"),
            item.get("code_droit_libelle"),
            item.get("groupe_libelle"),
            item.get("forme_juridique_libelle"),
            item.get("forme_juridique_abregee"),
            item.get("city"),
            applicant_siren=applicant_siren,
            lot_count=item.get("lot_count"),
        )
        for item in (raw_entry.get("local_owners") or [])
    ]

    found = bool(parcel_owners or local_owners)
    status = str(raw_entry.get("status") or ("found" if found else "not_found"))
    if status == "found":
        status_label = "Propriétaire personne morale trouvé"
    elif status == "unavailable":
        status_label = "Interrogation FPMU temporairement indisponible"
    else:
        status_label = "Aucun propriétaire personne morale dans la base Majic (probable personne physique ou parcelle non référencée)"

    return {
        "parcel_id": ref["parcel_id"],
        "comm_code": ref["comm_code"],
        "section": ref["section"],
        "numero": f"{ref['numero_parcelle']:04d}",
        "label": ref["label"],
        "status": status,
        "status_label": status_label,
        "found": found,
        "millesime": raw_entry.get("millesime"),
        "parcel_owners": parcel_owners,
        "local_owners": local_owners,
        "owners_count": len(parcel_owners) + len(local_owners),
        "error": raw_entry.get("error"),
    }


class ParcelOwnersClient:
    """Interroge les fichiers Parquet FPMU (Majic personnes morales) avec cache mémoire + disque."""

    def __init__(self) -> None:
        self._mem_cache = TTLCache(max_size=1024)
        self._disk = DiskCache(CACHE_DIR)
        self._disk_data: dict[str, dict[str, Any]] = {}
        self._duck_lock = asyncio.Lock()
        self._conn: Any = None
        self._http: httpx.AsyncClient | None = None
        self._resolved_urls: dict[str, tuple[float, str]] = {}

    async def startup(self) -> None:
        self._disk_data = self._disk.read_json(_CACHE_NAMESPACE)
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0))

    async def shutdown(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
        async with self._duck_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _get_duck_conn_sync(self) -> Any:
        if self._conn is None:
            import duckdb  # import différé : garde le chargement léger

            conn = duckdb.connect()
            try:
                conn.execute("LOAD httpfs;")
            except Exception:
                conn.execute("INSTALL httpfs; LOAD httpfs;")
            try:
                conn.execute("SET enable_object_cache = true;")
            except Exception:
                pass
            self._conn = conn
        return self._conn

    async def _resolve_parquet_url(self, resource_id: str, fallback_url: str) -> str:
        now = time.monotonic()
        cached = self._resolved_urls.get(resource_id)
        if cached and cached[0] > now:
            return cached[1]

        resolved = fallback_url
        if self._http is not None:
            try:
                r = await self._http.head(
                    f"https://www.data.gouv.fr/api/1/datasets/r/{resource_id}",
                    follow_redirects=True,
                )
                if r.status_code == 200 and str(r.url).endswith(".parquet"):
                    resolved = str(r.url)
            except Exception as exc:
                logger.info("FPMU URL resolve fallback for %s: %s", resource_id, exc)

        self._resolved_urls[resource_id] = (now + _URL_RESOLVE_TTL_SECONDS, resolved)
        return resolved

    def _query_fpmu_sync(
        self,
        ref: dict[str, Any],
        parcelles_url: str,
        locaux_url: str,
    ) -> dict[str, Any]:
        conn = self._get_duck_conn_sync()
        insee_cands: list[str] = ref["code_insee_candidates"]
        placeholders = ", ".join("?" for _ in insee_cands)

        base_params: list[Any] = [ref["departement"], *insee_cands, ref["section"], ref["numero_parcelle"]]
        prefix_sql = ""
        if ref.get("prefixe"):
            prefix_sql = " AND prefixe = ?"
            base_params.append(ref["prefixe"])

        sql_parcelles = (
            "SELECT millesime, numero_siren, denomination, code_droit, code_droit_libelle, "
            "groupe_personne_libelle, forme_juridique_libelle, forme_juridique_abregee, "
            "nom_commune, contenance_parcelle_centiare, nature_culture_libelle "
            f"FROM read_parquet('{parcelles_url}') "
            f"WHERE departement = ? AND code_insee IN ({placeholders}) "
            f"AND section = ? AND numero_parcelle = ?{prefix_sql} "
            "LIMIT 100"
        )
        sql_locaux = (
            "SELECT millesime, numero_siren, denomination, code_droit, code_droit_libelle, "
            "groupe_personne_libelle, forme_juridique_libelle, forme_juridique_abregee, "
            "nom_commune "
            f"FROM read_parquet('{locaux_url}') "
            f"WHERE departement = ? AND code_insee IN ({placeholders}) "
            f"AND section = ? AND numero_parcelle = ?{prefix_sql} "
            "LIMIT 250"
        )

        p_rows = conn.execute(sql_parcelles, base_params).fetchall()
        l_rows = conn.execute(sql_locaux, base_params).fetchall()

        mil_p, parcel_owners = _aggregate_parcel_rows(p_rows)
        mil_l, local_owners = _aggregate_local_rows(l_rows)
        millesime = max((m for m in (mil_p, mil_l) if m is not None), default=None)
        found = bool(parcel_owners or local_owners)
        return {
            "status": "found" if found else "not_found",
            "millesime": millesime,
            "parcel_owners": parcel_owners,
            "local_owners": local_owners,
            "error": None,
        }

    def _read_disk_entry(self, key: str) -> dict[str, Any] | None:
        entry = self._disk_data.get(key)
        if not isinstance(entry, dict):
            return None
        cached_at = float(entry.get("cached_at") or 0.0)
        if time.time() - cached_at > FPMU_CACHE_TTL_SECONDS:
            return None
        data = entry.get("data")
        return data if isinstance(data, dict) else None

    async def lookup_one_raw(self, ref: dict[str, Any]) -> dict[str, Any]:
        """Retourne l'entrée brute (mise en cache mémoire + disque si succès)."""
        key = ref["cache_key"]
        cached_mem = self._mem_cache.get(key)
        if isinstance(cached_mem, dict):
            return cached_mem

        cached_disk = self._read_disk_entry(key)
        if cached_disk is not None:
            self._mem_cache.set(key, cached_disk, ttl_seconds=FPMU_CACHE_TTL_SECONDS)
            return cached_disk

        parcelles_url, locaux_url = await asyncio.gather(
            self._resolve_parquet_url(FPMU_PARCELLES_RESOURCE_ID, FPMU_PARCELLES_FALLBACK_URL),
            self._resolve_parquet_url(FPMU_LOCAUX_RESOURCE_ID, FPMU_LOCAUX_FALLBACK_URL),
        )

        async with self._duck_lock:
            # Double vérification après acquisition du verrou
            cached_after = self._mem_cache.get(key)
            if isinstance(cached_after, dict):
                return cached_after
            try:
                raw_entry = await asyncio.wait_for(
                    asyncio.to_thread(self._query_fpmu_sync, ref, parcelles_url, locaux_url),
                    timeout=25.0,
                )
            except Exception as exc:
                logger.warning("FPMU lookup failed for %s: %s", ref["parcel_id"], exc)
                return {
                    "status": "unavailable",
                    "millesime": None,
                    "parcel_owners": [],
                    "local_owners": [],
                    "error": str(exc)[:240],
                }

        self._mem_cache.set(key, raw_entry, ttl_seconds=FPMU_CACHE_TTL_SECONDS)
        self._disk_data[key] = {"cached_at": time.time(), "data": raw_entry}
        await self._disk.write_json(_CACHE_NAMESPACE, self._disk_data)
        return raw_entry

    async def lookup_many(
        self,
        parcel_refs: list[dict[str, Any]],
        *,
        applicant_siren: str | None = None,
    ) -> dict[str, Any]:
        """Interroge jusqu'à 3 parcelles cadastrales et retourne un résumé unifié."""
        deduped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for ref in parcel_refs:
            k = ref["cache_key"]
            if k in seen_keys:
                continue
            seen_keys.add(k)
            deduped.append(ref)
            if len(deduped) >= _MAX_PARCELS_PER_CALL:
                break

        parcels_out: list[dict[str, Any]] = []
        for ref in deduped:
            raw = await self.lookup_one_raw(ref)
            parcels_out.append(_finalize_parcel_payload(ref, raw, applicant_siren=applicant_siren))

        found_parcels = sum(1 for p in parcels_out if p["found"])
        total_owners = sum(p["owners_count"] for p in parcels_out)
        millesimes = [p["millesime"] for p in parcels_out if p.get("millesime") is not None]
        any_unavailable = any(p["status"] == "unavailable" for p in parcels_out)
        return {
            "any_found": found_parcels > 0,
            "any_unavailable": any_unavailable,
            "total_parcels": len(parcels_out),
            "found_parcels": found_parcels,
            "total_owners": total_owners,
            "millesime": max(millesimes) if millesimes else None,
            "source_label": "Majic — Personnes morales (version unifiée, data.gouv.fr)",
            "source_url": FPMU_DATASET_URL,
            "parcels": parcels_out,
        }

    def _query_parcel_2019_sirens_sync(
        self,
        ref: dict[str, Any],
        url_2019: str,
    ) -> set[str]:
        conn = self._get_duck_conn_sync()
        insee_cands: list[str] = ref["code_insee_candidates"]
        placeholders = ", ".join("?" for _ in insee_cands)
        params: list[Any] = [ref["departement"], *insee_cands, ref["section"], ref["numero_parcelle"]]
        prefix_sql = ""
        if ref.get("prefixe"):
            prefix_sql = " AND prefixe = ?"
            params.append(ref["prefixe"])
        sql = (
            "SELECT DISTINCT numero_siren "
            f"FROM read_parquet('{url_2019}') "
            f"WHERE departement = ? AND code_insee IN ({placeholders}) "
            f"AND section = ? AND numero_parcelle = ?{prefix_sql} "
            "AND numero_siren IS NOT NULL"
        )
        rows = conn.execute(sql, params).fetchall()
        return {str(r[0]).strip().upper() for r in rows if r and r[0]}

    async def check_parcel_held_since_2019(self, ref: dict[str, Any]) -> set[str]:
        """Retourne l'ensemble des SIREN détenant déjà cette parcelle dans le millésime Majic 2019."""
        cache_key = f"h2019:{ref['cache_key']}"
        cached = self._mem_cache.get(cache_key)
        if isinstance(cached, list):
            return set(cached)
        url_2019 = await self._resolve_parquet_url(
            FPMU_PARCELLES_2019_RESOURCE_ID, FPMU_PARCELLES_2019_FALLBACK_URL
        )
        async with self._duck_lock:
            cached2 = self._mem_cache.get(cache_key)
            if isinstance(cached2, list):
                return set(cached2)
            try:
                sirens = await asyncio.wait_for(
                    asyncio.to_thread(self._query_parcel_2019_sirens_sync, ref, url_2019),
                    timeout=20.0,
                )
            except Exception as exc:
                logger.warning("FPMU 2019 holding lookup failed for %s: %s", ref["parcel_id"], exc)
                return set()
        self._mem_cache.set(cache_key, sorted(sirens), ttl_seconds=6 * 3600)
        return sirens

    def _query_commune_majic_sync(
        self,
        comm_code: str,
        parcelles_url: str,
        locaux_url: str,
        url_2019: str | None,
        *,
        include_parcelles: bool,
        include_locaux: bool,
        check_2019: bool,
    ) -> dict[str, Any]:
        dep, insee_cands = _build_insee_candidates(comm_code)
        placeholders = ", ".join("?" for _ in insee_cands)
        params: list[Any] = [dep, *insee_cands]
        conn = self._get_duck_conn_sync()

        parcels_map: dict[str, dict[str, Any]] = {}
        held_2019_pairs: set[tuple[str, str]] = set()
        millesime: int | None = None

        if check_2019 and url_2019:
            sql_19 = (
                "SELECT DISTINCT code_insee, COALESCE(prefixe, '000'), section, numero_parcelle, numero_siren "
                f"FROM read_parquet('{url_2019}') "
                f"WHERE departement = ? AND code_insee IN ({placeholders}) "
                "AND numero_siren IS NOT NULL"
            )
            for row in conn.execute(sql_19, params).fetchall():
                ids = _build_parcel_ids(str(row[0] or ""), str(row[1] or ""), str(row[2] or ""), row[3])
                if ids and row[4]:
                    held_2019_pairs.add((ids[0], str(row[4]).strip().upper()))

        def _register_owner(
            source: str,
            code_insee: Any,
            prefixe: Any,
            section: Any,
            num_parcelle: Any,
            raw_siren: Any,
            denom: Any,
            fj: Any,
            fj_abr: Any,
            grp_code: Any,
            code_droit: Any,
            code_droit_lib: Any,
            surface_ca: Any,
            mil: Any,
        ) -> None:
            nonlocal millesime
            if mil is not None and (millesime is None or int(mil) > millesime):
                millesime = int(mil)
            ids = _build_parcel_ids(
                str(code_insee or ""), str(prefixe or ""), str(section or ""), num_parcelle
            )
            if not ids:
                return
            exact_id, alt_id = ids
            siren_raw = (_clean_text(raw_siren) or "").upper()
            is_real = bool(siren_raw and _NUMERIC_SIREN_RE.match(siren_raw))
            denom_clean = _clean_text(denom) or (siren_raw or "Personne morale")
            cat = classify_owner_category(fj, fj_abr, grp_code)
            cd_clean = (_clean_text(code_droit) or "").upper() or None
            d_group = classify_droit_group(cd_clean, fj, fj_abr, grp_code)
            held = bool(siren_raw and (exact_id, siren_raw) in held_2019_pairs)
            surf = int(surface_ca) if surface_ca is not None else None

            entry = parcels_map.get(exact_id)
            if entry is None:
                entry = {
                    "parcel_id": exact_id,
                    "alt_parcel_id": alt_id,
                    "comm_code": exact_id[:5],
                    "surface_m2": surf,
                    "held_since_2019": held,
                    "owners": {},
                }
                parcels_map[exact_id] = entry
            else:
                if surf is not None and (entry["surface_m2"] is None or surf > entry["surface_m2"]):
                    entry["surface_m2"] = surf
                if held:
                    entry["held_since_2019"] = True

            okey = f"{siren_raw}|{denom_clean.upper()}|{d_group}"
            existing = entry["owners"].get(okey)
            if existing is None:
                entry["owners"][okey] = {
                    "siren": siren_raw if is_real else None,
                    "raw_siren": siren_raw or None,
                    "denomination": denom_clean,
                    "category": cat,
                    "forme_juridique": _clean_text(fj),
                    "forme_juridique_abregee": _clean_text(fj_abr),
                    "code_droit": cd_clean,
                    "code_droit_libelle": _clean_text(code_droit_lib),
                    "droit_group": d_group,
                    "source": source,
                    "held_since_2019": held,
                }
            else:
                if held:
                    existing["held_since_2019"] = True
                if existing["source"] != source:
                    existing["source"] = "both"

        if include_parcelles:
            sql_p = (
                "SELECT code_insee, prefixe, section, numero_parcelle, numero_siren, denomination, "
                "forme_juridique, forme_juridique_abregee, groupe_personne_code, code_droit, code_droit_libelle, "
                "contenance_parcelle_centiare, millesime "
                f"FROM read_parquet('{parcelles_url}') "
                f"WHERE departement = ? AND code_insee IN ({placeholders}) "
                "LIMIT 15000"
            )
            for r in conn.execute(sql_p, params).fetchall():
                _register_owner("parcelle", *r)

        if include_locaux:
            sql_l = (
                "SELECT code_insee, prefixe, section, numero_parcelle, numero_siren, denomination, "
                "forme_juridique, forme_juridique_abregee, groupe_personne_code, code_droit, code_droit_libelle, "
                "millesime "
                f"FROM read_parquet('{locaux_url}') "
                f"WHERE departement = ? AND code_insee IN ({placeholders}) "
                "LIMIT 20000"
            )
            for r in conn.execute(sql_l, params).fetchall():
                _register_owner(
                    "local", r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], None, r[11]
                )

        parcels_list = [
            {
                "parcel_id": p["parcel_id"],
                "alt_parcel_id": p["alt_parcel_id"],
                "comm_code": p["comm_code"],
                "surface_m2": p["surface_m2"],
                "held_since_2019": p["held_since_2019"],
                "owners": list(p["owners"].values()),
            }
            for p in parcels_map.values()
        ]
        return {
            "comm_code": comm_code.strip().upper(),
            "millesime": millesime,
            "checked_2019": bool(check_2019 and url_2019),
            "total_majic_parcels": len(parcels_list),
            "parcels": parcels_list,
        }

    async def fetch_commune_majic_summary(
        self,
        comm_code: str,
        *,
        include_parcelles: bool = True,
        include_locaux: bool = True,
        check_2019: bool = False,
    ) -> dict[str, Any]:
        """Retourne l'inventaire agrégé des parcelles Majic personnes morales d'une commune."""
        clean_comm = re.sub(r"\s+", "", (comm_code or "").strip().upper())
        if not re.match(r"^\d[\dAB]\d{3}$", clean_comm):
            raise ValueError(f"Code commune invalide : {comm_code}")

        cache_key = f"comm_v3:{clean_comm}:{int(include_parcelles)}:{int(include_locaux)}:{int(check_2019)}"
        cached = self._mem_cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        urls_coros = [
            self._resolve_parquet_url(FPMU_PARCELLES_RESOURCE_ID, FPMU_PARCELLES_FALLBACK_URL),
            self._resolve_parquet_url(FPMU_LOCAUX_RESOURCE_ID, FPMU_LOCAUX_FALLBACK_URL),
        ]
        if check_2019:
            urls_coros.append(
                self._resolve_parquet_url(FPMU_PARCELLES_2019_RESOURCE_ID, FPMU_PARCELLES_2019_FALLBACK_URL)
            )
        resolved = await asyncio.gather(*urls_coros)
        parcelles_url = resolved[0]
        locaux_url = resolved[1]
        url_2019 = resolved[2] if check_2019 else None

        async with self._duck_lock:
            cached2 = self._mem_cache.get(cache_key)
            if isinstance(cached2, dict):
                return cached2
            data = await asyncio.wait_for(
                asyncio.to_thread(
                    self._query_commune_majic_sync,
                    clean_comm,
                    parcelles_url,
                    locaux_url,
                    url_2019,
                    include_parcelles=include_parcelles,
                    include_locaux=include_locaux,
                    check_2019=check_2019,
                ),
                timeout=35.0,
            )

        self._mem_cache.set(cache_key, data, ttl_seconds=6 * 3600)
        return data
