"""Orchestrateur du suivi mensuel d'actualisation : synchronisation DiDo, requêtes locales et fiches archivées."""

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

from app.clients.inpi_client import INPICompanyClient
from app.clients.sdes_client import SDESClient
from app.core.config import DATASETS, UPDATES_PREV_LOOKUP_BATCH_SIZE
from app.core.exceptions import ProjectNotFoundError, SDESValidationError, SitadelAppError
from app.core.gcs_sync import backup_sqlite_to_gcs
from app.core.utils import clean_siren
from app.dictionaries.category_map import CATEGORIES
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.project import DetailCategoryBlock, DetailField, ProjectSummary
from app.services.detail_builders import (
    build_applicant_card,
    build_cadastral_parcels,
    build_kpis,
    build_location_map,
    build_synthesis,
    build_timeline,
)
from app.services.markdown_exporter import build_agent_markdown
from app.services.updates_diff import (
    TAG_LABELS,
    build_update_record,
    coerce_csv_row,
    enumerate_dpc_months,
)
from app.services.updates_store import UpdatesStore

logger = logging.getLogger(__name__)

_SYNC_DATASET_ORDER: tuple[str, ...] = ("amenager", "demolir", "locaux", "logements")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UpdatesService:
    """Pilote la détection des nouveaux millésimes DiDo, l'archivage différentiel SQLite et la consultation."""

    def __init__(
        self,
        *,
        client: SDESClient,
        registry: DictionaryRegistry,
        store: UpdatesStore,
        inpi_client: INPICompanyClient | None = None,
    ) -> None:
        self.client = client
        self.registry = registry
        self.store = store
        self.inpi_client = inpi_client
        self._sync_lock = asyncio.Lock()
        self._sync_task: asyncio.Task[None] | None = None
        self._sync_state: dict[str, Any] = {
            "status": "idle",
            "millesime": None,
            "prev_millesime": None,
            "current_dataset": None,
            "step_label": "",
            "datasets_done": [],
            "batches_done": 0,
            "batches_total": 0,
            "percent": 0,
            "error": None,
        }

    async def shutdown(self) -> None:
        """Annule proprement une synchronisation en arrière-plan lors de l'arrêt du serveur."""
        if self._sync_task and not self._sync_task.done():
            self._sync_task.cancel()
            try:
                await self._sync_task
            except BaseException:
                pass

    async def get_status(self, force_refresh: bool = False) -> dict[str, Any]:
        """Retourne l'état du stockage local + la détection temps réel des millésimes DiDo."""
        live_info: dict[str, Any] | None = None
        live_error: str | None = None
        try:
            live_info = await self.client.fetch_dataset_millesimes(force_refresh=force_refresh)
        except Exception as exc:
            live_error = str(exc)

        runs = await self.store.list_runs()
        completed_mills = {r["millesime"] for r in runs if r["status"] == "completed"}

        pending_transition: dict[str, Any] | None = None
        if live_info and len(live_info.get("millesimes") or []) >= 2:
            latest = live_info["millesimes"][0]
            prev = live_info["millesimes"][1]
            if latest not in completed_mills:
                sample_ds = (live_info.get("by_dataset") or {}).get("logements") or []
                diff_map = {m["millesime"]: m.get("date_diffusion") for m in sample_ds}
                pending_transition = {
                    "millesime": latest,
                    "prev_millesime": prev,
                    "date_diffusion": diff_map.get(latest),
                    "prev_date_diffusion": diff_map.get(prev),
                }

        return {
            "live_millesimes": live_info,
            "live_error": live_error,
            "runs": runs,
            "pending_transition": pending_transition,
            "sync_job": dict(self._sync_state),
            "tag_labels": TAG_LABELS,
        }

    async def _resolve_sync_pair(
        self, millesime: str | None = None, prev_millesime: str | None = None
    ) -> tuple[str, str, str | None, str | None]:
        live_info = await self.client.fetch_dataset_millesimes(force_refresh=True)
        available: list[str] = live_info.get("millesimes") or []
        if len(available) < 2:
            raise SDESValidationError(
                "Moins de 2 millésimes sont actuellement disponibles sur l'API DiDo pour calculer un différentiel."
            )

        target_new = millesime or available[0]
        if target_new not in available:
            raise SDESValidationError(
                f"Le millésime '{target_new}' n'est pas disponible en ligne sur DiDo ({', '.join(available)})."
            )

        if prev_millesime:
            target_prev = prev_millesime
        else:
            idx = available.index(target_new)
            if idx + 1 >= len(available):
                raise SDESValidationError(
                    f"Aucun millésime précédent disponible en ligne sur DiDo avant '{target_new}'."
                )
            target_prev = available[idx + 1]

        if target_prev not in available or target_prev == target_new:
            raise SDESValidationError(
                f"Paire de millésimes invalide pour comparaison : {target_new} vs {target_prev}."
            )

        sample_ds = (live_info.get("by_dataset") or {}).get("logements") or []
        diff_dates = {m["millesime"]: m.get("date_diffusion") for m in sample_ds}
        return target_new, target_prev, diff_dates.get(target_new), diff_dates.get(target_prev)

    async def start_sync(
        self, millesime: str | None = None, prev_millesime: str | None = None
    ) -> dict[str, Any]:
        """Démarre une synchronisation différentielle en arrière-plan (non bloquant pour FastAPI)."""
        if self._sync_lock.locked() or (self._sync_task and not self._sync_task.done()):
            return {"started": False, "already_running": True, "sync_job": dict(self._sync_state)}

        target_new, target_prev, d_new, d_prev = await self._resolve_sync_pair(
            millesime, prev_millesime
        )
        self._sync_state = {
            "status": "running",
            "millesime": target_new,
            "prev_millesime": target_prev,
            "current_dataset": _SYNC_DATASET_ORDER[0],
            "step_label": f"Initialisation {target_new} vs {target_prev}...",
            "datasets_done": [],
            "batches_done": 0,
            "batches_total": 0,
            "percent": 1,
            "error": None,
        }
        self._sync_task = asyncio.create_task(
            self._run_sync_job(target_new, target_prev, d_new, d_prev)
        )
        return {"started": True, "already_running": False, "sync_job": dict(self._sync_state)}

    async def _run_sync_job(
        self,
        millesime: str,
        prev_millesime: str,
        date_diffusion: str | None,
        prev_date_diffusion: str | None,
    ) -> None:
        async with self._sync_lock:
            try:
                await self._execute_sync(millesime, prev_millesime, date_diffusion, prev_date_diffusion)
            except asyncio.CancelledError:
                self._sync_state["status"] = "cancelled"
                raise
            except Exception as exc:
                logger.exception("Erreur synchronisation millésime %s", millesime)
                self._sync_state["status"] = "failed"
                self._sync_state["error"] = str(exc)

    async def sync_millesime_blocking(
        self, millesime: str | None = None, prev_millesime: str | None = None
    ) -> dict[str, Any]:
        """Exécute la synchronisation complète jusqu'à complétion (CLI & tests)."""
        async with self._sync_lock:
            target_new, target_prev, d_new, d_prev = await self._resolve_sync_pair(
                millesime, prev_millesime
            )
            return await self._execute_sync(target_new, target_prev, d_new, d_prev)

    async def _detect_max_dpc(self, dataset: str, millesime: str) -> Any:
        rows = await self.client.fetch_page(
            dataset,
            {},
            page=1,
            page_size=10,
            order_by="-DPC_DERN",
            columns=["DPC_DERN"],
            millesime=millesime,
        )
        return rows[0].get("DPC_DERN") if rows else None

    async def _fetch_prev_rows_by_ids(
        self,
        dataset: str,
        id_col: str,
        permit_ids: list[str],
        prev_millesime: str,
        *,
        on_batch_done: Any = None,
    ) -> dict[str, dict[str, Any]]:
        chunks = [
            permit_ids[i : i + UPDATES_PREV_LOOKUP_BATCH_SIZE]
            for i in range(0, len(permit_ids), UPDATES_PREV_LOOKUP_BATCH_SIZE)
        ]
        if not chunks:
            return {}

        sem = asyncio.Semaphore(3)
        prev_map: dict[str, dict[str, Any]] = {}

        async def _fetch_chunk(chunk_ids: list[str]) -> list[dict[str, str]]:
            async with sem:
                raw_rows = await self.client.fetch_csv_rows(
                    dataset,
                    {id_col: "in:" + ",".join(chunk_ids)},
                    millesime=prev_millesime,
                )
                if on_batch_done:
                    on_batch_done()
                return raw_rows

        chunk_results = await asyncio.gather(*(_fetch_chunk(c) for c in chunks))
        for raw_list in chunk_results:
            for raw_csv in raw_list:
                coerced = coerce_csv_row(self.registry, dataset, raw_csv)
                pid = str(coerced.get(id_col) or "").strip()
                if pid and pid not in prev_map:
                    prev_map[pid] = coerced
        return prev_map

    async def _execute_sync(
        self,
        millesime: str,
        prev_millesime: str,
        date_diffusion: str | None,
        prev_date_diffusion: str | None,
    ) -> dict[str, Any]:
        started_at = _utc_now_iso()
        await self.store.upsert_run(
            {
                "millesime": millesime,
                "prev_millesime": prev_millesime,
                "date_diffusion": date_diffusion,
                "prev_date_diffusion": prev_date_diffusion,
                "status": "running",
                "started_at": started_at,
                "target_dpc": {},
                "dataset_stats": {},
            }
        )

        target_dpc_map: dict[str, list[str]] = {}
        dataset_stats: dict[str, dict[str, int]] = {}
        total_new = 0
        total_upd = 0
        completed_datasets: list[str] = []

        try:
            for ds_idx, dataset in enumerate(_SYNC_DATASET_ORDER):
                cfg = DATASETS[dataset]
                col_dpc = self.registry.get_column(dataset, "DPC_DERN")
                is_int_dpc = bool(col_dpc and col_dpc.api_type == "integer")

                self._sync_state.update(
                    {
                        "current_dataset": dataset,
                        "step_label": f"{cfg.short_label} : détection du mois d'actualisation...",
                    }
                )
                max_new, max_prev = await asyncio.gather(
                    self._detect_max_dpc(dataset, millesime),
                    self._detect_max_dpc(dataset, prev_millesime),
                )
                target_dpcs = enumerate_dpc_months(max_prev, max_new, is_int_dpc)
                target_dpc_map[dataset] = target_dpcs

                if not target_dpcs:
                    await self.store.replace_dataset_updates(millesime, dataset, [])
                    dataset_stats[dataset] = {"total": 0, "new": 0, "updated": 0}
                    completed_datasets.append(dataset)
                    continue

                dpc_filter = (
                    f"eq:{target_dpcs[0]}"
                    if len(target_dpcs) == 1
                    else "in:" + ",".join(target_dpcs)
                )
                self._sync_state["step_label"] = (
                    f"{cfg.short_label} : téléchargement CSV ({', '.join(target_dpcs)})..."
                )
                raw_new_rows = await self.client.fetch_csv_rows(
                    dataset, {"DPC_DERN": dpc_filter}, millesime=millesime
                )

                new_map: dict[str, dict[str, Any]] = {}
                for raw_csv in raw_new_rows:
                    coerced = coerce_csv_row(self.registry, dataset, raw_csv)
                    pid = str(coerced.get(cfg.id_col) or "").strip()
                    if pid and pid not in new_map:
                        new_map[pid] = coerced

                permit_ids = list(new_map.keys())
                total_batches = max(
                    1,
                    (len(permit_ids) + UPDATES_PREV_LOOKUP_BATCH_SIZE - 1)
                    // UPDATES_PREV_LOOKUP_BATCH_SIZE,
                )
                batches_done = 0
                base_pct = int((ds_idx / len(_SYNC_DATASET_ORDER)) * 100)
                span_pct = max(5, int(100 / len(_SYNC_DATASET_ORDER)))

                self._sync_state.update(
                    {
                        "batches_done": 0,
                        "batches_total": total_batches,
                        "step_label": f"{cfg.short_label} : comparaison avec {prev_millesime} ({len(permit_ids)} dossiers)...",
                    }
                )

                def _tick() -> None:
                    nonlocal batches_done
                    batches_done += 1
                    sub_pct = int((batches_done / total_batches) * span_pct)
                    self._sync_state["batches_done"] = batches_done
                    self._sync_state["percent"] = min(99, base_pct + sub_pct)

                prev_map = await self._fetch_prev_rows_by_ids(
                    dataset,
                    cfg.id_col,
                    permit_ids,
                    prev_millesime,
                    on_batch_done=_tick,
                )

                self._sync_state["step_label"] = (
                    f"{cfg.short_label} : calcul des évolutions & écriture SQLite..."
                )

                def _build_records_sync() -> tuple[list[dict[str, Any]], int, int]:
                    recs: list[dict[str, Any]] = []
                    ds_new = 0
                    ds_upd = 0
                    for pid, new_row in new_map.items():
                        rec = build_update_record(
                            self.registry,
                            millesime=millesime,
                            prev_millesime=prev_millesime,
                            dataset=dataset,
                            old_row=prev_map.get(pid),
                            new_row=new_row,
                        )
                        recs.append(rec)
                        if rec["change_type"] == "new":
                            ds_new += 1
                        else:
                            ds_upd += 1
                    return recs, ds_new, ds_upd

                records, ds_new, ds_upd = await asyncio.to_thread(_build_records_sync)
                await self.store.replace_dataset_updates(millesime, dataset, records)

                dataset_stats[dataset] = {
                    "total": len(records),
                    "new": ds_new,
                    "updated": ds_upd,
                }
                total_new += ds_new
                total_upd += ds_upd
                completed_datasets.append(dataset)
                self._sync_state["datasets_done"] = list(completed_datasets)
                self._sync_state["percent"] = min(
                    99, int(((ds_idx + 1) / len(_SYNC_DATASET_ORDER)) * 100)
                )

            completed_at = _utc_now_iso()
            final_run = {
                "millesime": millesime,
                "prev_millesime": prev_millesime,
                "date_diffusion": date_diffusion,
                "prev_date_diffusion": prev_date_diffusion,
                "target_dpc": target_dpc_map,
                "status": "completed",
                "started_at": started_at,
                "completed_at": completed_at,
                "total_count": total_new + total_upd,
                "new_count": total_new,
                "updated_count": total_upd,
                "dataset_stats": dataset_stats,
                "error_message": None,
            }
            await self.store.upsert_run(final_run)
            await backup_sqlite_to_gcs(self.store.db_path, "sitadel_updates.db.gz")
            self._sync_state.update(
                {
                    "status": "completed",
                    "current_dataset": None,
                    "step_label": f"Synchronisation terminée ({total_new + total_upd} dossiers)",
                    "percent": 100,
                    "error": None,
                }
            )
            return final_run
        except Exception as exc:
            await self.store.upsert_run(
                {
                    "millesime": millesime,
                    "prev_millesime": prev_millesime,
                    "date_diffusion": date_diffusion,
                    "prev_date_diffusion": prev_date_diffusion,
                    "target_dpc": target_dpc_map,
                    "status": "failed",
                    "started_at": started_at,
                    "completed_at": _utc_now_iso(),
                    "total_count": total_new + total_upd,
                    "new_count": total_new,
                    "updated_count": total_upd,
                    "dataset_stats": dataset_stats,
                    "error_message": str(exc),
                }
            )
            raise

    async def get_summary(self, millesime: str | None = None) -> dict[str, Any]:
        target = millesime
        if not target:
            runs = await self.store.list_runs()
            completed = [r for r in runs if r["status"] == "completed"]
            if completed:
                target = completed[0]["millesime"]
            elif runs:
                target = runs[0]["millesime"]
        if not target:
            return {
                "millesime": None,
                "run": None,
                "total": 0,
                "new_count": 0,
                "updated_count": 0,
                "companies_count": 0,
                "sum_logements": 0,
                "sum_surface_m2": 0.0,
                "by_dataset": {},
                "by_tag": {},
                "top_departements": [],
            }
        return await self.store.get_summary(target)

    async def query_updates(self, **kwargs: Any) -> dict[str, Any]:
        millesime = kwargs.get("millesime")
        if not millesime:
            runs = await self.store.list_runs()
            completed = [r for r in runs if r["status"] == "completed"]
            if not completed:
                return {
                    "millesime": None,
                    "total": 0,
                    "new_count": 0,
                    "updated_count": 0,
                    "page": 1,
                    "page_size": kwargs.get("page_size", 20),
                    "total_pages": 1,
                    "datasets": kwargs.get("datasets") or list(DATASETS.keys()),
                    "dataset_counts": {k: 0 for k in DATASETS},
                    "change_type_counts": {"new": 0, "updated": 0},
                    "tag_counts": {},
                    "items": [],
                }
            kwargs["millesime"] = completed[0]["millesime"]
        return await self.store.query_updates(**kwargs)

    async def export_updates(self, **kwargs: Any) -> tuple[str, list[dict[str, Any]]]:
        millesime = kwargs.get("millesime")
        if not millesime:
            runs = await self.store.list_runs()
            completed = [r for r in runs if r["status"] == "completed"]
            if not completed:
                return "none", []
            millesime = completed[0]["millesime"]
            kwargs["millesime"] = millesime
        rows = await self.store.export_updates(**kwargs)
        return millesime, rows

    async def _safe_resolve_commune(self, comm_code: str) -> dict[str, Any] | None:
        if not comm_code:
            return None
        try:
            return await self.client.resolve_commune(comm_code)
        except Exception:
            return None

    async def _safe_governance(self, siren_target: str | None) -> dict[str, Any] | None:
        if not (siren_target and self.inpi_client):
            return None
        try:
            return await self.inpi_client.fetch_company_governance(
                siren_target, resolve_parents=True
            )
        except Exception:
            return None

    async def _safe_sibling_count(
        self, sibling_dataset: str | None, permit_id: str, millesime: str
    ) -> int:
        if not sibling_dataset:
            return 0
        try:
            return await self.client.fetch_count(
                sibling_dataset, {"NUM_DAU": f"eq:{permit_id}"}, millesime=millesime
            )
        except Exception:
            return 0

    async def get_project_update_detail(
        self, millesime: str, dataset: str, permit_id: str
    ) -> dict[str, Any]:
        """Reconstruit la fiche exhaustive archivée + enrichissement COG/RNE/Maps + diff Avant/Après."""
        if dataset not in DATASETS:
            raise SDESValidationError(f"Jeu de données inconnu : '{dataset}'.")
        rec = await self.store.get_project_update(millesime, dataset, permit_id.strip())
        if not rec:
            raise ProjectNotFoundError(dataset, permit_id)

        cfg = DATASETS[dataset]
        raw_row = rec["new_row"]
        summary = ProjectSummary.model_validate(rec["summary"])

        comm_code = str(raw_row.get("COMM") or "")
        siren_target = clean_siren(raw_row.get("SIREN_DEM")) or clean_siren(
            str(raw_row.get("SIRET_DEM") or "").strip()[:9]
        )
        sibling_dataset = (
            "locaux"
            if dataset == "logements"
            else ("logements" if dataset == "locaux" else None)
        )

        sibling_count, comm_info, company_governance = await asyncio.gather(
            self._safe_sibling_count(sibling_dataset, rec["permit_id"], millesime),
            self._safe_resolve_commune(comm_code),
            self._safe_governance(siren_target),
        )

        if comm_info and comm_info.get("name"):
            summary.commune_name = comm_info["name"]
        elif summary.localite:
            summary.commune_name = summary.localite

        ds_cols = self.registry.columns_by_dataset[dataset]
        ds_order = self.registry.column_order_by_dataset[dataset]
        cols_by_cat: dict[str, list[DetailField]] = {cat.id: [] for cat in CATEGORIES}

        filled_columns = 0
        for col_name in ds_order:
            col_meta = ds_cols[col_name]
            raw_val = raw_row.get(col_name)
            trans = self.registry.translate_value(dataset, col_name, raw_val)
            if not trans["is_empty"]:
                filled_columns += 1
            cols_by_cat[col_meta.category_id].append(
                DetailField(
                    name=col_meta.name,
                    label=col_meta.label,
                    raw_value=raw_val,
                    display_value=trans["display"],
                    code_label=trans["code_label"],
                    unit=trans["unit"],
                    is_empty=trans["is_empty"],
                    api_type=col_meta.api_type,
                    observations=col_meta.observations,
                    origine=col_meta.origine,
                    note=trans["note"],
                )
            )

        category_blocks = [
            DetailCategoryBlock(
                id=cat.id,
                label=cat.label,
                description=cat.description,
                filled_count=sum(1 for f in cols_by_cat[cat.id] if not f.is_empty),
                total_count=len(cols_by_cat[cat.id]),
                fields=cols_by_cat[cat.id],
            )
            for cat in CATEGORIES
            if cols_by_cat[cat.id]
        ]

        parcels = build_cadastral_parcels(raw_row)
        kpis = build_kpis(dataset, raw_row, summary)
        synthesis_title, synthesis_paragraphs = build_synthesis(
            dataset,
            raw_row,
            summary,
            parcels,
            sibling_dataset if sibling_count > 0 else None,
        )
        timeline = build_timeline(dataset, raw_row, summary)
        applicant = build_applicant_card(self.registry, dataset, raw_row, summary)
        location_map = build_location_map(summary, parcels)

        mixed_sibling = (
            {
                "dataset": sibling_dataset,
                "dataset_label": DATASETS[sibling_dataset].short_label,
                "permit_id": rec["permit_id"],
                "exists": True,
            }
            if sibling_dataset and sibling_count > 0
            else None
        )

        traceability = {
            "dataset": dataset,
            "dataset_title": cfg.title,
            "rid": cfg.rid,
            "millesime": millesime,
            "catalogue_url": cfg.catalogue_url,
            "api_query_url": self.client.build_public_api_url(
                dataset,
                {cfg.id_col: f"eq:{rec['permit_id']}"},
                page=1,
                page_size=10,
                millesime=millesime,
            ),
            "comm_cog": comm_info,
        }

        agent_markdown = build_agent_markdown(
            dataset=dataset,
            summary=summary,
            kpis=kpis,
            synthesis_paragraphs=synthesis_paragraphs,
            timeline=timeline,
            applicant=applicant,
            parcels=parcels,
            categories=category_blocks,
            traceability=traceability,
            mixed_sibling=mixed_sibling,
            location_map=location_map,
            company_governance=company_governance,
        )

        etat_prev_label = (
            self.registry.translate_value(dataset, cfg.etat_col, rec["etat_prev_code"])["display"]
            if rec["etat_prev_code"] is not None
            else None
        )

        return {
            "summary": summary.model_dump(),
            "total_columns": len(ds_order),
            "filled_columns": filled_columns,
            "kpis": kpis,
            "synthesis_title": synthesis_title,
            "synthesis_paragraphs": synthesis_paragraphs,
            "timeline": timeline,
            "applicant": applicant,
            "cadastral_parcels": parcels,
            "categories": [c.model_dump() for c in category_blocks],
            "mixed_permit_sibling": mixed_sibling,
            "company_governance": company_governance,
            "location_map": location_map,
            "traceability": traceability,
            "agent_markdown": agent_markdown,
            "raw_api_row": raw_row,
            "update_diff": {
                "millesime": millesime,
                "prev_millesime": rec["prev_millesime"],
                "change_type": rec["change_type"],
                "update_tags": rec["update_tags"],
                "change_summary": rec["change_summary"],
                "changed_count": rec["changed_count"],
                "etat_prev_code": rec["etat_prev_code"],
                "etat_prev_label": etat_prev_label,
                "changed_fields": rec["changed_fields"],
            },
        }
