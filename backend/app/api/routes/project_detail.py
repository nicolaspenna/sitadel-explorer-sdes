"""Route de fiche projet exhaustive (100 % des colonnes du schéma officiel)."""

from fastapi import APIRouter, Request

from app.schemas.project import ProjectDetail

router = APIRouter(prefix="/projects", tags=["project-detail"])


@router.get("/{dataset}/{permit_id}", response_model=ProjectDetail)
async def get_project_detail(
    request: Request,
    dataset: str,
    permit_id: str,
) -> ProjectDetail:
    """Retourne la fiche complète catégorisée et la fiche synthèse Markdown d'un projet."""
    detail_service = request.app.state.detail_service
    return await detail_service.get_project_detail(dataset, permit_id)
