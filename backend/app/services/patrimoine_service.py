"""Service d'orchestration du 4e onglet Patrimoine (style Pappers Immobilier).

Couple :
- Les parcelles cadastrales Majic à propriétaire personne morale identifié (FPMU data.gouv.fr + 2019)
- Toutes les sociétés domiciliées à l'adresse via l'API officielle RNE / INPI (recherche-entreprises.api.gouv.fr)
- Les permis de construire / d'aménager déjà indexés dans `sitadel_map.db`.
"""

from __future__ import annotations

import asyncio
from datetime import date
import logging
import re
import sqlite3
from typing import Any

import httpx

from app.clients.geo_client import GeoClient
from app.clients.inpi_client import INPICompanyClient
from app.clients.inpi_parser import build_company_links, build_person_links, parse_dirigeants
from app.clients.parcel_owners_client import (
    ParcelOwnersClient,
    _PLM_EXPANSION,
    classify_droit_group,
    classify_owner_category,
    parse_parcel_ref,
)
from app.clients.paris_urbanisme_client import ParisUrbanismeClient, is_paris_comm_code
from app.core.config import FPMU_DATASET_URL, RNE_API_BASE
from app.core.utils import clean_siren, strip_accents_lower
from app.schemas.filters import ProjectSearchParams
from app.services.map_geo_store import MapGeoStore
from app.services.map_service import MapService

logger = logging.getLogger(__name__)

_COMM_RE = re.compile(r"^\d[\dAB]\d{3}$")
_VALID_OWNER_TYPES = ("sci", "sccv", "societe", "public", "ei")
_VALID_DROIT_GROUPS = ("pleine_propriete", "demembrement", "gestionnaire", "bail_special")

_CATEGORY_TO_NJ: dict[str, tuple[str, ...]] = {
    "sci": ("6540",),
    "sccv": ("6541",),
    "ei": ("1000",),
    "societe": ("5499", "5710", "5599", "5202", "5410", "5498", "6599"),
    "public": ("4140", "7210", "7229", "7343", "9220"),
}

_CATEGORY_PRIORITY: dict[str, int] = {
    "demembrement": 0,
    "sci_old": 1,
    "sci": 2,
    "sccv": 3,
    "societe": 4,
    "public": 5,
    "gestionnaire": 6,
}

_DRAWER_DROIT_ORDER: dict[str, int] = {
    "demembrement": 0,
    "pleine_propriete": 1,
    "bail_special": 2,
    "gestionnaire": 3,
}


def _parse_droit_groups(raw: list[str] | str | None) -> set[str]:
    allowed = set(_VALID_DROIT_GROUPS)
    if raw is None:
        return set(allowed)
    if isinstance(raw, str):
        tokens = [t.strip().lower() for t in raw.split(",") if t.strip()]
    else:
        tokens = [str(t).strip().lower() for t in raw if str(t).strip()]
    selected = {t for t in tokens if t in allowed}
    return selected if selected else set(allowed)


def _compute_person_age(annee_de_naissance: Any, *, today: date | None = None) -> int | None:
    if annee_de_naissance is None:
        return None
    raw = str(annee_de_naissance).strip()
    if len(raw) >= 4 and raw[:4].isdigit():
        yr = int(raw[:4])
        ref_yr = (today or date.today()).year
        if 1900 <= yr <= ref_yr:
            return ref_yr - yr
    return None


def compute_age_years(date_creation: str | None, *, today: date | None = None) -> float | None:
    """Calcule l'ancienneté en années décimales (1 décimale) depuis `YYYY-MM-DD` ou `YYYY`."""
    if not date_creation:
        return None
    raw = str(date_creation).strip()
    if not raw:
        return None
    ref_day = today or date.today()
    try:
        if len(raw) >= 10:
            created = date.fromisoformat(raw[:10])
        elif len(raw) == 4 and raw.isdigit():
            created = date(int(raw), 1, 1)
        else:
            return None
    except ValueError:
        return None
    days = (ref_day - created).days
    if days < 0:
        return 0.0
    return round(days / 365.25, 1)


def classify_nature_juridique(nature_juridique: str | None) -> str:
    """Classe un code `nature_juridique` RNE/INSEE en `sci`, `sccv`, `societe`, `ei` ou `public`."""
    nj = (str(nature_juridique).strip() if nature_juridique is not None else "")
    if nj == "6541":
        return "sccv"
    if nj == "6540":
        return "sci"
    if nj == "1000":
        return "ei"
    if nj.startswith(("4", "7", "9")):
        return "public"
    return "societe"


def _parse_owner_types(raw: list[str] | str | None, *, include_ei: bool = False) -> set[str]:
    allowed = set(_VALID_OWNER_TYPES if include_ei else ("sci", "sccv", "societe", "public"))
    if raw is None:
        return set(allowed)
    if isinstance(raw, str):
        tokens = [t.strip().lower() for t in raw.split(",") if t.strip()]
    else:
        tokens = [str(t).strip().lower() for t in raw if str(t).strip()]
    selected = {t for t in tokens if t in allowed}
    return selected if selected else set(allowed)


def _format_rne_company(raw: dict[str, Any], *, today: date | None = None) -> dict[str, Any] | None:
    siren = clean_siren(raw.get("siren"))
    if not siren:
        return None
    nom = str(raw.get("nom_complet") or raw.get("nom_raison_sociale") or siren).strip()
    nj = str(raw.get("nature_juridique") or "").strip() or None
    cat = classify_nature_juridique(nj)
    created = str(raw.get("date_creation") or "").strip() or None
    age = compute_age_years(created, today=today)
    etat = str(raw.get("etat_administratif") or "").strip().upper() or None
    ape = str(raw.get("activite_principale") or "").strip() or None

    match_etabs = raw.get("matching_etablissements") or []
    etab = match_etabs[0] if match_etabs and isinstance(match_etabs[0], dict) else (raw.get("siege") or {})
    siege = raw.get("siege") or {}

    adresse = str(etab.get("adresse") or siege.get("adresse") or "").strip() or None
    cp = str(etab.get("code_postal") or siege.get("code_postal") or "").strip() or None
    comm = str(etab.get("libelle_commune") or siege.get("libelle_commune") or "").strip() or None
    lat_raw = etab.get("latitude") or siege.get("latitude")
    lon_raw = etab.get("longitude") or siege.get("longitude")
    try:
        lat = float(lat_raw) if lat_raw not in (None, "") else None
        lon = float(lon_raw) if lon_raw not in (None, "") else None
    except (TypeError, ValueError):
        lat, lon = None, None

    phys, moraux = parse_dirigeants(raw.get("dirigeants") or [], nom)
    return {
        "siren": siren,
        "denomination": nom,
        "nature_juridique": nj,
        "category": cat,
        "etat_administratif": etat,
        "date_creation": created,
        "age_years": age,
        "activite_principale": ape,
        "adresse": adresse,
        "code_postal": cp,
        "commune": comm,
        "lat": lat,
        "lon": lon,
        "dirigeants_physiques": phys,
        "dirigeants_moraux": moraux,
        "links": build_company_links(nom, siren, comm),
    }


def _collect_sitadel_permit_parcel_ids(map_store: MapGeoStore, comm_code: str) -> set[str]:
    """Récupère les identifiants parcellaires possédant un permis dans `sitadel_map.db`."""
    c = comm_code.strip().upper()
    cands = list(_PLM_EXPANSION[c]) + [c] if c in _PLM_EXPANSION else [c]
    placeholders = ", ".join("?" for _ in cands)
    out: set[str] = set()
    try:
        with sqlite3.connect(str(map_store.db_path), timeout=10.0) as conn:
            rows = conn.execute(
                f"SELECT DISTINCT parcel_id FROM map_permits WHERE comm_code IN ({placeholders}) AND parcel_id IS NOT NULL",
                cands,
            ).fetchall()
            for (pid,) in rows:
                if pid:
                    out.add(str(pid).strip().upper())
    except Exception as exc:
        logger.warning("Sitadel permit parcel lookup failed for %s: %s", comm_code, exc)
    return out


class PatrimoineService:
    """Orchestre les vues parcellaires Majic, la prospection sociétés INPI et la fiche parcelle unifiée."""

    def __init__(
        self,
        *,
        parcel_owners_client: ParcelOwnersClient,
        inpi_client: INPICompanyClient,
        geo_client: GeoClient,
        map_store: MapGeoStore,
        map_service: MapService,
        paris_client: ParisUrbanismeClient | None = None,
    ) -> None:
        self.parcel_owners_client = parcel_owners_client
        self.inpi_client = inpi_client
        self.geo_client = geo_client
        self.map_store = map_store
        self.map_service = map_service
        self.paris_client = paris_client
        self._http: httpx.AsyncClient | None = None
        self._rne_meta_cache: dict[str, dict[str, Any]] = {}
        self._rne_sem = asyncio.Semaphore(3)

    async def startup(self) -> None:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=6.0),
                headers={"User-Agent": "Sitadel-Explorer-SDES/1.0 (patrimoine)"},
            )

    async def shutdown(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _rne_get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._http is None:
            return {}
        async with self._rne_sem:
            try:
                r = await self._http.get(f"{RNE_API_BASE}{path}", params=params)
                if r.status_code == 200:
                    data = r.json()
                    return data if isinstance(data, dict) else {}
                logger.info("RNE %s HTTP %s", path, r.status_code)
            except Exception as exc:
                logger.warning("RNE %s error: %s", path, exc)
        return {}

    async def _prewarm_rne_ages_for_commune(
        self, comm_code: str, owner_types: set[str], max_pages: int = 3
    ) -> None:
        """Précharge en lot les `date_creation` des sociétés d'une commune via RNE `/search`."""
        nj_list: list[str] = []
        if "sci" in owner_types:
            nj_list.append("6540")
        if "sccv" in owner_types:
            nj_list.append("6541")
        if not nj_list:
            return
        for nj in nj_list:
            for page in range(1, max_pages + 1):
                data = await self._rne_get(
                    "/search",
                    {
                        "code_commune": comm_code,
                        "nature_juridique": nj,
                        "per_page": 25,
                        "page": page,
                    },
                )
                results = data.get("results") or []
                for raw in results:
                    s = clean_siren(raw.get("siren"))
                    if s:
                        self._rne_meta_cache[s] = {
                            "date_creation": raw.get("date_creation"),
                            "etat_administratif": raw.get("etat_administratif"),
                            "nature_juridique": raw.get("nature_juridique"),
                        }
                if len(results) < 25:
                    break

    async def _resolve_siren_meta(self, siren: str) -> dict[str, Any] | None:
        if siren in self._rne_meta_cache:
            return self._rne_meta_cache[siren]
        fresh = self.inpi_client._read_fresh_disk_entry(siren)
        if isinstance(fresh, dict):
            meta = {
                "date_creation": fresh.get("date_creation"),
                "etat_administratif": fresh.get("etat_administratif"),
                "nature_juridique": fresh.get("nature_juridique"),
            }
            self._rne_meta_cache[siren] = meta
            return meta
        gov = await self.inpi_client.fetch_company_governance(siren, resolve_parents=False)
        if gov and gov.get("found"):
            meta = {
                "date_creation": gov.get("date_creation"),
                "etat_administratif": gov.get("etat_administratif"),
                "nature_juridique": gov.get("nature_juridique"),
            }
            self._rne_meta_cache[siren] = meta
            return meta
        return None

    async def get_commune_parcels(
        self,
        comm_code: str,
        *,
        owner_types: list[str] | str | None = None,
        droit_groups: list[str] | str | None = None,
        include_parcelles: bool = True,
        include_locaux: bool = True,
        held_since_2019: bool = False,
        min_age_years: int | None = None,
        min_surface: int | None = None,
        max_surface: int | None = None,
        owner_query: str | None = None,
        with_permits_only: bool = False,
    ) -> dict[str, Any]:
        """Retourne les parcelles Majic à propriétaire personne morale identifié filtrées pour la carte."""
        clean_comm = re.sub(r"\s+", "", (comm_code or "").strip().upper())
        if not _COMM_RE.match(clean_comm):
            raise ValueError(f"Code commune invalide : {comm_code}")

        selected_types = _parse_owner_types(owner_types, include_ei=False)
        selected_droits = _parse_droit_groups(droit_groups)
        q_norm = strip_accents_lower(owner_query or "")

        summary = await self.parcel_owners_client.fetch_commune_majic_summary(
            clean_comm,
            include_parcelles=include_parcelles,
            include_locaux=include_locaux,
            check_2019=bool(held_since_2019),
        )
        raw_parcels: list[dict[str, Any]] = summary.get("parcels") or []
        permit_ids = (
            _collect_sitadel_permit_parcel_ids(self.map_store, clean_comm)
            if with_permits_only
            else set()
        )

        # Premier filtrage purement Majic / droit / surface / texte / permis
        stage1: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        stats_sci = 0
        stats_sccv = 0
        stats_soc = 0
        stats_pub = 0
        stats_held_2019 = 0
        stats_demembrement = 0
        stats_gestionnaire = 0
        stats_pleine_prop = 0
        stats_indivision = 0

        for p in raw_parcels:
            if held_since_2019 and not p.get("held_since_2019"):
                continue
            surf = p.get("surface_m2")
            if min_surface is not None and (surf is None or surf < min_surface):
                continue
            if max_surface is not None and (surf is None or surf > max_surface):
                continue
            if with_permits_only:
                if p["parcel_id"] not in permit_ids and (p.get("alt_parcel_id") or "") not in permit_ids:
                    continue

            matching_owners: list[dict[str, Any]] = []
            for o in p.get("owners") or []:
                if held_since_2019 and not o.get("held_since_2019"):
                    continue
                if o.get("category") not in selected_types:
                    continue
                d_group = o.get("droit_group") or classify_droit_group(
                    o.get("code_droit"),
                    o.get("forme_juridique"),
                    o.get("forme_juridique_abregee"),
                )
                if d_group not in selected_droits:
                    continue
                if q_norm:
                    hay = strip_accents_lower(f"{o.get('denomination') or ''} {o.get('raw_siren') or ''}")
                    if q_norm not in hay:
                        continue
                matching_owners.append({**o, "droit_group": d_group})

            if not matching_owners:
                continue
            stage1.append((p, matching_owners))

        # Enrichissement RNE/INPI `date_creation` si filtre d'ancienneté demandé
        rne_checked = 0
        rne_total = 0
        if min_age_years is not None and min_age_years > 0 and stage1:
            await self._prewarm_rne_ages_for_commune(clean_comm, selected_types, max_pages=3)
            all_sirens: list[str] = []
            seen_s: set[str] = set()
            for _, owners in stage1:
                for o in owners:
                    s = o.get("siren")
                    if s and s not in seen_s:
                        seen_s.add(s)
                        all_sirens.append(s)
            rne_total = len(all_sirens)

            # Prioriser les SIREN déjà en cache mémoire/disque, puis borner les appels réseau live à 60
            uncached_budget = 60
            targets: list[str] = []
            for s in all_sirens:
                if s in self._rne_meta_cache or self.inpi_client._read_fresh_disk_entry(s) is not None:
                    targets.append(s)
                elif uncached_budget > 0:
                    targets.append(s)
                    uncached_budget -= 1

            # Résolution rapide en lots de 12 (respecte le rate-limit de INPICompanyClient)
            for i in range(0, len(targets), 12):
                chunk = targets[i : i + 12]
                await asyncio.gather(*(self._resolve_siren_meta(s) for s in chunk), return_exceptions=True)
            rne_checked = sum(1 for s in all_sirens if s in self._rne_meta_cache)

        final_parcels: list[dict[str, Any]] = []
        today = date.today()
        for p, owners in stage1:
            enriched_owners: list[tuple[dict[str, Any], float | None, str | None, str]] = []
            for o in owners:
                s = o.get("siren")
                meta = self._rne_meta_cache.get(s) if s else None
                dc = meta.get("date_creation") if meta else None
                age = compute_age_years(dc, today=today)
                if min_age_years is not None and min_age_years > 0:
                    if age is None or age < min_age_years:
                        continue
                d_group = o.get("droit_group") or "pleine_propriete"
                base_cat = o["category"]
                if d_group == "gestionnaire":
                    owner_disp_cat = "gestionnaire"
                elif d_group == "demembrement":
                    owner_disp_cat = "demembrement"
                elif base_cat == "sci" and ((age is not None and age >= 10.0) or o.get("held_since_2019")):
                    owner_disp_cat = "sci_old"
                else:
                    owner_disp_cat = base_cat
                enriched_owners.append((o, age, dc, owner_disp_cat))

            if not enriched_owners:
                continue

            # Choix de la catégorie dominante : Démembrement > SCI ≥10 ans > SCI > SCCV > Société > Public > Syndic/Gestionnaire
            enriched_owners.sort(
                key=lambda tup: (
                    _CATEGORY_PRIORITY.get(tup[3], 9),
                    -(tup[1] or 0.0),
                )
            )
            primary_o, primary_age, primary_dc, display_cat = enriched_owners[0]
            cat = primary_o["category"]
            primary_droit_group = primary_o.get("droit_group") or "pleine_propriete"

            direct_owner_keys = {
                f"{(t[0].get('raw_siren') or '')}|{t[0]['denomination'].upper()}"
                for t in enriched_owners
                if t[0].get("droit_group") in ("pleine_propriete", "demembrement")
            }
            direct_owners_count = len(direct_owner_keys)
            is_indivision = direct_owners_count >= 2

            if display_cat == "gestionnaire":
                stats_gestionnaire += 1
            elif display_cat == "demembrement":
                stats_demembrement += 1
            else:
                stats_pleine_prop += 1
                if cat == "sci":
                    stats_sci += 1
                elif cat == "sccv":
                    stats_sccv += 1
                elif cat == "societe":
                    stats_soc += 1
                else:
                    stats_pub += 1
            if is_indivision:
                stats_indivision += 1
            if p.get("held_since_2019"):
                stats_held_2019 += 1

            final_parcels.append(
                {
                    "parcel_id": p["parcel_id"],
                    "alt_parcel_id": p.get("alt_parcel_id"),
                    "category": display_cat,
                    "base_category": cat,
                    "primary_droit": primary_o.get("code_droit_libelle") or primary_o.get("code_droit"),
                    "primary_droit_code": primary_o.get("code_droit"),
                    "primary_droit_group": primary_droit_group,
                    "owners_count": len(enriched_owners),
                    "direct_owners_count": direct_owners_count,
                    "is_indivision": is_indivision,
                    "primary_owner": primary_o["denomination"],
                    "primary_siren": primary_o.get("siren"),
                    "primary_forme": primary_o.get("forme_juridique_abregee") or primary_o.get("forme_juridique"),
                    "primary_age_years": primary_age,
                    "primary_created_at": primary_dc,
                    "held_since_2019": bool(p.get("held_since_2019")),
                    "surface_m2": p.get("surface_m2"),
                }
            )

        return {
            "comm_code": clean_comm,
            "millesime": summary.get("millesime"),
            "checked_2019": bool(summary.get("checked_2019")),
            "source_url": FPMU_DATASET_URL,
            "stats": {
                "total_majic_parcels": summary.get("total_majic_parcels", 0),
                "matched_parcels": len(final_parcels),
                "sci_count": stats_sci,
                "sccv_count": stats_sccv,
                "societe_count": stats_soc,
                "public_count": stats_pub,
                "pleine_propriete_count": stats_pleine_prop,
                "demembrement_count": stats_demembrement,
                "gestionnaire_count": stats_gestionnaire,
                "indivision_count": stats_indivision,
                "held_2019_count": stats_held_2019,
                "rne_checked_sirens": rne_checked,
                "rne_total_sirens": rne_total,
            },
            "parcels": final_parcels,
        }

    async def get_companies_by_area(
        self,
        *,
        lat: float,
        lon: float,
        radius_km: float = 0.35,
        owner_types: list[str] | str | None = None,
        min_age_years: int | None = None,
        active_only: bool = True,
        q: str | None = None,
        max_pages: int = 4,
    ) -> dict[str, Any]:
        """Retourne toutes les sociétés RNE/INPI autour d'un point groupées par adresse exacte."""
        selected_types = _parse_owner_types(owner_types, include_ei=True)
        radius_clamped = max(0.03, min(2.5, float(radius_km)))
        pages_clamped = max(1, min(6, int(max_pages)))

        nj_param: str | None = None
        if len(selected_types) < len(_VALID_OWNER_TYPES):
            codes: list[str] = []
            for t in selected_types:
                codes.extend(_CATEGORY_TO_NJ.get(t, ()))
            if codes and len(codes) <= 8:
                nj_param = ",".join(dict.fromkeys(codes))

        raw_results: list[dict[str, Any]] = []
        total_api = 0
        for page in range(1, pages_clamped + 1):
            params: dict[str, Any] = {
                "lat": round(lat, 6),
                "long": round(lon, 6),
                "radius": round(radius_clamped, 3),
                "per_page": 25,
                "page": page,
            }
            if nj_param:
                params["nature_juridique"] = nj_param
            if active_only:
                params["etat_administratif"] = "A"
            if q and q.strip():
                params["q"] = q.strip()
            data = await self._rne_get("/near_point", params)
            if page == 1:
                total_api = int(data.get("total_results") or 0)
            batch = data.get("results") or []
            raw_results.extend(batch)
            if len(batch) < 25:
                break

        today = date.today()
        seen_sirens: set[str] = set()
        clusters_map: dict[str, dict[str, Any]] = {}
        matched_companies = 0
        sci_count = 0

        for raw in raw_results:
            comp = _format_rne_company(raw, today=today)
            if not comp or comp["siren"] in seen_sirens:
                continue
            seen_sirens.add(comp["siren"])
            if active_only and comp["etat_administratif"] not in (None, "A"):
                continue
            if comp["category"] not in selected_types:
                continue
            if min_age_years is not None and min_age_years > 0:
                if comp["age_years"] is None or comp["age_years"] < min_age_years:
                    continue
            if comp["lat"] is None or comp["lon"] is None:
                continue

            matched_companies += 1
            if comp["category"] in ("sci", "sccv"):
                sci_count += 1

            # Groupement propre par adresse (arrondi ~1m)
            key = f"{comp['lat']:.5f}|{comp['lon']:.5f}"
            grp = clusters_map.get(key)
            if grp is None:
                grp = {
                    "address": comp["adresse"] or f"{comp['lat']:.5f}, {comp['lon']:.5f}",
                    "lat": comp["lat"],
                    "lon": comp["lon"],
                    "count": 0,
                    "sci_count": 0,
                    "oldest_age_years": None,
                    "companies": [],
                }
                clusters_map[key] = grp
            grp["count"] += 1
            if comp["category"] in ("sci", "sccv"):
                grp["sci_count"] += 1
            if comp["age_years"] is not None:
                if grp["oldest_age_years"] is None or comp["age_years"] > grp["oldest_age_years"]:
                    grp["oldest_age_years"] = comp["age_years"]
            grp["companies"].append(comp)

        return {
            "total_api": total_api,
            "matched_companies": matched_companies,
            "sci_count": sci_count,
            "address_count": len(clusters_map),
            "clusters": list(clusters_map.values()),
        }

    async def get_parcel_profile(
        self,
        parcel_id: str,
        *,
        lon: float | None = None,
        lat: float | None = None,
        comm_code: str | None = None,
    ) -> dict[str, Any]:
        """Fiche parcelle complète (style Pappers) : Majic + 2019 + sociétés INPI + dirigeants + permis."""
        ref = parse_parcel_ref(parcel_id=parcel_id, comm_code=comm_code)
        if ref is None:
            raise ValueError(f"Identifiant parcellaire invalide : {parcel_id}")

        majic_res, held_2019_sirens = await asyncio.gather(
            self.parcel_owners_client.lookup_many([ref]),
            self.parcel_owners_client.check_parcel_held_since_2019(ref),
        )
        parcel_majic = (majic_res.get("parcels") or [{}])[0]

        # Centroïde exact via Géoplateforme si absent
        resolved_lon, resolved_lat = lon, lat
        address_hint: str | None = None
        if resolved_lon is None or resolved_lat is None:
            try:
                gp = await self.geo_client.lookup_parcel_geopf(ref["parcel_id"])
                if gp:
                    resolved_lon = gp.get("lon")
                    resolved_lat = gp.get("lat")
            except Exception as exc:
                logger.info("Geopf parcel lookup failed for %s: %s", ref["parcel_id"], exc)

        # Sociétés domiciliées à l'adresse (35 m autour du centroïde parcelle)
        companies_at_address: list[dict[str, Any]] = []
        if resolved_lon is not None and resolved_lat is not None:
            area = await self.get_companies_by_area(
                lat=resolved_lat,
                lon=resolved_lon,
                radius_km=0.04,
                active_only=False,
                max_pages=2,
            )
            for cl in area.get("clusters") or []:
                if not address_hint and cl.get("address"):
                    address_hint = cl["address"]
                companies_at_address.extend(cl.get("companies") or [])

        # Permis Sitadel présents dans l'index local `sitadel_map.db`
        all_params = ProjectSearchParams(datasets=["logements", "locaux", "amenager", "demolir"])
        permits = await self.map_store.query_inspect(
            all_params,
            parcel_id=ref["parcel_id"],
            lon=resolved_lon,
            lat=resolved_lat,
            radius_m=30.0,
        )

        # Consolidation des propriétaires Majic + enrichissement RNE (date création, âge, dirigeants)
        raw_owners = [
            *[{**o, "scope": "parcelle"} for o in (parcel_majic.get("parcel_owners") or [])],
            *[{**o, "scope": "local"} for o in (parcel_majic.get("local_owners") or [])],
        ]
        unique_real_sirens = list(
            dict.fromkeys(o["siren"] for o in raw_owners if o.get("siren"))
        )[:12]
        gov_list = await asyncio.gather(
            *(self.inpi_client.fetch_company_governance(s, resolve_parents=False) for s in unique_real_sirens),
            return_exceptions=True,
        )
        gov_by_siren: dict[str, dict[str, Any]] = {}
        for s, g in zip(unique_real_sirens, gov_list):
            if isinstance(g, dict) and g.get("found"):
                gov_by_siren[s] = g

        today = date.today()
        majic_siren_set: set[str] = set()
        enriched_owners: list[dict[str, Any]] = []
        linked_people: list[dict[str, Any]] = []
        seen_people: set[str] = set()

        def _add_person(p: dict[str, Any], company_name: str, company_siren: str | None, relation: str) -> None:
            nom = str(p.get("full_name") or p.get("nom_complet") or p.get("denomination") or "").strip()
            if not nom:
                return
            key = f"{nom.upper()}|{company_siren or ''}|{relation}"
            if key in seen_people:
                return
            seen_people.add(key)
            birth_year = p.get("annee_de_naissance")
            person_age = _compute_person_age(birth_year, today=today)
            linked_people.append(
                {
                    "nom_complet": nom,
                    "qualite": p.get("qualite"),
                    "annee_de_naissance": birth_year,
                    "age_ans": person_age,
                    "type": "morale" if p.get("denomination") else "physique",
                    "company_name": company_name,
                    "company_siren": company_siren,
                    "relation": relation,
                    "links": p.get("links") or build_person_links(nom, company_name),
                }
            )

        for o in raw_owners:
            s = o.get("siren")
            raw_s = (o.get("raw_siren") or "").upper()
            if s:
                majic_siren_set.add(s)
            gov = gov_by_siren.get(s) if s else None
            dc = gov.get("date_creation") if gov else None
            age = compute_age_years(dc, today=today)
            nj = gov.get("nature_juridique") if gov else None
            cat = classify_owner_category(
                nj,
                o.get("forme_juridique_abregee"),
                None,
            )
            d_group = classify_droit_group(
                o.get("code_droit"),
                nj,
                o.get("forme_juridique_abregee"),
            )
            held_2019 = bool(raw_s and raw_s in held_2019_sirens)
            raw_dir_phys = (gov.get("dirigeants_physiques") or []) if gov else []
            dir_phys = [
                {**dp, "age_ans": _compute_person_age(dp.get("annee_de_naissance"), today=today)}
                for dp in raw_dir_phys
            ]
            dir_ages = [dp["age_ans"] for dp in dir_phys if dp.get("age_ans") is not None]
            max_dir_age = max(dir_ages) if dir_ages else None
            dir_moraux = (gov.get("dirigeants_moraux") or []) if gov else []
            enriched_owners.append(
                {
                    **o,
                    "category": cat,
                    "droit_group": d_group,
                    "date_creation": dc,
                    "age_years": age,
                    "etat_administratif": gov.get("etat_administratif") if gov else None,
                    "held_since_2019": held_2019,
                    "dirigeants_physiques": dir_phys,
                    "dirigeants_moraux": dir_moraux,
                    "max_dirigeant_age": max_dir_age,
                    "has_senior_dirigeant": bool(max_dir_age is not None and max_dir_age >= 70),
                }
            )
            rel_label = (
                "Syndic / Gestionnaire (Majic)"
                if d_group == "gestionnaire"
                else ("Démembrement (Majic)" if d_group == "demembrement" else "Propriétaire Majic")
            )
            for dp in dir_phys:
                _add_person(dp, o["denomination"], s, rel_label)
            for dm in dir_moraux:
                _add_person(dm, o["denomination"], s, "Dirigeant moral (Majic)")

        # Trier les propriétaires : Démembrement & Pleine propriété d'abord, Syndics/Gestionnaires en bas
        enriched_owners.sort(
            key=lambda item: (
                _DRAWER_DROIT_ORDER.get(item.get("droit_group") or "pleine_propriete", 9),
                _CATEGORY_PRIORITY.get(item.get("category") or "societe", 9),
                -(item.get("age_years") or 0.0),
            )
        )
        direct_owner_keys = {
            f"{(o.get('raw_siren') or '')}|{o['denomination'].upper()}"
            for o in enriched_owners
            if o.get("droit_group") in ("pleine_propriete", "demembrement")
        }
        direct_owners_count = len(direct_owner_keys)

        # Croisement : marquer les sociétés domiciliées qui sont AUSSI propriétaires Majic
        for comp in companies_at_address:
            comp["is_majic_owner"] = comp["siren"] in majic_siren_set
            for dp in comp.get("dirigeants_physiques") or []:
                _add_person(dp, comp["denomination"], comp["siren"], "Société à l'adresse")

        # Enrichissement spécifique Paris Open Data v2.1 (< 6 mois nommés + historique PC)
        paris_urbanisme: dict[str, Any] | None = None
        if self.paris_client is not None and is_paris_comm_code(ref["comm_code"]):
            try:
                paris_urbanisme = await self.paris_client.inspect_paris_parcel(
                    comm_code=ref["comm_code"],
                    lon=resolved_lon,
                    lat=resolved_lat,
                    address_hint=address_hint,
                    majic_owners=enriched_owners,
                )
                if (
                    not address_hint
                    and isinstance(paris_urbanisme, dict)
                    and isinstance(paris_urbanisme.get("address"), dict)
                ):
                    address_hint = paris_urbanisme["address"].get("label")
            except Exception as exc:
                logger.warning("Paris Open Data inspection failed for %s: %s", ref["parcel_id"], exc)

        paris_count = (
            len(paris_urbanisme.get("recent_permits") or [])
            + len(paris_urbanisme.get("historic_permits") or [])
            if isinstance(paris_urbanisme, dict)
            else 0
        )

        return {
            "parcel_id": ref["parcel_id"],
            "comm_code": ref["comm_code"],
            "section": ref["section"],
            "numero": f"{ref['numero_parcelle']:04d}",
            "lat": resolved_lat,
            "lon": resolved_lon,
            "address_hint": address_hint,
            "millesime_majic": parcel_majic.get("millesime"),
            "source_url": FPMU_DATASET_URL,
            "found_majic": bool(parcel_majic.get("found")),
            "held_since_2019": bool(held_2019_sirens),
            "direct_owners_count": direct_owners_count,
            "is_indivision": direct_owners_count >= 2,
            "owners": enriched_owners,
            "companies_at_address": companies_at_address,
            "linked_people": linked_people,
            "permits": permits,
            "paris_urbanisme": paris_urbanisme,
            "counts": {
                "owners": len(enriched_owners),
                "companies": len(companies_at_address),
                "people": len(linked_people),
                "permits": len(permits),
                "paris_urbanisme": paris_count,
            },
        }

    async def search_patrimoine(self, q: str) -> dict[str, Any]:
        """Recherche unifiée style Pappers : parcelles, adresses, communes ET entreprises RNE."""
        clean_q = (q or "").strip()
        if len(clean_q) < 2:
            return {"query": clean_q, "items": []}

        geo_res, rne_res = await asyncio.gather(
            self.map_service.search_geo(clean_q),
            self._rne_get("/search", {"q": clean_q, "per_page": 5}),
            return_exceptions=True,
        )

        items: list[dict[str, Any]] = []
        if isinstance(geo_res, dict):
            for it in (geo_res.get("results") or [])[:6]:
                items.append(it)

        if isinstance(rne_res, dict):
            today = date.today()
            for raw in (rne_res.get("results") or [])[:5]:
                comp = _format_rne_company(raw, today=today)
                if comp and comp["lat"] is not None and comp["lon"] is not None:
                    items.append(
                        {
                            "kind": "entreprise",
                            "label": f"{comp['denomination']} ({comp['siren']})",
                            "subtitle": f"{comp['adresse'] or ''} · Créée {comp['date_creation'] or '—'}",
                            "siren": comp["siren"],
                            "lat": comp["lat"],
                            "lon": comp["lon"],
                            "zoom": 17.0,
                            "category": comp["category"],
                        }
                    )

        return {"query": clean_q, "items": items}
