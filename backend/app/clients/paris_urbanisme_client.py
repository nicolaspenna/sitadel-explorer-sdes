"""Client asynchrone dédié à l'API Paris Open Data v2.1 (Urbanisme) & diagnostic Majic × PC.

Interroge exclusivement les deux jeux officiels vérifiés sur `opendata.paris.fr/api/explore/v2.1/` :
- `dossiers-recents-durbanisme` : dossiers < 6 mois géolocalisés avec `demandeur` en clair.
- `autorisations-durbanisme-h` : historique complet des autorisations (PC, DP, PD, DT, ravalements).
"""

from __future__ import annotations

import asyncio
from datetime import date
import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from app.clients.inpi_parser import build_company_links
from app.core.cache import TTLCache
from app.core.config import GEOPF_GEOCODE_BASE
from app.core.utils import strip_accents_lower

logger = logging.getLogger(__name__)

PARIS_OD_BASE = "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets"
PARIS_RECENTS_DATASET = "dossiers-recents-durbanisme"
PARIS_HIST_DATASET = "autorisations-durbanisme-h"
PARIS_RECENTS_PAGE_URL = "https://opendata.paris.fr/explore/assets/dossiers-recents-durbanisme/"
PARIS_HIST_PAGE_URL = "https://opendata.paris.fr/explore/assets/autorisations-durbanisme-h/view/"

_STREET_NOISE = frozenset(
    {
        "rue",
        "avenue",
        "av",
        "boulevard",
        "bd",
        "bvd",
        "place",
        "pl",
        "impasse",
        "imp",
        "passage",
        "pass",
        "quai",
        "cours",
        "cite",
        "square",
        "sq",
        "allee",
        "villa",
        "galerie",
        "sentier",
        "parvis",
        "carrefour",
        "terrasse",
        "voie",
        "route",
        "rond",
        "point",
        "de",
        "du",
        "des",
        "la",
        "le",
        "les",
        "d",
        "l",
        "a",
        "au",
        "aux",
        "en",
        "sur",
        "et",
        "paris",
        "cedex",
    }
)

_LEGAL_NOISE = frozenset(
    {
        "sci",
        "sccv",
        "sas",
        "sasu",
        "sarl",
        "eurl",
        "sa",
        "snc",
        "sc",
        "scp",
        "selarl",
        "societe",
        "civile",
        "immobiliere",
        "immobilier",
        "fonciere",
        "patrimoine",
        "investissement",
        "investissements",
        "gestion",
        "monsieur",
        "madame",
        "mme",
        "mr",
        "m",
        "paris",
        "france",
        "groupe",
        "holding",
        "de",
        "du",
        "des",
        "la",
        "le",
        "les",
        "et",
    }
)

_RANGE_RE = re.compile(r"(\d{1,4})\s*(?:-|/|à|a)\s*(\d{1,4})", re.IGNORECASE)
_ADDR_SPLIT_RE = re.compile(
    r"^\s*(\d{1,4}(?:\s*(?:bis|ter|quater|[a-d])\b)?(?:\s*[-/]\s*\d{1,4})?)\s+(.+?)(?:\s+(75\d{3})\b.*)?$",
    re.IGNORECASE,
)


def comm_code_to_paris_arr(comm_code: str | None) -> tuple[str, int] | None:
    """Convertit un code commune Paris (`75101`..`75120` ou `75001`..`75020`) en `('75008', 8)`."""
    c = (comm_code or "").strip().upper()
    if len(c) != 5 or not c.isdigit():
        return None
    if c.startswith("751"):
        num = int(c[3:5])
        if 1 <= num <= 20:
            return (f"750{num:02d}", num)
    if c.startswith("750"):
        num = int(c[3:5])
        if 1 <= num <= 20:
            return (f"750{num:02d}", num)
    return None


def is_paris_comm_code(comm_code: str | None) -> bool:
    c = (comm_code or "").strip().upper()
    return c == "75056" or comm_code_to_paris_arr(c) is not None


def _extract_leading_int(raw: str | None) -> int | None:
    if not raw:
        return None
    m = re.search(r"\d{1,4}", str(raw))
    return int(m.group(0)) if m else None


def match_paris_house_number(raw_voirie: str | None, target_num: str | None) -> bool:
    """Vérifie si `numero_voirie_du_terrain` (ex. '18-22', '20 BIS') couvre le numéro cible ('20')."""
    t_int = _extract_leading_int(target_num)
    if t_int is None or not raw_voirie:
        return False
    txt = str(raw_voirie).strip()
    if not txt:
        return False

    for m in _RANGE_RE.finditer(txt):
        a, b = int(m.group(1)), int(m.group(2))
        lo, hi = (a, b) if a <= b else (b, a)
        if hi - lo <= 30 and lo <= t_int <= hi:
            # Si les deux bornes ont la même parité (côté pair/impair de rue), respecter la parité
            if (hi - lo) >= 2 and (lo % 2) == (hi % 2):
                if (t_int % 2) == (lo % 2):
                    return True
            else:
                return True

    singles = [int(tok) for tok in re.findall(r"\d{1,4}", txt)]
    return t_int in singles


def extract_street_tokens(street: str | None) -> list[str]:
    """Extrait les jetons distinctifs d'un nom de voie parisienne (triés par longueur décroissante)."""
    norm = strip_accents_lower(street or "")
    raw_tokens = re.findall(r"[a-z0-9]+", norm)
    tokens = [t for t in raw_tokens if len(t) >= 3 and t not in _STREET_NOISE and not t.isdigit()]
    if not tokens:
        tokens = [t for t in raw_tokens if len(t) >= 2 and not t.isdigit()]
    # Dédupliquer en gardant les plus longs en premier (meilleur filtre ODSQL LIKE)
    return sorted(dict.fromkeys(tokens), key=lambda t: (-len(t), t))


def parse_paris_address(
    raw_address: str | None,
    *,
    fallback_arrondissement: str | None = None,
) -> dict[str, str] | None:
    """Extrait `numero`, `street`, `arrondissement` ('75008') et `label` depuis une adresse Paris."""
    txt = " ".join((raw_address or "").split()).strip()
    if not txt:
        return None
    m = _ADDR_SPLIT_RE.match(txt)
    if not m:
        return None
    numero = m.group(1).strip().upper()
    street = re.sub(r"\bPARIS\b.*$", "", m.group(2).strip(), flags=re.IGNORECASE).strip(" ,-")
    arr = m.group(3) or fallback_arrondissement or ""
    if arr and not re.match(r"^750(?:0[1-9]|1\d|20)$", arr):
        converted = comm_code_to_paris_arr(arr)
        arr = converted[0] if converted else ""
    if not street or not arr:
        return None
    return {
        "numero": numero,
        "street": street,
        "arrondissement": arr,
        "label": f"{numero} {street}, {arr} Paris",
    }


def _is_pc_type(type_dossier: str | None) -> bool:
    norm = strip_accents_lower(type_dossier or "")
    return "permis de construire" in norm


def _extract_year(val: Any) -> int | None:
    if val is None:
        return None
    s = str(val).strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= 2100:
            return yr
    return None


def _names_match(demandeur: str | None, targets: list[str]) -> str | None:
    """Retourne le nom cible Majic qui matche le `demandeur` Paris < 6 mois, sinon `None`."""
    if not demandeur or not targets:
        return None
    d_norm = strip_accents_lower(demandeur)
    d_tokens = {
        t
        for t in re.findall(r"[a-z0-9]+", d_norm)
        if len(t) >= 3 and t not in _LEGAL_NOISE and not t.isdigit()
    }
    if not d_tokens:
        return None

    for raw_target in targets:
        t_norm = strip_accents_lower(raw_target)
        if not t_norm:
            continue
        t_tokens = {
            t
            for t in re.findall(r"[a-z0-9]+", t_norm)
            if len(t) >= 3 and t not in _LEGAL_NOISE and not t.isdigit()
        }
        if not t_tokens:
            continue
        shared = d_tokens & t_tokens
        if len(shared) >= 2:
            return raw_target
        if len(shared) == 1:
            tok = next(iter(shared))
            if len(tok) >= 6 and (len(d_tokens) <= 2 or len(t_tokens) <= 2):
                return raw_target
    return None


def build_paris_diagnostic(
    *,
    majic_owners: list[dict[str, Any]],
    recent_permits: list[dict[str, Any]],
    historic_permits: list[dict[str, Any]],
    address_used: str | None,
    today: date | None = None,
) -> dict[str, Any]:
    """Construit le diagnostic patrimonial croisé Majic × Paris Urbanisme (0 PC / 1 PC ancien / Match)."""
    ref_year = (today or date.today()).year

    direct_owners = [
        o
        for o in majic_owners
        if (o.get("droit_group") or "pleine_propriete") in ("pleine_propriete", "demembrement")
    ]
    direct_keys = {
        f"{(o.get('raw_siren') or '')}|{(o.get('denomination') or '').upper()}"
        for o in direct_owners
    }
    direct_count = len(direct_keys)
    sci_direct = [o for o in direct_owners if o.get("category") == "sci"]
    has_demembrement = any(o.get("droit_group") == "demembrement" for o in direct_owners)
    has_senior_dirigeant = any(bool(o.get("has_senior_dirigeant")) for o in direct_owners)
    is_sci_monopropriete = direct_count == 1 and len(sci_direct) >= 1
    is_indivision = direct_count >= 2

    # Dédupliquer les PC entre `autorisations-durbanisme-h` et `dossiers-recents-durbanisme`
    pc_by_num: dict[str, int | None] = {}
    all_years: list[int] = []

    for rec in historic_permits:
        yr = rec.get("annee_decision_int") or rec.get("annee_depot_int")
        if yr:
            all_years.append(yr)
        if rec.get("is_pc"):
            num_key = re.sub(r"\s+", "", str(rec.get("numero_dossier") or "")).upper() or f"H_{len(pc_by_num)}"
            pc_by_num[num_key] = yr

    for rec in recent_permits:
        yr = rec.get("annee_depot_int") or rec.get("annee_decision_int")
        if yr:
            all_years.append(yr)
        if rec.get("is_pc"):
            num_key = re.sub(r"\s+", "", str(rec.get("nom_dossier") or "")).upper() or f"R_{len(pc_by_num)}"
            if num_key not in pc_by_num:
                pc_by_num[num_key] = yr

    pc_count = len(pc_by_num)
    pc_years = sorted([y for y in pc_by_num.values() if y is not None], reverse=True)
    last_pc_year = pc_years[0] if pc_years else None
    last_pc_age = (ref_year - last_pc_year) if last_pc_year is not None else None
    last_any_year = max(all_years) if all_years else None

    if address_used is None:
        pc_status = "address_unresolved"
        pc_status_label = "Adresse non résolue pour l'historique Paris"
    elif pc_count == 0:
        pc_status = "zero_pc"
        pc_status_label = "Aucun permis de construire recensé (historique Paris)"
    elif pc_count == 1 and (last_pc_age is None or last_pc_age >= 10):
        pc_status = "single_old_pc"
        pc_status_label = (
            f"1 seul PC ancien ({last_pc_year} · {last_pc_age} ans)"
            if last_pc_year is not None
            else "1 seul PC ancien"
        )
    elif last_pc_age is not None and last_pc_age >= 10:
        pc_status = "old_pc_only"
        pc_status_label = f"{pc_count} PC anciens (dernier en {last_pc_year} · {last_pc_age} ans)"
    else:
        pc_status = "recent_pc"
        pc_status_label = (
            f"{pc_count} PC dont récent ({last_pc_year})"
            if last_pc_year is not None
            else f"{pc_count} PC recensé(s)"
        )

    # Matching des demandeurs récents (< 6 mois) avec les propriétaires Majic & dirigeants
    match_targets: list[str] = []
    for o in direct_owners:
        if o.get("denomination"):
            match_targets.append(str(o["denomination"]))
        for dp in o.get("dirigeants_physiques") or []:
            nm = dp.get("full_name") or dp.get("nom_complet")
            if nm:
                match_targets.append(str(nm))

    matched_demandeurs: list[dict[str, str]] = []
    for rec in recent_permits:
        hit = _names_match(rec.get("demandeur"), match_targets)
        rec["matches_majic_owner"] = hit is not None
        rec["matched_majic_name"] = hit
        if hit:
            matched_demandeurs.append(
                {
                    "nom_dossier": str(rec.get("nom_dossier") or ""),
                    "demandeur": str(rec.get("demandeur") or ""),
                    "matched_majic_name": hit,
                }
            )

    # Profil patrimonial cible
    ownership_tags: list[str] = []
    if is_sci_monopropriete:
        ownership_tags.append("SCI monopropriété")
    elif is_indivision:
        ownership_tags.append(f"Indivision / Multi-PM ({direct_count})")
    elif direct_count == 1:
        ownership_tags.append("Monopropriété PM")
    if has_demembrement:
        ownership_tags.append("Démembrement (U/N)")
    if has_senior_dirigeant:
        ownership_tags.append("Dirigeant ≥ 70 ans")

    has_target_ownership = bool(
        is_sci_monopropriete or is_indivision or has_demembrement or has_senior_dirigeant
    )
    has_low_pc = pc_status in ("zero_pc", "single_old_pc", "old_pc_only")
    target_match = bool(has_target_ownership and has_low_pc)

    if target_match:
        verdict = f"Cible prioritaire · {' · '.join(ownership_tags)} · {pc_status_label}"
    elif has_low_pc and direct_count >= 1:
        verdict = f"{' · '.join(ownership_tags)} · {pc_status_label}"
    elif matched_demandeurs:
        verdict = f"Travaux récents (< 6 mois) déposés par le propriétaire Majic ({matched_demandeurs[0]['demandeur']})"
    else:
        verdict = pc_status_label

    return {
        "address_used": address_used,
        "pc_status": pc_status,
        "pc_status_label": pc_status_label,
        "pc_count": pc_count,
        "historic_total": len(historic_permits),
        "recent_total": len(recent_permits),
        "recent_pc_count": sum(1 for r in recent_permits if r.get("is_pc")),
        "last_pc_year": last_pc_year,
        "last_pc_age_years": last_pc_age,
        "last_any_year": last_any_year,
        "is_sci_monopropriete": is_sci_monopropriete,
        "is_indivision": is_indivision,
        "has_demembrement": has_demembrement,
        "has_senior_dirigeant": has_senior_dirigeant,
        "direct_owners_count": direct_count,
        "ownership_tags": ownership_tags,
        "target_match": target_match,
        "matched_demandeurs": matched_demandeurs,
        "verdict": verdict,
    }


class ParisUrbanismeClient:
    """Client asynchrone Paris Open Data v2.1 (`dossiers-recents-durbanisme` & `autorisations-durbanisme-h`)."""

    def __init__(self) -> None:
        self._http: httpx.AsyncClient | None = None
        self._sem = asyncio.Semaphore(5)
        self._recent_cache = TTLCache(max_size=512)
        self._hist_cache = TTLCache(max_size=1024)
        self._rev_cache = TTLCache(max_size=1024)

    async def startup(self) -> None:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=6.0),
                headers={"User-Agent": "Sitadel-Explorer-SDES/1.0 (paris-urbanisme)"},
            )

    async def shutdown(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._http is None:
            await self.startup()
        assert self._http is not None
        async with self._sem:
            try:
                r = await self._http.get(url, params=params)
                if r.status_code == 200:
                    data = r.json()
                    return data if isinstance(data, dict) else {}
                logger.info("Paris OD HTTP %s sur %s", r.status_code, url)
            except Exception as exc:
                logger.warning("Paris OD erreur réseau sur %s : %s", url, exc)
        return {}

    async def reverse_geocode_paris_address(
        self, lon: float, lat: float
    ) -> dict[str, str] | None:
        """Résout l'adresse postale exacte (numéro + voie + 750xx) d'une parcelle via BAN reverse."""
        ck = f"rev:{round(lon, 5)}:{round(lat, 5)}"
        cached = self._rev_cache.get(ck)
        if cached is not None:
            return cached or None

        data = await self._get_json(
            f"{GEOPF_GEOCODE_BASE}/reverse",
            {"lon": round(lon, 6), "lat": round(lat, 6), "type": "housenumber", "limit": 1},
        )
        feats = data.get("features") or []
        result: dict[str, str] | None = None
        if feats and isinstance(feats[0], dict):
            props = feats[0].get("properties") or {}
            pc = str(props.get("postcode") or "").strip()
            hn = str(props.get("housenumber") or "").strip()
            st = str(props.get("street") or "").strip()
            lbl = str(props.get("label") or "").strip()
            if pc.startswith("750") and hn and st:
                result = {
                    "numero": hn.upper(),
                    "street": st,
                    "arrondissement": pc,
                    "label": lbl or f"{hn} {st}, {pc} Paris",
                }
        self._rev_cache.set(ck, result or {}, ttl_seconds=6 * 3600)
        return result

    def _normalize_recent_record(self, raw: dict[str, Any]) -> dict[str, Any]:
        gp = raw.get("geo_point_2d") or {}
        demandeur = str(raw.get("demandeur") or "").strip() or None
        adresse = str(raw.get("adresse") or "").strip() or None
        type_d = str(raw.get("type_dossier") or "").strip()
        comm = raw.get("commune")
        arr_str = f"750{int(comm):02d}" if isinstance(comm, int) and 1 <= comm <= 20 else None
        d_dep = str(raw.get("date_depot") or "").strip() or None
        d_dec = str(raw.get("date_decision") or "").strip() or None
        links = build_company_links(demandeur, None, "Paris") if demandeur else {}
        return {
            "nom_dossier": str(raw.get("nom_dossier") or "").strip(),
            "type_dossier": type_d,
            "is_pc": _is_pc_type(type_d),
            "demandeur": demandeur,
            "arrondissement": arr_str,
            "adresse": adresse,
            "objet": str(raw.get("objet") or raw.get("programme") or "").strip() or None,
            "date_depot": d_dep,
            "date_decision": d_dec,
            "annee_depot_int": _extract_year(d_dep),
            "annee_decision_int": _extract_year(d_dec),
            "libelle": str(raw.get("libelle") or "").strip() or None,
            "etat": str(raw.get("etat") or "").strip() or None,
            "type_decision": str(raw.get("type_decision") or "").strip() or None,
            "lon": gp.get("lon"),
            "lat": gp.get("lat"),
            "links": links,
        }

    def _normalize_historic_record(self, raw: dict[str, Any]) -> dict[str, Any]:
        type_d = str(raw.get("type_dossier") or "").strip()
        num_v = str(raw.get("numero_voirie_du_terrain") or "").strip()
        voie = str(raw.get("adresse_du_terrain") or "").strip()
        arr = str(raw.get("arrondissement") or "").strip()
        desc = " ".join(str(raw.get("description_travaux") or "").split()) or None
        an_dep = _extract_year(raw.get("annee_depot") or raw.get("date_depot"))
        an_dec = _extract_year(raw.get("annee_decision"))
        return {
            "numero_dossier": str(raw.get("numero_dossier") or "").strip(),
            "type_dossier": type_d,
            "is_pc": _is_pc_type(type_d),
            "decision_autorite": str(raw.get("decision_autorite") or "").strip() or None,
            "date_depot": str(raw.get("date_depot") or "").strip() or None,
            "annee_depot_int": an_dep,
            "annee_decision_int": an_dec,
            "mois_decision": str(raw.get("mois_decision") or "").strip() or None,
            "arrondissement": arr or None,
            "numero_voirie": num_v or None,
            "adresse_du_terrain": voie or None,
            "adresse_complete": f"{num_v} {voie} {arr}".strip(),
            "description_travaux": desc,
        }

    async def fetch_recent_permits_area(
        self,
        *,
        lat: float | None = None,
        lon: float | None = None,
        radius_m: int = 450,
        arr_num: int | None = None,
        only_pc: bool = False,
        q: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Récupère les dossiers récents (< 6 mois, avec demandeurs nommés) dans une zone ou un arrondissement."""
        lim = max(1, min(100, int(limit)))
        rad = max(15, min(2500, int(radius_m)))
        clauses: list[str] = []
        if lat is not None and lon is not None:
            clauses.append(
                f"within_distance(geo_point_2d, geom'POINT({lon:.6f} {lat:.6f})', {rad}m)"
            )
        if arr_num is not None and 1 <= arr_num <= 20:
            clauses.append(f"commune={int(arr_num)}")
        if only_pc:
            clauses.append('type_dossier="Permis de construire"')
        if q and q.strip():
            safe_q = q.strip().replace('"', " ")
            clauses.append(f'search("{safe_q}")')

        where = " AND ".join(clauses)
        ck = f"rec:{where}:{lim}"
        cached = self._recent_cache.get(ck)
        if isinstance(cached, dict):
            return cached

        params: dict[str, Any] = {
            "order_by": "date_depot DESC",
            "limit": lim,
        }
        if where:
            params["where"] = where

        data = await self._get_json(
            f"{PARIS_OD_BASE}/{PARIS_RECENTS_DATASET}/records",
            params,
        )
        items = [self._normalize_recent_record(r) for r in (data.get("results") or [])]
        payload = {
            "total_count": int(data.get("total_count") or len(items)),
            "items": items,
            "source_url": PARIS_RECENTS_PAGE_URL,
        }
        self._recent_cache.set(ck, payload, ttl_seconds=1800)
        return payload

    async def fetch_historic_permits_for_address(
        self,
        *,
        arrondissement: str,
        numero: str,
        street: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Récupère tout l'historique `autorisations-durbanisme-h` correspondant exactement au numéro et à la voie."""
        tokens = extract_street_tokens(street)
        if not tokens or not arrondissement or not numero:
            return []

        primary_tok = tokens[0].upper()
        ck = f"hist:{arrondissement}:{primary_tok}:{_extract_leading_int(numero)}"
        cached = self._hist_cache.get(ck)
        if isinstance(cached, list):
            return [dict(x) for x in cached]

        # Requête ODSQL ciblée sur l'arrondissement + jeton principal de la rue (jusqu'à 200 lignes de la rue)
        where = f'arrondissement="{arrondissement}" AND adresse_du_terrain LIKE "{primary_tok}"'
        raw_results: list[dict[str, Any]] = []
        for offset in (0, 100):
            data = await self._get_json(
                f"{PARIS_OD_BASE}/{PARIS_HIST_DATASET}/records",
                {
                    "where": where,
                    "order_by": "date_depot DESC",
                    "limit": 100,
                    "offset": offset,
                },
            )
            batch = data.get("results") or []
            raw_results.extend(batch)
            total = int(data.get("total_count") or 0)
            if len(batch) < 100 or len(raw_results) >= total or len(raw_results) >= 200:
                break

        # Filtrage rigoureux : tous les jetons distinctifs de la rue + numéro de voirie exact/inclus dans plage
        required_tokens = tokens[:3]
        matched: list[dict[str, Any]] = []
        seen_nums: set[str] = set()
        for raw in raw_results:
            voie_norm = strip_accents_lower(str(raw.get("adresse_du_terrain") or ""))
            if not all(tok in voie_norm for tok in required_tokens):
                continue
            if not match_paris_house_number(raw.get("numero_voirie_du_terrain"), numero):
                continue
            rec = self._normalize_historic_record(raw)
            dedup_k = rec["numero_dossier"] or f"{rec['date_depot']}|{rec['type_dossier']}"
            if dedup_k in seen_nums:
                continue
            seen_nums.add(dedup_k)
            matched.append(rec)
            if len(matched) >= limit:
                break

        matched.sort(
            key=lambda x: (x.get("annee_depot_int") or 0, x.get("date_depot") or ""),
            reverse=True,
        )
        self._hist_cache.set(ck, matched, ttl_seconds=6 * 3600)
        return [dict(x) for x in matched]

    async def inspect_paris_parcel(
        self,
        *,
        comm_code: str,
        lon: float | None,
        lat: float | None,
        address_hint: str | None = None,
        majic_owners: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Croise une parcelle parisienne avec `dossiers-recents-durbanisme` (< 6 mois) et `autorisations-durbanisme-h`."""
        arr_info = comm_code_to_paris_arr(comm_code)
        if arr_info is None and comm_code != "75056":
            return None
        fallback_arr = arr_info[0] if arr_info else None

        # 1. Résoudre l'adresse exacte (BAN reverse prioritaire si lon/lat connu, sinon address_hint)
        parsed_addr: dict[str, str] | None = None
        if lon is not None and lat is not None:
            parsed_addr = await self.reverse_geocode_paris_address(lon, lat)
        if parsed_addr is None and address_hint:
            parsed_addr = parse_paris_address(address_hint, fallback_arrondissement=fallback_arr)

        # 2. Interroger en parallèle < 6 mois (géolocalisé 40 m) et historique (adresse exacte)
        coros: list[Any] = []
        if lon is not None and lat is not None:
            coros.append(self.fetch_recent_permits_area(lat=lat, lon=lon, radius_m=45, limit=30))
        else:
            coros.append(asyncio.sleep(0, result={"items": []}))

        if parsed_addr is not None:
            coros.append(
                self.fetch_historic_permits_for_address(
                    arrondissement=parsed_addr["arrondissement"],
                    numero=parsed_addr["numero"],
                    street=parsed_addr["street"],
                    limit=80,
                )
            )
        else:
            coros.append(asyncio.sleep(0, result=[]))

        recent_payload, historic_list = await asyncio.gather(*coros)
        recent_items: list[dict[str, Any]] = list((recent_payload or {}).get("items") or [])
        historic_items: list[dict[str, Any]] = list(historic_list or [])

        # Si < 6 mois n'a rien trouvé dans 45 m mais qu'on a l'adresse, filtrer les récents par numéro/rue dans 45 m déjà faits
        diagnostic = build_paris_diagnostic(
            majic_owners=majic_owners or [],
            recent_permits=recent_items,
            historic_permits=historic_items,
            address_used=parsed_addr["label"] if parsed_addr else None,
        )

        # Lien direct vers la console Paris Open Data pour traçabilité totale
        od_search_url = (
            f"{PARIS_HIST_PAGE_URL}?q={quote(parsed_addr['numero'] + ' ' + parsed_addr['street'])}"
            if parsed_addr
            else PARIS_HIST_PAGE_URL
        )

        return {
            "is_paris": True,
            "address": parsed_addr,
            "diagnostic": diagnostic,
            "recent_permits": recent_items,
            "historic_permits": historic_items,
            "source_urls": {
                "recents": PARIS_RECENTS_PAGE_URL,
                "historique": od_search_url,
            },
        }
