"""Routes API de l'onglet Carte (tuiles MVT, choroplèthe, stats, inspection filtrée, géocodage)."""

from typing import Any

from fastapi import APIRouter, Depends, Path as ApiPath, Query, Request, Response

from app.core.config import MAP_ON_DEMAND_HYDRATE_LIMIT
from app.core.exceptions import SDESValidationError
from app.schemas.filters import ProjectSearchParams, parse_search_params_from_query

router = APIRouter(prefix="/map", tags=["map"])


def _parse_bbox(raw_bbox: str | None) -> tuple[float, float, float, float] | None:
    if not raw_bbox or not raw_bbox.strip():
        return None
    parts = [p.strip() for p in raw_bbox.split(",")]
    if len(parts) != 4:
        raise SDESValidationError("bbox invalide : 4 coordonnées attendues (minLon,minLat,maxLon,maxLat).")
    try:
        vals = tuple(float(p) for p in parts)
    except ValueError as exc:
        raise SDESValidationError("bbox invalide : valeurs numériques attendues.") from exc
    if vals[0] > vals[2] or vals[1] > vals[3]:
        raise SDESValidationError("bbox invalide : bornes min > max.")
    return vals  # type: ignore[return-value]


@router.get("/status")
async def get_map_status(request: Request) -> dict[str, Any]:
    """Retourne l'état d'indexation de la base spatiale `sitadel_map.db`."""
    svc = request.app.state.map_service
    return await svc.get_status()


@router.get("/tiles/{z}/{x}/{y}.pbf")
async def get_map_tile(
    request: Request,
    z: int = ApiPath(..., ge=0, le=20),
    x: int = ApiPath(..., ge=0),
    y: int = ApiPath(..., ge=0),
    companies_only: bool = Query(default=False),
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> Response:
    """Sert une tuile vectorielle Mapbox Vector Tile (.pbf) filtrée par les critères utilisateur."""
    max_coord = 1 << z
    if x >= max_coord or y >= max_coord:
        return Response(
            content=b"",
            media_type="application/vnd.mapbox-vector-tile",
            headers={"Cache-Control": "no-store"},
        )
    svc = request.app.state.map_service
    pbf = await svc.get_tile_pbf(z, x, y, params, companies_only=companies_only)
    return Response(
        content=pbf,
        media_type="application/vnd.mapbox-vector-tile",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/choropleth")
async def get_map_choropleth(
    request: Request,
    level: str = Query(default="departement"),
    parent_code: str | None = Query(default=None),
    companies_only: bool = Query(default=False),
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> dict[str, Any]:
    """Agrégats choroplèthes par département ou commune selon les filtres actifs."""
    svc = request.app.state.map_service
    return await svc.get_choropleth(
        level,
        params,
        companies_only=companies_only,
        parent_code=parent_code,
    )


@router.get("/stats")
async def get_map_stats(
    request: Request,
    level: str = Query(default="france"),
    code: str | None = Query(default=None),
    bbox: str | None = Query(default=None),
    companies_only: bool = Query(default=False),
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> dict[str, Any]:
    """Statistiques latérales (KPIs, répartition 4 fichiers, série mensuelle, états)."""
    parsed_bbox = _parse_bbox(bbox)
    svc = request.app.state.map_service
    return await svc.get_stats(
        params,
        companies_only=companies_only,
        level=level,
        code=code,
        bbox=parsed_bbox,
    )


@router.get("/inspect")
async def inspect_map_location(
    request: Request,
    parcel_id: str | None = Query(default=None),
    dataset: str | None = Query(default=None),
    permit_id: str | None = Query(default=None),
    lon: float | None = Query(default=None, ge=-180.0, le=180.0),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    radius_m: float = Query(default=45.0, ge=1.0, le=5000.0),
    companies_only: bool = Query(default=False),
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> dict[str, Any]:
    """Retourne les permis situés sur le point ou la parcelle cliquée dans le filtre utilisateur."""
    svc = request.app.state.map_service
    return await svc.inspect_location(
        params,
        companies_only=companies_only,
        parcel_id=parcel_id,
        dataset=dataset,
        permit_id=permit_id,
        lon=lon,
        lat=lat,
        radius_m=radius_m,
    )


@router.get("/search-geo")
async def search_map_geo(
    request: Request,
    q: str = Query(..., min_length=2, max_length=120),
) -> dict[str, Any]:
    """Recherche géographique unifiée (parcelle 14 car., régions, départements, communes, adresses BAN)."""
    svc = request.app.state.map_service
    return await svc.search_geo(q)


@router.post("/hydrate")
async def hydrate_map_from_dido(
    request: Request,
    max_rows: int = Query(default=MAP_ON_DEMAND_HYDRATE_LIMIT, ge=10, le=10000),
    companies_only: bool = Query(default=False),
    bbox: str | None = Query(default=None),
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> dict[str, Any]:
    """Charge à la demande depuis l'API DiDo les permis d'un filtre (et d'une zone `bbox` optionnelle)."""
    parsed_bbox = _parse_bbox(bbox)
    svc = request.app.state.map_service
    return await svc.hydrate_filter_from_dido(
        params,
        companies_only=companies_only,
        max_rows=max_rows,
        bbox=parsed_bbox,
    )


@router.post("/upgrade-commune/{comm_code}")
async def upgrade_commune_cadastre(
    request: Request,
    comm_code: str,
) -> dict[str, Any]:
    """Télécharge le cadastre Etalab d'une commune et positionne ses permis aux centroïdes parcellaires."""
    svc = request.app.state.map_service
    return await svc.upgrade_commune_cadastre(comm_code)
