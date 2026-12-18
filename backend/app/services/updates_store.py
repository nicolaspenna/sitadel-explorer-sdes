"""Persistance SQLite locale des millésimes et des projets nouveaux / actualisés Sitadel."""

import asyncio
from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator

from app.core.config import DATASET_ORDER, UPDATES_DB_PATH

_PERMIT_ID_RE = re.compile(r"^\d{5,6}[A-Za-z0-9]{2,8}$")

_SORT_SQL_MAP: dict[str, str] = {
    "-auth_date": "(auth_date IS NULL) ASC, auth_date DESC, changed_count DESC, permit_id ASC",
    "auth_date": "(auth_date IS NULL) ASC, auth_date ASC, permit_id ASC",
    "-changed_count": "changed_count DESC, (auth_date IS NULL) ASC, auth_date DESC, permit_id ASC",
    "-surface": "(surface_principale IS NULL) ASC, surface_principale DESC, (auth_date IS NULL) ASC, auth_date DESC",
    "surface": "(surface_principale IS NULL) ASC, surface_principale ASC, permit_id ASC",
    "-logements": "(nb_logements IS NULL) ASC, nb_logements DESC, (auth_date IS NULL) ASC, auth_date DESC",
    "logements": "(nb_logements IS NULL) ASC, nb_logements ASC, permit_id ASC",
    "-terrain": "(superficie_terrain IS NULL) ASC, superficie_terrain DESC, permit_id ASC",
    "commune": "(localite IS NULL) ASC, LOWER(localite) ASC, permit_id ASC",
    "-commune": "(localite IS NULL) ASC, LOWER(localite) DESC, permit_id DESC",
    "permit_id": "permit_id ASC",
    "-permit_id": "permit_id DESC",
    "etat": "(etat_code IS NULL) ASC, etat_code ASC, permit_id ASC",
    "-etat": "(etat_code IS NULL) ASC, etat_code DESC, permit_id DESC",
}


class UpdatesStore:
    """Stockage SQLite persistant pour le suivi mensuel d'actualisation Sitadel."""

    def __init__(self, db_path: Path = UPDATES_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema_sync()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            yield conn
        finally:
            conn.close()

    def _init_schema_sync(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS millesime_runs (
                    millesime TEXT PRIMARY KEY,
                    prev_millesime TEXT NOT NULL,
                    date_diffusion TEXT,
                    prev_date_diffusion TEXT,
                    target_dpc_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT,
                    total_count INTEGER NOT NULL DEFAULT 0,
                    new_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    dataset_stats_json TEXT NOT NULL DEFAULT '{}',
                    error_message TEXT
                );

                CREATE TABLE IF NOT EXISTS project_updates (
                    millesime TEXT NOT NULL,
                    prev_millesime TEXT NOT NULL,
                    dataset TEXT NOT NULL,
                    permit_id TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    update_tags TEXT NOT NULL,
                    change_summary TEXT NOT NULL,
                    changed_count INTEGER NOT NULL DEFAULT 0,
                    dpc_dern TEXT,
                    dpc_aut TEXT,
                    etat_code INTEGER,
                    etat_prev_code INTEGER,
                    etat_label TEXT NOT NULL,
                    auth_date TEXT,
                    doc_date TEXT,
                    daact_date TEXT,
                    reg_code TEXT,
                    dep_code TEXT,
                    comm_code TEXT,
                    postal_code TEXT,
                    localite TEXT,
                    applicant_name TEXT,
                    applicant_siren TEXT,
                    is_company INTEGER NOT NULL DEFAULT 0,
                    nb_logements INTEGER,
                    surface_principale REAL,
                    superficie_terrain REAL,
                    changed_fields_json TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    new_row_json TEXT NOT NULL,
                    prev_row_json TEXT,
                    PRIMARY KEY (millesime, dataset, permit_id)
                );

                CREATE INDEX IF NOT EXISTS idx_upd_main
                    ON project_updates(millesime, change_type, dataset);
                CREATE INDEX IF NOT EXISTS idx_upd_dep
                    ON project_updates(millesime, dep_code);
                CREATE INDEX IF NOT EXISTS idx_upd_reg
                    ON project_updates(millesime, reg_code);
                CREATE INDEX IF NOT EXISTS idx_upd_comm
                    ON project_updates(millesime, comm_code);
                CREATE INDEX IF NOT EXISTS idx_upd_siren
                    ON project_updates(millesime, applicant_siren);
                CREATE INDEX IF NOT EXISTS idx_upd_company
                    ON project_updates(millesime, is_company);
                CREATE INDEX IF NOT EXISTS idx_upd_auth
                    ON project_updates(millesime, auth_date DESC);
                CREATE INDEX IF NOT EXISTS idx_upd_surf
                    ON project_updates(millesime, surface_principale DESC);
                CREATE INDEX IF NOT EXISTS idx_upd_lgts
                    ON project_updates(millesime, nb_logements DESC);
                """
            )
            conn.commit()

    def _row_to_run(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "millesime": row["millesime"],
            "prev_millesime": row["prev_millesime"],
            "date_diffusion": row["date_diffusion"],
            "prev_date_diffusion": row["prev_date_diffusion"],
            "target_dpc": json.loads(row["target_dpc_json"] or "{}"),
            "status": row["status"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "total_count": row["total_count"],
            "new_count": row["new_count"],
            "updated_count": row["updated_count"],
            "dataset_stats": json.loads(row["dataset_stats_json"] or "{}"),
            "error_message": row["error_message"],
        }

    def _list_runs_sync(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM millesime_runs ORDER BY millesime DESC"
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    async def list_runs(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_runs_sync)

    def _get_run_sync(self, millesime: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM millesime_runs WHERE millesime = ?", (millesime,)
            ).fetchone()
        return self._row_to_run(row) if row else None

    async def get_run(self, millesime: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get_run_sync, millesime)

    def _upsert_run_sync(self, run: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO millesime_runs (
                    millesime, prev_millesime, date_diffusion, prev_date_diffusion,
                    target_dpc_json, status, started_at, completed_at,
                    total_count, new_count, updated_count, dataset_stats_json, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(millesime) DO UPDATE SET
                    prev_millesime = excluded.prev_millesime,
                    date_diffusion = excluded.date_diffusion,
                    prev_date_diffusion = excluded.prev_date_diffusion,
                    target_dpc_json = excluded.target_dpc_json,
                    status = excluded.status,
                    started_at = excluded.started_at,
                    completed_at = excluded.completed_at,
                    total_count = excluded.total_count,
                    new_count = excluded.new_count,
                    updated_count = excluded.updated_count,
                    dataset_stats_json = excluded.dataset_stats_json,
                    error_message = excluded.error_message
                """,
                (
                    run["millesime"],
                    run["prev_millesime"],
                    run.get("date_diffusion"),
                    run.get("prev_date_diffusion"),
                    json.dumps(run.get("target_dpc") or {}, ensure_ascii=False),
                    run["status"],
                    run["started_at"],
                    run.get("completed_at"),
                    int(run.get("total_count") or 0),
                    int(run.get("new_count") or 0),
                    int(run.get("updated_count") or 0),
                    json.dumps(run.get("dataset_stats") or {}, ensure_ascii=False),
                    run.get("error_message"),
                ),
            )
            conn.commit()

    async def upsert_run(self, run: dict[str, Any]) -> None:
        await asyncio.to_thread(self._upsert_run_sync, run)

    def _replace_dataset_updates_sync(
        self, millesime: str, dataset: str, records: list[dict[str, Any]]
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM project_updates WHERE millesime = ? AND dataset = ?",
                (millesime, dataset),
            )
            if records:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO project_updates (
                        millesime, prev_millesime, dataset, permit_id,
                        change_type, update_tags, change_summary, changed_count,
                        dpc_dern, dpc_aut, etat_code, etat_prev_code, etat_label,
                        auth_date, doc_date, daact_date,
                        reg_code, dep_code, comm_code, postal_code, localite,
                        applicant_name, applicant_siren, is_company,
                        nb_logements, surface_principale, superficie_terrain,
                        changed_fields_json, summary_json, new_row_json, prev_row_json
                    ) VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?, ?
                    )
                    """,
                    [
                        (
                            r["millesime"],
                            r["prev_millesime"],
                            r["dataset"],
                            r["permit_id"],
                            r["change_type"],
                            r["update_tags"],
                            r["change_summary"],
                            r["changed_count"],
                            r.get("dpc_dern"),
                            r.get("dpc_aut"),
                            r.get("etat_code"),
                            r.get("etat_prev_code"),
                            r["etat_label"],
                            r.get("auth_date"),
                            r.get("doc_date"),
                            r.get("daact_date"),
                            r.get("reg_code"),
                            r.get("dep_code"),
                            r.get("comm_code"),
                            r.get("postal_code"),
                            r.get("localite"),
                            r.get("applicant_name"),
                            r.get("applicant_siren"),
                            r.get("is_company", 0),
                            r.get("nb_logements"),
                            r.get("surface_principale"),
                            r.get("superficie_terrain"),
                            r["changed_fields_json"],
                            r["summary_json"],
                            r["new_row_json"],
                            r.get("prev_row_json"),
                        )
                        for r in records
                    ],
                )
            conn.commit()

    async def replace_dataset_updates(
        self, millesime: str, dataset: str, records: list[dict[str, Any]]
    ) -> None:
        await asyncio.to_thread(
            self._replace_dataset_updates_sync, millesime, dataset, records
        )

    def _build_where(
        self,
        *,
        millesime: str,
        datasets: list[str] | None = None,
        change_type: str | None = None,
        update_tags: list[str] | None = None,
        q: str | None = None,
        q_mode: str = "auto",
        reg_codes: list[str] | None = None,
        dep_codes: list[str] | None = None,
        comm_codes: list[str] | None = None,
        postal_code: str | None = None,
        etats: list[int] | None = None,
        companies_only: bool = False,
        min_logements: int | None = None,
        max_logements: int | None = None,
        min_surface: float | None = None,
        max_surface: float | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = ["millesime = ?"]
        params: list[Any] = [millesime]

        if datasets and len(datasets) < len(DATASET_ORDER):
            ph = ",".join("?" for _ in datasets)
            clauses.append(f"dataset IN ({ph})")
            params.extend(datasets)

        if change_type in ("new", "updated"):
            clauses.append("change_type = ?")
            params.append(change_type)

        if update_tags:
            ph = ",".join("?" for _ in update_tags)
            clauses.append(
                f"EXISTS (SELECT 1 FROM json_each(project_updates.update_tags) jt WHERE jt.value IN ({ph}))"
            )
            params.extend(update_tags)

        if reg_codes:
            ph = ",".join("?" for _ in reg_codes)
            clauses.append(f"reg_code IN ({ph})")
            params.extend(reg_codes)

        if dep_codes:
            ph = ",".join("?" for _ in dep_codes)
            clauses.append(f"dep_code IN ({ph})")
            params.extend(dep_codes)

        if comm_codes:
            ph = ",".join("?" for _ in comm_codes)
            clauses.append(f"comm_code IN ({ph})")
            params.extend(comm_codes)

        if postal_code:
            pc = postal_code.strip()
            if len(pc) == 5 and pc.isdigit():
                clauses.append("postal_code = ?")
                params.append(pc)
            else:
                clauses.append("postal_code LIKE ?")
                params.append(f"{pc}%")

        if etats:
            ph = ",".join("?" for _ in etats)
            clauses.append(f"etat_code IN ({ph})")
            params.extend(etats)

        if companies_only:
            clauses.append("is_company = 1")

        if min_logements is not None:
            clauses.append("nb_logements >= ?")
            params.append(min_logements)
        if max_logements is not None:
            clauses.append("nb_logements <= ?")
            params.append(max_logements)

        if min_surface is not None:
            clauses.append("surface_principale >= ?")
            params.append(min_surface)
        if max_surface is not None:
            clauses.append("surface_principale <= ?")
            params.append(max_surface)

        if q and q.strip():
            q_val = q.strip()
            compact = re.sub(r"\s+", "", q_val)
            mode = q_mode
            if mode == "auto":
                if compact.isdigit() and len(compact) in (9, 14):
                    mode = "siren"
                elif _PERMIT_ID_RE.match(q_val):
                    mode = "permit_id"
                elif q_val.isdigit() and len(q_val) == 5 and not postal_code:
                    clauses.append("postal_code = ?")
                    params.append(q_val)
                    mode = "done"
                else:
                    mode = "mixed"

            if mode == "permit_id":
                upper_q = q_val.upper()
                if len(upper_q) == 13:
                    clauses.append("permit_id = ?")
                    params.append(upper_q)
                else:
                    clauses.append("permit_id LIKE ?")
                    params.append(f"{upper_q}%")
            elif mode == "siren":
                if len(compact) == 14 and compact.isdigit():
                    clauses.append(
                        "(applicant_siren = ? OR json_extract(new_row_json, '$.SIRET_DEM') = ?)"
                    )
                    params.extend([compact[:9], compact])
                elif len(compact) == 9 and compact.isdigit():
                    clauses.append("applicant_siren = ?")
                    params.append(compact)
                else:
                    clauses.append("applicant_siren LIKE ?")
                    params.append(f"{compact}%")
            elif mode == "address":
                clauses.append(
                    "LOWER(COALESCE(json_extract(new_row_json, '$.ADR_LIBVOIE_TER'), '')) LIKE ?"
                )
                params.append(f"%{q_val.lower()}%")
            elif mode == "applicant":
                clauses.append("LOWER(COALESCE(applicant_name, '')) LIKE ?")
                params.append(f"%{q_val.lower()}%")
            elif mode == "mixed":
                like = f"%{q_val.lower()}%"
                clauses.append(
                    "(LOWER(COALESCE(applicant_name, '')) LIKE ? OR LOWER(permit_id) LIKE ? OR LOWER(COALESCE(localite, '')) LIKE ? OR LOWER(COALESCE(json_extract(new_row_json, '$.ADR_LIBVOIE_TER'), '')) LIKE ?)"
                )
                params.extend([like, like, like, like])

        return " AND ".join(clauses), params

    def _hydrate_list_row(self, row: sqlite3.Row) -> dict[str, Any]:
        summary = json.loads(row["summary_json"])
        changed_fields = json.loads(row["changed_fields_json"])
        tags = json.loads(row["update_tags"])
        return {
            **summary,
            "millesime": row["millesime"],
            "prev_millesime": row["prev_millesime"],
            "change_type": row["change_type"],
            "update_tags": tags,
            "change_summary": row["change_summary"],
            "changed_count": row["changed_count"],
            "etat_prev_code": row["etat_prev_code"],
            "changed_fields": changed_fields[:12],
        }

    def _get_summary_sync(self, millesime: str) -> dict[str, Any]:
        run = self._get_run_sync(millesime)
        with self._connect() as conn:
            totals_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN change_type = 'new' THEN 1 ELSE 0 END) AS new_count,
                    SUM(CASE WHEN change_type = 'updated' THEN 1 ELSE 0 END) AS updated_count,
                    SUM(CASE WHEN is_company = 1 THEN 1 ELSE 0 END) AS companies_count,
                    COALESCE(SUM(COALESCE(nb_logements, 0)), 0) AS sum_logements,
                    COALESCE(SUM(CASE WHEN dataset IN ('logements','locaux') THEN COALESCE(surface_principale, 0) ELSE 0 END), 0) AS sum_surface_m2
                FROM project_updates
                WHERE millesime = ?
                """,
                (millesime,),
            ).fetchone()

            ds_rows = conn.execute(
                """
                SELECT
                    dataset,
                    COUNT(*) AS total,
                    SUM(CASE WHEN change_type = 'new' THEN 1 ELSE 0 END) AS new_count,
                    SUM(CASE WHEN change_type = 'updated' THEN 1 ELSE 0 END) AS updated_count
                FROM project_updates
                WHERE millesime = ?
                GROUP BY dataset
                """,
                (millesime,),
            ).fetchall()

            tag_rows = conn.execute(
                """
                SELECT jt.value AS tag, COUNT(*) AS cnt
                FROM project_updates, json_each(project_updates.update_tags) jt
                WHERE millesime = ?
                GROUP BY jt.value
                """,
                (millesime,),
            ).fetchall()

            top_deps = conn.execute(
                """
                SELECT dep_code, COUNT(*) AS cnt
                FROM project_updates
                WHERE millesime = ? AND dep_code IS NOT NULL AND dep_code != ''
                GROUP BY dep_code
                ORDER BY cnt DESC
                LIMIT 10
                """,
                (millesime,),
            ).fetchall()

        by_dataset = {ds: {"total": 0, "new_count": 0, "updated_count": 0} for ds in DATASET_ORDER}
        for r in ds_rows:
            by_dataset[r["dataset"]] = {
                "total": r["total"],
                "new_count": r["new_count"] or 0,
                "updated_count": r["updated_count"] or 0,
            }

        by_tag = {r["tag"]: r["cnt"] for r in tag_rows}

        return {
            "millesime": millesime,
            "run": run,
            "total": totals_row["total"] if totals_row else 0,
            "new_count": (totals_row["new_count"] or 0) if totals_row else 0,
            "updated_count": (totals_row["updated_count"] or 0) if totals_row else 0,
            "companies_count": (totals_row["companies_count"] or 0) if totals_row else 0,
            "sum_logements": int(totals_row["sum_logements"] or 0) if totals_row else 0,
            "sum_surface_m2": round(float(totals_row["sum_surface_m2"] or 0.0), 1)
            if totals_row
            else 0.0,
            "by_dataset": by_dataset,
            "by_tag": by_tag,
            "top_departements": [
                {"dep_code": r["dep_code"], "count": r["cnt"]} for r in top_deps
            ],
        }

    async def get_summary(self, millesime: str) -> dict[str, Any]:
        return await asyncio.to_thread(self._get_summary_sync, millesime)

    def _query_updates_sync(
        self,
        *,
        millesime: str,
        datasets: list[str] | None = None,
        change_type: str | None = None,
        update_tags: list[str] | None = None,
        q: str | None = None,
        q_mode: str = "auto",
        reg_codes: list[str] | None = None,
        dep_codes: list[str] | None = None,
        comm_codes: list[str] | None = None,
        postal_code: str | None = None,
        etats: list[int] | None = None,
        companies_only: bool = False,
        min_logements: int | None = None,
        max_logements: int | None = None,
        min_surface: float | None = None,
        max_surface: float | None = None,
        sort_by: str = "-auth_date",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        base_kwargs = {
            "millesime": millesime,
            "datasets": datasets,
            "change_type": change_type,
            "update_tags": update_tags,
            "q": q,
            "q_mode": q_mode,
            "reg_codes": reg_codes,
            "dep_codes": dep_codes,
            "comm_codes": comm_codes,
            "postal_code": postal_code,
            "etats": etats,
            "companies_only": companies_only,
            "min_logements": min_logements,
            "max_logements": max_logements,
            "min_surface": min_surface,
            "max_surface": max_surface,
        }
        where_sql, params = self._build_where(**base_kwargs)
        order_sql = _SORT_SQL_MAP.get(sort_by, _SORT_SQL_MAP["-auth_date"])
        offset = (max(1, page) - 1) * page_size

        # Facettes sans filtre dataset / change_type / tags pour garder les compteurs en direct
        where_no_ds, p_no_ds = self._build_where(**{**base_kwargs, "datasets": None})
        where_no_ct, p_no_ct = self._build_where(**{**base_kwargs, "change_type": None})
        where_no_tags, p_no_tags = self._build_where(**{**base_kwargs, "update_tags": None})

        with self._connect() as conn:
            cnt_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN change_type = 'new' THEN 1 ELSE 0 END) AS new_count,
                    SUM(CASE WHEN change_type = 'updated' THEN 1 ELSE 0 END) AS updated_count
                FROM project_updates
                WHERE {where_sql}
                """,
                params,
            ).fetchone()
            total = cnt_row["total"] if cnt_row else 0
            new_count = (cnt_row["new_count"] or 0) if cnt_row else 0
            updated_count = (cnt_row["updated_count"] or 0) if cnt_row else 0

            ds_rows = conn.execute(
                f"SELECT dataset, COUNT(*) AS cnt FROM project_updates WHERE {where_no_ds} GROUP BY dataset",
                p_no_ds,
            ).fetchall()
            dataset_counts = {ds: 0 for ds in DATASET_ORDER}
            for r in ds_rows:
                dataset_counts[r["dataset"]] = r["cnt"]

            ct_rows = conn.execute(
                f"SELECT change_type, COUNT(*) AS cnt FROM project_updates WHERE {where_no_ct} GROUP BY change_type",
                p_no_ct,
            ).fetchall()
            change_type_counts = {"new": 0, "updated": 0}
            for r in ct_rows:
                change_type_counts[r["change_type"]] = r["cnt"]

            tag_rows = conn.execute(
                f"""
                SELECT jt.value AS tag, COUNT(*) AS cnt
                FROM project_updates, json_each(project_updates.update_tags) jt
                WHERE {where_no_tags}
                GROUP BY jt.value
                """,
                p_no_tags,
            ).fetchall()
            tag_counts = {r["tag"]: r["cnt"] for r in tag_rows}

            rows = conn.execute(
                f"""
                SELECT millesime, prev_millesime, change_type, update_tags, change_summary,
                       changed_count, etat_prev_code, changed_fields_json, summary_json
                FROM project_updates
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()

        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
        return {
            "millesime": millesime,
            "total": total,
            "new_count": new_count,
            "updated_count": updated_count,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "datasets": datasets or list(DATASET_ORDER),
            "dataset_counts": dataset_counts,
            "change_type_counts": change_type_counts,
            "tag_counts": tag_counts,
            "items": [self._hydrate_list_row(r) for r in rows],
        }

    async def query_updates(self, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self._query_updates_sync, **kwargs)

    def _export_updates_sync(
        self,
        *,
        limit: int = 50000,
        sort_by: str = "-auth_date",
        **filter_kwargs: Any,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_where(**filter_kwargs)
        order_sql = _SORT_SQL_MAP.get(sort_by, _SORT_SQL_MAP["-auth_date"])
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT millesime, prev_millesime, dataset, permit_id, change_type,
                       update_tags, change_summary, changed_count, dpc_dern, dpc_aut,
                       etat_code, etat_prev_code, etat_label, auth_date, doc_date, daact_date,
                       reg_code, dep_code, comm_code, postal_code, localite,
                       applicant_name, applicant_siren, nb_logements, surface_principale, superficie_terrain
                FROM project_updates
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        return [dict(r) for r in rows]

    async def export_updates(self, **kwargs: Any) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._export_updates_sync, **kwargs)

    def _get_project_update_sync(
        self, millesime: str, dataset: str, permit_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM project_updates WHERE millesime = ? AND dataset = ? AND permit_id = ?",
                (millesime, dataset, permit_id),
            ).fetchone()
        if not row:
            return None
        return {
            "millesime": row["millesime"],
            "prev_millesime": row["prev_millesime"],
            "dataset": row["dataset"],
            "permit_id": row["permit_id"],
            "change_type": row["change_type"],
            "update_tags": json.loads(row["update_tags"] or "[]"),
            "change_summary": row["change_summary"],
            "changed_count": row["changed_count"],
            "etat_prev_code": row["etat_prev_code"],
            "changed_fields": json.loads(row["changed_fields_json"] or "[]"),
            "summary": json.loads(row["summary_json"]),
            "new_row": json.loads(row["new_row_json"]),
            "prev_row": json.loads(row["prev_row_json"]) if row["prev_row_json"] else None,
        }

    async def get_project_update(
        self, millesime: str, dataset: str, permit_id: str
    ) -> dict[str, Any] | None:
        return await asyncio.to_thread(
            self._get_project_update_sync, millesime, dataset, permit_id
        )
