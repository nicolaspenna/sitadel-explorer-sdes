"""Routes API du 4e onglet Patrimoine (parcelles Majic, sociétés INPI par adresse, fiche unifiée)."""

from typing import Any

from fastapi import APIRouter, Path as ApiPath, Query, Request

from app.core.exceptions import SDESValidationError

router = APIRouter(prefix="/patrimoine", tags=["patrimoine"])


@router.get("/commune/{comm_code}")
async def get_patrimoine_commune(
    request: Request,
    comm_code: str = ApiPath(..., min_length=5, max_length=6),
    owner_types: str | None = Query(default=None),
    droit_groups: str | None = Query(default=None),
    include_parcelles: bool = Query(default=True),
    include_locaux: bool = Query(default=True),
    held_since_2019: bool = Query(default=False),
    min_age_years: int | None = Query(default=None, ge=0, le=150),
    min_surface: int | None = Query(default=None, ge=0),
    max_surface: int | None = Query(default=None, ge=0),
    owner_query: str | None = Query(default=None),
    with_permits_only: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.patrimoine_service
    try:
        return await svc.get_commune_parcels(
            comm_code,
            owner_types=owner_types,
            droit_groups=droit_groups,
            include_parcelles=include_parcelles,
            include_locaux=include_locaux,
            held_since_2019=held_since_2019,
            min_age_years=min_age_years,
            min_surface=min_surface,
            max_surface=max_surface,
            owner_query=owner_query,
            with_permits_only=with_permits_only,
        )
    except ValueError as exc:
        raise SDESValidationError(str(exc)) from exc


@router.get("/companies")
async def get_patrimoine_companies(
    request: Request,
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_km: float = Query(default=0.35, ge=0.03, le=2.5),
    owner_types: str | None = Query(default=None),
    min_age_years: int | None = Query(default=None, ge=0, le=150),
    active_only: bool = Query(default=True),
    q: str | None = Query(default=None),
    max_pages: int = Query(default=4, ge=1, le=6),
) -> dict[str, Any]:
    svc = request.app.state.patrimoine_service
    return await svc.get_companies_by_area(
        lat=lat,
        lon=lon,
        radius_km=radius_km,
        owner_types=owner_types,
        min_age_years=min_age_years,
        active_only=active_only,
        q=q,
        max_pages=max_pages,
    )


@router.get("/parcel/{parcel_id}")
async def get_patrimoine_parcel(
    request: Request,
    parcel_id: str = ApiPath(..., min_length=10, max_length=18),
    lon: float | None = Query(default=None, ge=-180.0, le=180.0),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    comm_code: str | None = Query(default=None),
) -> dict[str, Any]:
    svc = request.app.state.patrimoine_service
    try:
        return await svc.get_parcel_profile(
            parcel_id,
            lon=lon,
            lat=lat,
            comm_code=comm_code,
        )
    except ValueError as exc:
        raise SDESValidationError(str(exc)) from exc


@router.get("/search")
async def search_patrimoine(
    request: Request,
    q: str = Query(..., min_length=2, max_length=120),
) -> dict[str, Any]:
    svc = request.app.state.patrimoine_service
    return await svc.search_patrimoine(q)
