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

    out: dict[str, Any] = {
        "siren": siren_upper if is_real_siren else None,
        "raw_siren": siren_upper,
        "is_fictional_siren": is_fictional,
        "denomination": denom,
        "code_droit": _clean_text(code_droit),
        "code_droit_libelle": _clean_text(code_droit_libelle) or _clean_text(code_droit),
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
