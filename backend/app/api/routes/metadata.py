"""Routes de métadonnées, santé et autocomplétion géographique COG."""

from typing import Any
from fastapi import APIRouter, Query, Request

from app.core.config import ACTIVE_MILLESIME
from app.core.utils import strip_accents_lower

router = APIRouter(tags=["metadata"])


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """Vérifie l'état de l'API et le chargement des dictionnaires SDES."""
    registry = request.app.state.registry
    return {
        "status": "ok",
        "millesime": ACTIVE_MILLESIME,
        "datasets": {
            ds: {
                "rid": meta["rid"],
                "rows": meta["rows"],
                "columns_count": len(registry.column_order_by_dataset[ds]),
            }
            for ds, meta in registry.datasets_meta.items()
        },
        "naf_codes_loaded": len(registry.naf_codes),
        "regions_loaded": len(registry.regions),
        "departements_loaded": len(registry.departements),
    }


@router.get("/metadata")
async def get_metadata(request: Request) -> dict[str, Any]:
    """Retourne les schémas complets des 4 fichiers, les 10 catégories et les référentiels."""
    return request.app.state.metadata_cache


@router.get("/locations/suggest")
async def suggest_locations(
    request: Request,
    q: str = Query(..., min_length=2, max_length=80),
) -> dict[str, Any]:
    """Autocomplétion unifiée : Régions, Départements, Communes (COG 2024) et Codes postaux."""
    registry = request.app.state.registry
    client = request.app.state.sdes_client

    raw = q.strip()
    if len(raw) < 2:
        return {"query": raw, "suggestions": []}
    norm = strip_accents_lower(raw)
    suggestions: list[dict[str, Any]] = []

    # 1. Départements (en mémoire)
    for code, dep in registry.departements.items():
        dep_norm = strip_accents_lower(dep.name)
        if code.lower().startswith(norm) or norm in dep_norm:
            suggestions.append(
                {
                    "kind": "departement",
                    "code": code,
                    "label": f"{dep.name} ({code})",
                    "sublabel": "Département",
                }
            )
            if len([s for s in suggestions if s["kind"] == "departement"]) >= 5:
                break

    # 2. Régions (en mémoire)
    for code, reg in registry.regions.items():
        reg_norm = strip_accents_lower(reg.name)
        if code.lower() == norm or norm in reg_norm:
            suggestions.append(
                {
                    "kind": "region",
                    "code": code,
                    "label": f"{reg.name} ({code})",
                    "sublabel": "Région",
                }
            )
            if len([s for s in suggestions if s["kind"] == "region"]) >= 4:
                break

    # 3. Code postal explicite (si saisie de 4 ou 5 chiffres)
    if raw.isdigit() and 4 <= len(raw) <= 5:
        suggestions.append(
            {
                "kind": "postal_code",
                "code": raw,
                "label": f"Code postal {raw}" if len(raw) == 5 else f"Codes postaux {raw}*",
                "sublabel": "Code postal du terrain (ADR_CODPOST_TER)",
            }
        )

    # 4. Communes officielles via DiDo COG 2024 (tolérant une panne transitoire COG)
    try:
        communes = await client.search_cog_communes(raw, limit=10)
    except Exception:
        communes = []
    for com in communes:
        suggestions.append(
            {
                "kind": "commune",
                "code": com["code"],
                "label": f"{com['name']} ({com['code']})",
                "sublabel": f"Commune COG · Dép. {com['dep_code']}",
            }
        )

    return {"query": raw, "suggestions": suggestions[:18]}
