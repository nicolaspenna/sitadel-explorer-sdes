"""Route API de vérification des propriétaires personnes morales d'une ou plusieurs parcelles cadastrales."""

from typing import Any

from fastapi import APIRouter, Query, Request

from app.clients.parcel_owners_client import parse_parcel_ref
from app.core.exceptions import SDESValidationError

router = APIRouter(prefix="/parcels", tags=["parcels"])


@router.get("/owners")
async def get_parcel_owners(
    request: Request,
    parcel_id: str | None = Query(default=None),
    comm_code: str | None = Query(default=None),
    section: str | None = Query(default=None),
    numero: str | None = Query(default=None),
    parcels: str | None = Query(default=None),
    applicant_siren: str | None = Query(default=None),
) -> dict[str, Any]:
    """Interroge les fichiers unifiés Majic personnes morales (parcelles + locaux) sur data.gouv.fr."""
    refs: list[dict[str, Any]] = []

    if parcels:
        for raw_item in parcels.split(","):
            token = raw_item.strip()
            if not token:
                continue
            if ":" in token:
                parts = [p.strip() for p in token.split(":")]
                if len(parts) == 3:
                    ref = parse_parcel_ref(
                        comm_code=parts[0],
                        section=parts[1],
                        numero=parts[2],
                    )
                    if ref:
                        refs.append(ref)
            else:
                ref = parse_parcel_ref(parcel_id=token)
                if ref:
                    refs.append(ref)

    if not refs and (parcel_id or (comm_code and section and numero)):
        ref = parse_parcel_ref(
            parcel_id=parcel_id,
            comm_code=comm_code,
            section=section,
            numero=numero,
        )
        if ref:
            refs.append(ref)

    if not refs:
        raise SDESValidationError(
            "Aucune référence cadastrale valide fournie (parcel_id 14 car. ou triplet commune/section/numéro)."
        )

    client = request.app.state.parcel_owners_client
    return await client.lookup_many(refs, applicant_siren=applicant_siren)
