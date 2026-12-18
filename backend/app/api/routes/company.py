"""Routes d'enrichissement RNE / INPI (dirigeants, structures mères SCCV et liens de prospection)."""

from fastapi import APIRouter, Query, Request

from app.clients.inpi_client import clean_siren
from app.core.exceptions import SDESValidationError

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("/batch")
async def get_companies_batch(
    request: Request,
    sirens: str = Query("", description="Liste de SIREN (9 chiffres) séparés par des virgules (max 20)"),
) -> dict:
    """Retourne la synthèse dirigeants niveau 1 pour un lot de SIREN."""
    inpi_client = request.app.state.inpi_client
    raw_list = [s.strip() for s in sirens.split(",") if s.strip()]
    companies = await inpi_client.fetch_batch_summary(raw_list)
    return {"companies": companies}


@router.get("/{siren}")
async def get_company_governance(
    request: Request,
    siren: str,
) -> dict:
    """Retourne les dirigeants RNE/INPI complets et la résolution niveau 2 des sociétés mères."""
    cleaned = clean_siren(siren)
    if not cleaned:
        raise SDESValidationError("Le numéro SIREN doit comporter exactement 9 chiffres.")
    inpi_client = request.app.state.inpi_client
    return await inpi_client.fetch_company_governance(cleaned, resolve_parents=True)
