"""Routes API du suivi mensuel d'actualisation et archivage par millésime."""

import csv
import io
from typing import Any

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import StreamingResponse

from app.core.config import DATASET_ORDER
from app.core.exceptions import SDESValidationError

router = APIRouter(prefix="/updates", tags=["updates"])

_VALID_SORTS = frozenset(
    {
        "-auth_date",
        "auth_date",
        "-changed_count",
        "-surface",
        "surface",
        "-logements",
        "logements",
        "-terrain",
        "commune",
        "-commune",
        "permit_id",
        "-permit_id",
        "etat",
        "-etat",
    }
)


def _csv_tokens(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [tok.strip() for tok in raw.split(",") if tok.strip()]


def _int_tokens(raw: str | None) -> list[int]:
    out: list[int] = []
    for tok in _csv_tokens(raw):
        try:
            out.append(int(tok))
        except ValueError as exc:
            raise SDESValidationError(f"Valeur entière attendue, reçu '{tok}'.") from exc
    return out


def _parse_update_filter_kwargs(
    *,
    millesime: str | None,
    datasets: str | None,
    change_type: str | None,
    update_tags: str | None,
    q: str | None,
    q_mode: str,
    reg_codes: str | None,
    dep_codes: str | None,
    comm_codes: str | None,
    postal_code: str | None,
    etats: str | None,
    companies_only: bool,
    min_logements: int | None,
    max_logements: int | None,
    min_surface: float | None,
    max_surface: float | None,
    sort_by: str,
) -> dict[str, Any]:
    raw_ds = _csv_tokens(datasets)
    if not raw_ds or "all" in raw_ds:
        ds_list = list(DATASET_ORDER)
    else:
        ds_list = [d for d in raw_ds if d in DATASET_ORDER] or list(DATASET_ORDER)

    ct = change_type.strip().lower() if change_type else None
    if ct not in (None, "", "all", "new", "updated"):
        raise SDESValidationError(f"change_type invalide : '{change_type}'.")
    if ct in ("", "all"):
        ct = None

    if q_mode not in ("auto", "permit_id", "applicant", "address", "siren"):
        q_mode = "auto"

    clean_sort = sort_by if sort_by in _VALID_SORTS else "-auth_date"

    if min_logements is not None and max_logements is not None and min_logements > max_logements:
        raise SDESValidationError("min_logements ne peut pas dépasser max_logements.")
    if min_surface is not None and max_surface is not None and min_surface > max_surface:
        raise SDESValidationError("min_surface ne peut pas dépasser max_surface.")

    return {
        "millesime": millesime.strip() if millesime and millesime.strip() else None,
        "datasets": ds_list,
        "change_type": ct,
        "update_tags": _csv_tokens(update_tags),
        "q": q.strip() if q and q.strip() else None,
        "q_mode": q_mode,
        "reg_codes": _csv_tokens(reg_codes),
        "dep_codes": _csv_tokens(dep_codes),
        "comm_codes": _csv_tokens(comm_codes),
        "postal_code": postal_code.strip() if postal_code and postal_code.strip() else None,
        "etats": _int_tokens(etats),
        "companies_only": companies_only,
        "min_logements": min_logements,
        "max_logements": max_logements,
        "min_surface": min_surface,
        "max_surface": max_surface,
        "sort_by": clean_sort,
    }


@router.get("/status")
async def get_updates_status(
    request: Request,
    refresh: bool = Query(False),
) -> dict[str, Any]:
    """Retourne les millésimes archivés localement, l'état DiDo en ligne et la progression d'une synchro."""
    svc = request.app.state.updates_service
    return await svc.get_status(force_refresh=refresh)


@router.post("/sync")
async def start_updates_sync(
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
    millesime: str | None = Query(default=None),
    prev_millesime: str | None = Query(default=None),
) -> dict[str, Any]:
    """Lance en arrière-plan la capture et comparaison différentielle du dernier millésime DiDo."""
    body = payload or {}
    target_new = millesime or body.get("millesime")
    target_prev = prev_millesime or body.get("prev_millesime")
    svc = request.app.state.updates_service
    return await svc.start_sync(millesime=target_new, prev_millesime=target_prev)


@router.get("/summary")
async def get_updates_summary(
    request: Request,
    millesime: str | None = Query(default=None),
) -> dict[str, Any]:
    """Agrégats d'actualisation (nouveaux vs modifiés, tags, par fichier, top départements)."""
    svc = request.app.state.updates_service
    return await svc.get_summary(millesime=millesime)


@router.get("/projects")
async def search_updates_projects(
    request: Request,
    millesime: str | None = Query(default=None),
    datasets: str | None = Query(default="all"),
    change_type: str | None = Query(default=None),
    update_tags: str | None = Query(default=None),
    q: str | None = Query(default=None),
    q_mode: str = Query(default="auto"),
    reg_codes: str | None = Query(default=None),
    dep_codes: str | None = Query(default=None),
    comm_codes: str | None = Query(default=None),
    postal_code: str | None = Query(default=None),
    etats: str | None = Query(default=None),
    companies_only: bool = Query(default=False),
    min_logements: int | None = Query(default=None, ge=0),
    max_logements: int | None = Query(default=None, ge=0),
    min_surface: float | None = Query(default=None, ge=0),
    max_surface: float | None = Query(default=None, ge=0),
    sort_by: str = Query(default="-auth_date"),
    page: int = Query(default=1, ge=1, le=5000),
    page_size: int = Query(default=20),
) -> dict[str, Any]:
    """Recherche filtrée, triable et paginée sur les projets nouveaux et actualisés archivés."""
    if page_size not in (10, 20, 50, 100):
        raise SDESValidationError("page_size doit être parmi 10, 20, 50, 100.")
    kwargs = _parse_update_filter_kwargs(
        millesime=millesime,
        datasets=datasets,
        change_type=change_type,
        update_tags=update_tags,
        q=q,
        q_mode=q_mode,
        reg_codes=reg_codes,
        dep_codes=dep_codes,
        comm_codes=comm_codes,
        postal_code=postal_code,
        etats=etats,
        companies_only=companies_only,
        min_logements=min_logements,
        max_logements=max_logements,
        min_surface=min_surface,
        max_surface=max_surface,
        sort_by=sort_by,
    )
    svc = request.app.state.updates_service
    return await svc.query_updates(**kwargs, page=page, page_size=page_size)


@router.get("/export.csv")
async def export_updates_csv(
    request: Request,
    millesime: str | None = Query(default=None),
    datasets: str | None = Query(default="all"),
    change_type: str | None = Query(default=None),
    update_tags: str | None = Query(default=None),
    q: str | None = Query(default=None),
    q_mode: str = Query(default="auto"),
    reg_codes: str | None = Query(default=None),
    dep_codes: str | None = Query(default=None),
    comm_codes: str | None = Query(default=None),
    postal_code: str | None = Query(default=None),
    etats: str | None = Query(default=None),
    companies_only: bool = Query(default=False),
    min_logements: int | None = Query(default=None, ge=0),
    max_logements: int | None = Query(default=None, ge=0),
    min_surface: float | None = Query(default=None, ge=0),
    max_surface: float | None = Query(default=None, ge=0),
    sort_by: str = Query(default="-auth_date"),
) -> StreamingResponse:
    """Exporte la sélection filtrée d'actualisations au format CSV UTF-8 (BOM + `;`)."""
    kwargs = _parse_update_filter_kwargs(
        millesime=millesime,
        datasets=datasets,
        change_type=change_type,
        update_tags=update_tags,
        q=q,
        q_mode=q_mode,
        reg_codes=reg_codes,
        dep_codes=dep_codes,
        comm_codes=comm_codes,
        postal_code=postal_code,
        etats=etats,
        companies_only=companies_only,
        min_logements=min_logements,
        max_logements=max_logements,
        min_surface=min_surface,
        max_surface=max_surface,
        sort_by=sort_by,
    )
    svc = request.app.state.updates_service
    resolved_mil, rows = await svc.export_updates(**kwargs)

    buf = io.StringIO()
    buf.write("\ufeff")
    headers = [
        "millesime",
        "prev_millesime",
        "dataset",
        "permit_id",
        "change_type",
        "update_tags",
        "change_summary",
        "changed_count",
        "etat_label",
        "auth_date",
        "doc_date",
        "daact_date",
        "dep_code",
        "comm_code",
        "postal_code",
        "localite",
        "applicant_name",
        "applicant_siren",
        "nb_logements",
        "surface_principale",
        "superficie_terrain",
    ]
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([row.get(h, "") for h in headers])

    content = buf.getvalue()
    filename = f"sitadel_actualisations_{resolved_mil}.csv"
    return StreamingResponse(
        iter([content]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/projects/{millesime}/{dataset}/{permit_id}")
async def get_update_project_detail(
    request: Request,
    millesime: str,
    dataset: str,
    permit_id: str,
) -> dict[str, Any]:
    """Retourne la fiche complète archivée + RNE/INPI + Maps + diff Avant/Après."""
    svc = request.app.state.updates_service
    return await svc.get_project_update_detail(millesime, dataset, permit_id)
