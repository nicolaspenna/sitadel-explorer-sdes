"""Routes de recherche paginée et d'histogrammes / facettes Sitadel."""

from fastapi import APIRouter, Depends, Request

from app.schemas.filters import ProjectSearchParams, parse_search_params_from_query
from app.schemas.project import HistogramsResponse, SearchResponse

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=SearchResponse)
async def search_projects(
    request: Request,
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> SearchResponse:
    """Recherche filtrée, triée et paginée sur 1 ou plusieurs fichiers Sitadel."""
    search_service = request.app.state.search_service
    return await search_service.search(params)


@router.get("/histograms", response_model=HistogramsResponse)
async def get_project_histograms(
    request: Request,
    params: ProjectSearchParams = Depends(parse_search_params_from_query),
) -> HistogramsResponse:
    """Retourne les histogrammes verticaux (années, mois) et compteurs de facettes latérales."""
    search_service = request.app.state.search_service
    return await search_service.get_histograms_and_facets(params)
