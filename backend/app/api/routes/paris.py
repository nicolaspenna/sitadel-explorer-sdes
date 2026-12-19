"""Routes API dédiées à Paris Open Data v2.1 (dossiers < 6 mois nommés, historique PC et scan cibles Majic)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from app.clients.paris_urbanisme_client import (
    PARIS_HIST_PAGE_URL,
    PARIS_RECENTS_PAGE_URL,
    comm_code_to_paris_arr,
    is_paris_comm_code,
)
from app.core.exceptions import SDESValidationError

router = APIRouter(prefix="/paris", tags=["paris"])


class ParisScanParcelItem(BaseModel):
    parcel_id: str = Field(..., min_length=10, max_length=18)
    lon: float = Field(..., ge=-180.0, le=180.0)
    lat: float = Field(..., ge=-90.0, le=90.0)
    primary_owner: str | None = None
    primary_siren: str | None = None
    primary_forme: str | None = None
    base_category: str | None = None
    primary_droit_group: str | None = None
    direct_owners_count: int = 1
    is_indivision: bool = False
    surface_m2: int | None = None


class ParisScanTargetsRequest(BaseModel):
    parcels: list[ParisScanParcelItem] = Field(..., min_length=1, max_length=25)


_PC_PRIORITY = {
    "zero_pc": 0,
    "single_old_pc": 1,
    "old_pc_only": 2,
    "recent_pc": 3,
    "address_unresolved": 4,
}


@router.get("/recent")
async def get_paris_recent_permits(
    request: Request,
    lat: float | None = Query(default=None, ge=48.78, le=48.95),
    lon: float | None = Query(default=None, ge=2.20, le=2.50),
    radius_m: int = Query(default=450, ge=20, le=2500),
    comm_code: str | None = Query(default=None),
    only_pc: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=100),
) -> dict[str, Any]:
    """Retourne les dossiers récents (< 6 mois) Paris Open Data avec noms des demandeurs."""
    client = request.app.state.paris_client
    arr_num: int | None = None
    if comm_code:
        arr_info = comm_code_to_paris_arr(comm_code)
        if arr_info is None and comm_code.strip() != "75056":
            raise SDESValidationError(f"Code commune hors Paris : {comm_code}")
        arr_num = arr_info[1] if arr_info else None

    return await client.fetch_recent_permits_area(
        lat=lat,
        lon=lon,
        radius_m=radius_m,
        arr_num=arr_num,
        only_pc=only_pc,
        q=q,
        limit=limit,
    )


@router.post("/scan-targets")
async def scan_paris_targets(
    request: Request,
    body: ParisScanTargetsRequest,
) -> dict[str, Any]:
    """Croise un lot de parcelles Majic parisiennes (SCI monopropriété / indivision) avec l'historique PC Paris."""
    client = request.app.state.paris_client
    valid_items = [p for p in body.parcels if is_paris_comm_code(p.parcel_id[:5])]
    if not valid_items:
        raise SDESValidationError("Aucune parcelle parisienne valide dans la sélection.")

    async def _scan_one(item: ParisScanParcelItem) -> dict[str, Any]:
        comm = item.parcel_id[:5].upper()
        # Reconstituer un profil owner minimal pour le diagnostic Majic × PC
        synthetic_owners: list[dict[str, Any]] = []
        count = max(1, int(item.direct_owners_count or 1))
        for idx in range(count):
            synthetic_owners.append(
                {
                    "raw_siren": item.primary_siren if idx == 0 else f"CO_{idx}",
                    "denomination": (item.primary_owner or "Propriétaire PM") if idx == 0 else f"Co-propriétaire #{idx + 1}",
                    "category": item.base_category or "sci",
                    "droit_group": item.primary_droit_group or "pleine_propriete",
                }
            )
        res = await client.inspect_paris_parcel(
            comm_code=comm,
            lon=item.lon,
            lat=item.lat,
            majic_owners=synthetic_owners,
        )
        diag = (res or {}).get("diagnostic") or {}
        return {
            "parcel_id": item.parcel_id.upper(),
            "lon": item.lon,
            "lat": item.lat,
            "primary_owner": item.primary_owner,
            "primary_siren": item.primary_siren,
            "primary_forme": item.primary_forme,
            "base_category": item.base_category,
            "primary_droit_group": item.primary_droit_group,
            "is_indivision": item.is_indivision,
            "direct_owners_count": item.direct_owners_count,
            "surface_m2": item.surface_m2,
            "address": (res or {}).get("address", {}).get("label") if isinstance((res or {}).get("address"), dict) else None,
            "pc_status": diag.get("pc_status") or "address_unresolved",
            "pc_status_label": diag.get("pc_status_label") or "",
            "pc_count": diag.get("pc_count", 0),
            "historic_total": diag.get("historic_total", 0),
            "recent_total": diag.get("recent_total", 0),
            "last_pc_year": diag.get("last_pc_year"),
            "last_pc_age_years": diag.get("last_pc_age_years"),
            "target_match": bool(diag.get("target_match")),
            "verdict": diag.get("verdict") or "",
            "matched_demandeurs": diag.get("matched_demandeurs") or [],
        }

    results = await asyncio.gather(*(_scan_one(it) for it in valid_items))
    results_sorted = sorted(
        results,
        key=lambda r: (
            0 if r["target_match"] else 1,
            _PC_PRIORITY.get(r["pc_status"], 9),
            -(r["surface_m2"] or 0),
        ),
    )

    zero_pc_count = sum(1 for r in results_sorted if r["pc_status"] == "zero_pc")
    old_pc_count = sum(1 for r in results_sorted if r["pc_status"] in ("single_old_pc", "old_pc_only"))
    target_matches = sum(1 for r in results_sorted if r["target_match"])

    return {
        "scanned": len(results_sorted),
        "target_matches": target_matches,
        "zero_pc_count": zero_pc_count,
        "old_pc_count": old_pc_count,
        "items": results_sorted,
        "source_urls": {
            "recents": PARIS_RECENTS_PAGE_URL,
            "historique": PARIS_HIST_PAGE_URL,
        },
    }
