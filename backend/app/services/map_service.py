"""Orchestrateur cartographique : tuiles MVT, choroplèthes, stats, inspection filtrée et géocodage."""

import asyncio
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from app.clients.geo_client import GeoClient
from app.clients.sdes_client import SDESClient
from app.core.config import DATASETS, MAP_ON_DEMAND_HYDRATE_LIMIT, UPDATES_DB_PATH
from app.core.exceptions import SDESValidationError
from app.core.gcs_sync import backup_sqlite_to_gcs
from app.core.utils import clean_siren, repair_display_text, strip_accents_lower
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.filters import ProjectSearchParams
from app.services.map_geo_store import MapGeoStore
from app.services.mvt_encoder import encode_points_mvt, tile_xyz_to_bbox
from app.services.parcel_geocoder import geocode_records_hybrid
from app.services.query_compiler import compile_dataset_query, summary_columns_for
from app.services.row_normalizer import normalize_row
from app.services.updates_diff import coerce_csv_row

logger = logging.getLogger(__name__)

_PARCEL_ID_RE = re.compile(r"^\d[\dAB]\d{3}[A-Z0-9]{5}\d{4}$")
_COMM_CODE_RE = re.compile(r"^\d[\dAB]\d{3}$")

PRECISION_LABELS: dict[str, str] = {
    "parcel": "Centroïde parcelle cadastrale (Etalab)",
    "address": "Géocodage adresse (BAN / Géoplateforme)",
    "commune": "Localisation approximative (centroïde commune COG)",
}


def _annotation_precision(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for item in items:
        prec = str(item.get("geo_precision") or "commune")
        item["geo_precision_label"] = PRECISION_LABELS.get(prec, prec)
    return items


class MapService:
    """Coordonne le rendu MVT ultra-réactif, le géocodage hybride et les vues territoriales."""

    def __init__(
        self,
        *,
        client: SDESClient,
        registry: DictionaryRegistry,
        geo_client: GeoClient,
        store: MapGeoStore,
    ) -> None:
        self.client = client
        self.registry = registry
        self.geo_client = geo_client
        self.store = store
        self._commune_upgrade_locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    async def get_status(self) -> dict[str, Any]:
        status = await self.store.get_status()
        status["precision_labels"] = PRECISION_LABELS
        return status

    async def get_tile_pbf(
        self,
        z: int,
        x: int,
        y: int,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
    ) -> bytes:
        """Retourne une tuile vectorielle MVT (`permits`) strictement filtrée."""
        bbox = tile_xyz_to_bbox(z, x, y)
        features = await self.store.query_tile_points(
            z,
            x,
            y,
            bbox,
            filters,
            companies_only=companies_only,
        )
        return await asyncio.to_thread(encode_points_mvt, "permits", features, z, x, y)

    async def get_choropleth(
        self,
        level: str,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parent_code: str | None = None,
    ) -> dict[str, Any]:
        if level not in ("departement", "commune"):
            raise SDESValidationError(f"Niveau choroplèthe invalide : '{level}'.")
        return await self.store.query_choropleth(
            level,
            filters,
            companies_only=companies_only,
            parent_code=parent_code,
        )

    async def get_stats(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        level: str = "france",
        code: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        if level not in ("france", "region", "departement", "commune"):
            raise SDESValidationError(f"Niveau statistique invalide : '{level}'.")
        return await self.store.query_stats(
            filters,
            companies_only=companies_only,
            level=level,
            code=code,
            bbox=bbox,
        )

    async def upgrade_commune_cadastre(self, comm_code: str) -> dict[str, Any]:
        """Télécharge le cadastre Etalab d'une commune (1 fois) et affine les points en base."""
        clean_comm = comm_code.strip().upper()
        if not _COMM_CODE_RE.match(clean_comm):
            raise SDESValidationError(f"Code commune INSEE invalide : '{comm_code}'.")

        lock = self._commune_upgrade_locks.setdefault(clean_comm, asyncio.Lock())
        async with lock:
            cached = await self.store.get_cached_cadastre_communes([clean_comm])
            if clean_comm in cached:
                return {
                    "comm_code": clean_comm,
                    "parcels_loaded": 0,
                    "permits_upgraded": 0,
                    "already_cached": True,
                }
            parcels = await self.geo_client.fetch_commune_cadastre_parcels(clean_comm)
            status = "ok" if parcels else "empty"
            upgraded = await self.store.upgrade_commune_with_cadastre(
                clean_comm, parcels, status=status
            )
            return {
                "comm_code": clean_comm,
                "parcels_loaded": len(parcels),
                "permits_upgraded": upgraded,
                "already_cached": False,
            }

    async def inspect_location(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parcel_id: str | None = None,
        dataset: str | None = None,
        permit_id: str | None = None,
        lon: float | None = None,
        lat: float | None = None,
        radius_m: float = 45.0,
    ) -> dict[str, Any]:
        """Inspecte les permis à un point ou une parcelle en restant dans le filtre actif."""
        upgraded = False
        clean_parcel = parcel_id.strip().upper() if parcel_id and parcel_id.strip() else None
        if clean_parcel and _COMM_CODE_RE.match(clean_parcel[:5]):
            try:
                res = await self.upgrade_commune_cadastre(clean_parcel[:5])
                upgraded = not res["already_cached"] and res["permits_upgraded"] > 0
            except Exception as exc:
                logger.debug("Upgrade cadastre opportuniste ignoré pour %s : %s", clean_parcel[:5], exc)

        items = await self.store.query_inspect(
            filters,
            companies_only=companies_only,
            parcel_id=clean_parcel,
            dataset=dataset,
            permit_id=permit_id,
            lon=lon,
            lat=lat,
            radius_m=radius_m,
        )
        _annotation_precision(items)
        return {
            "total": len(items),
            "parcel_id": clean_parcel,
            "comm_cadastre_upgraded": upgraded,
            "items": items,
        }

    async def search_geo(self, query: str) -> dict[str, Any]:
        """Autocomplétion unifiée : parcelle cadastrale 14 car., régions, départements, communes & BAN."""
        raw = query.strip()
        if len(raw) < 2:
            return {"query": raw, "suggestions": []}

        compact = re.sub(r"\s+", "", raw).upper()
        suggestions: list[dict[str, Any]] = []

        # 1. Parcelle cadastrale directe à 14 caractères (ex. 69382000AK0096)
        if _PARCEL_ID_RE.match(compact):
            try:
                p_hit = await self.geo_client.lookup_parcel_geopf(compact)
                if p_hit and p_hit.get("lon") is not None and p_hit.get("lat") is not None:
                    suggestions.append(
                        {
                            "kind": "parcelle",
                            "code": p_hit.get("parcel_id") or compact,
                            "label": f"Parcelle {p_hit.get('parcel_id') or compact}",
                            "subtitle": p_hit.get("label") or f"Commune {compact[:5]}",
                            "lon": float(p_hit["lon"]),
                            "lat": float(p_hit["lat"]),
                            "zoom": 16.5,
                            "level": "parcelle",
                            "comm_code": compact[:5],
                            "parcel_id": p_hit.get("parcel_id") or compact,
                        }
                    )
            except Exception:
                pass

        norm = strip_accents_lower(raw)

        # 2. Départements (centroïdes officiels COG déjà chargés)
        for code, dep in self.registry.departements.items():
            if dep.longitude is None or dep.latitude is None:
                continue
            if code.lower() == norm or norm in strip_accents_lower(dep.name):
                suggestions.append(
                    {
                        "kind": "departement",
                        "code": code,
                        "label": f"{dep.name} ({code})",
                        "subtitle": "Département",
                        "lon": float(dep.longitude),
                        "lat": float(dep.latitude),
                        "zoom": 9.0,
                        "level": "departement",
                        "dep_code": code,
                    }
                )
                if len([s for s in suggestions if s["kind"] == "departement"]) >= 3:
                    break

        # 3. Régions
        for code, reg in self.registry.regions.items():
            if reg.longitude is None or reg.latitude is None:
                continue
            if code.lower() == norm or norm in strip_accents_lower(reg.name):
                suggestions.append(
                    {
                        "kind": "region",
                        "code": code,
                        "label": f"{reg.name} ({code})",
                        "subtitle": "Région",
                        "lon": float(reg.longitude),
                        "lat": float(reg.latitude),
                        "zoom": 7.0,
                        "level": "region",
                    }
                )
                if len([s for s in suggestions if s["kind"] == "region"]) >= 2:
                    break

        # 4. Communes + adresses BAN en parallèle
        comm_task = self.geo_client.fetch_commune_centroids()
        ban_task = self.geo_client.search_address_ban(raw, limit=6)
        centroids_res, ban_res = await asyncio.gather(
            comm_task, ban_task, return_exceptions=True
        )

        if isinstance(centroids_res, dict):
            comm_hits: list[tuple[int, str, dict[str, Any]]] = []
            for code, meta in centroids_res.items():
                nom = str(meta.get("nom") or "")
                nom_norm = strip_accents_lower(nom)
                if code == compact or nom_norm.startswith(norm) or norm in nom_norm:
                    score = 0 if (code == compact or nom_norm == norm) else (1 if nom_norm.startswith(norm) else 2)
                    comm_hits.append((score, code, meta))
            comm_hits.sort(key=lambda x: (x[0], str(x[2].get("nom") or "")))
            for _, code, meta in comm_hits[:5]:
                suggestions.append(
                    {
                        "kind": "commune",
                        "code": code,
                        "label": f"{meta['nom']} ({code})",
                        "subtitle": f"Commune · Dép. {meta.get('dep') or code[:2]}",
                        "lon": float(meta["lon"]),
                        "lat": float(meta["lat"]),
                        "zoom": 13.0,
                        "level": "commune",
                        "comm_code": code,
                        "dep_code": str(meta.get("dep") or code[:2]),
                    }
                )

        if isinstance(ban_res, list):
            for hit in ban_res:
                rtype = hit.get("type")
                if rtype == "municipality":
                    continue
                suggestions.append(
                    {
                        "kind": "address",
                        "code": str(hit.get("citycode") or ""),
                        "label": str(hit.get("label") or ""),
                        "subtitle": f"Adresse BAN · {hit.get('postcode') or ''}".strip(" ·"),
                        "lon": float(hit["lon"]),
                        "lat": float(hit["lat"]),
                        "zoom": 16.0 if rtype == "housenumber" else 14.5,
                        "level": "commune",
                        "comm_code": str(hit.get("citycode") or ""),
                    }
                )

        return {"query": raw, "suggestions": suggestions[:12]}

    async def hydrate_filter_from_dido(
        self,
        params: ProjectSearchParams,
        *,
        companies_only: bool = False,
        max_rows: int = MAP_ON_DEMAND_HYDRATE_LIMIT,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Interroge l'API DiDo selon les filtres actifs (et une zone `bbox` optionnelle), géocode et indexe."""
        normalized_rows: list[tuple[str, dict[str, Any], Any]] = []
        warnings: list[str] = []
        total_fetched = 0

        has_explicit_territory = bool(
            params.comm_codes or params.dep_codes or params.reg_codes or params.postal_code
        )
        scope_mode = "explicit_filter" if has_explicit_territory else "national"
        scope_communes_count = 0
        scope_communes_sample: list[str] = []
        geo_filter_batches: list[dict[str, str]] = [{}]

        if bbox is not None and not has_explicit_territory:
            bbox_communes = await self.geo_client.resolve_communes_in_bbox(bbox)
            if 1 <= len(bbox_communes) <= 120:
                scope_mode = "viewport_communes"
                scope_communes_count = len(bbox_communes)
                scope_communes_sample = [str(c["nom"]) for c in bbox_communes[:6]]
                codes = [str(c["code"]) for c in bbox_communes]
                batch_size = 35
                geo_filter_batches = []
                for start in range(0, len(codes), batch_size):
                    chunk = codes[start : start + batch_size]
                    expr = (
                        f"eq:{chunk[0]}"
                        if len(chunk) == 1
                        else "in:" + ",".join(chunk)
                    )
                    geo_filter_batches.append({"COMM": expr})
            elif len(bbox_communes) > 120:
                deps = list(
                    dict.fromkeys(
                        str(c["dep"]) for c in bbox_communes if c.get("dep")
                    )
                )
                if 1 <= len(deps) <= 20:
                    scope_mode = "viewport_deps"
                    scope_communes_count = len(bbox_communes)
                    scope_communes_sample = [f"Dép. {d}" for d in deps[:6]]
                    dep_expr = (
                        f"eq:{deps[0]}"
                        if len(deps) == 1
                        else "in:" + ",".join(deps)
                    )
                    geo_filter_batches = [{"DEP_CODE": dep_expr}]

        for dataset in params.datasets:
            compiled = compile_dataset_query(self.registry, dataset, params)
            dido_filters = dict(compiled["dido_filters"])
            date_buckets: list[str] = compiled["date_buckets"]
            post_preds = compiled["post_predicates"]
            proj_cols = summary_columns_for(self.registry, dataset, compiled["extra_proj_cols"])
            warnings.extend(compiled["warnings"])

            per_ds_budget = max(100, max_rows // max(1, len(params.datasets)))
            seen_ids: set[str] = set()
            cfg = DATASETS[dataset]

            base_variants = (
                [{**dido_filters, "DATE_REELLE_AUTORISATION": f"contains:{b}"} for b in date_buckets]
                if date_buckets
                else [dido_filters]
            )
            filter_variants = [
                {**base_flt, **geo_flt}
                for geo_flt in geo_filter_batches
                for base_flt in base_variants
            ]

            for flt in filter_variants:
                if len(seen_ids) >= per_ds_budget:
                    break
                remaining = per_ds_budget - len(seen_ids)
                cnt = await self.client.fetch_count(dataset, flt)
                if cnt == 0:
                    continue

                rows: list[dict[str, Any]] = []
                if cnt <= remaining:
                    raw_csv_list = await self.client.fetch_csv_rows(
                        dataset, flt, columns=proj_cols
                    )
                    rows = [
                        coerce_csv_row(self.registry, dataset, raw_csv)
                        for raw_csv in raw_csv_list
                    ]
                else:
                    warnings.append(
                        f"{cfg.short_label} : chargement limité aux {remaining} dossiers les plus récents sur {cnt}."
                    )
                    max_pages = max(1, (remaining + 99) // 100)
                    for page in range(1, max_pages + 1):
                        page_rows = await self.client.fetch_page(
                            dataset,
                            flt,
                            page=page,
                            page_size=100,
                            order_by="-DATE_REELLE_AUTORISATION",
                            columns=proj_cols,
                        )
                        if not page_rows:
                            break
                        rows.extend(page_rows)
                        if len(page_rows) < 100 or len(rows) >= remaining:
                            break

                for row in rows:
                    if not all(pred(row) for pred in post_preds):
                        continue
                    pid = str(row.get(cfg.id_col) or "").strip()
                    if not pid or pid in seen_ids:
                        continue
                    summary = normalize_row(self.registry, dataset, row)
                    if companies_only:
                        siren = clean_siren(summary.applicant_siren) or clean_siren(
                            summary.applicant_siret[:9] if summary.applicant_siret else None
                        )
                        if summary.is_anonymized_applicant or (not siren and not summary.applicant_name):
                            continue
                    seen_ids.add(pid)
                    normalized_rows.append((dataset, row, summary))
                    total_fetched += 1
                    if len(seen_ids) >= per_ds_budget:
                        break

        if not normalized_rows:
            return {
                "fetched": 0,
                "indexed": 0,
                "used_cadastre_communes": False,
                "scope_mode": scope_mode,
                "scope_communes_count": scope_communes_count,
                "scope_communes_sample": scope_communes_sample,
                "warnings": list(dict.fromkeys(warnings)),
            }

        unique_comms = {
            str(s.comm_code).strip()
            for _, _, s in normalized_rows
            if s.comm_code and _COMM_CODE_RE.match(str(s.comm_code).strip())
        }
        use_cadastre = len(unique_comms) <= 40
        records = await geocode_records_hybrid(
            self.geo_client,
            self.store,
            normalized_rows,
            use_cadastre_communes=use_cadastre,
        )
        # Recomplète localite proprement si repair_display_text utile
        for rec in records:
            if rec.get("localite"):
                rec["localite"] = repair_display_text(rec["localite"])

        indexed = await self.store.upsert_permits(records)
        if indexed > 0:
            task = asyncio.create_task(
                backup_sqlite_to_gcs(self.store.db_path, "sitadel_map.db.gz")
            )
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        status = await self.store.get_status()
        return {
            "fetched": total_fetched,
            "indexed": indexed,
            "used_cadastre_communes": use_cadastre,
            "total_in_db": status["total"],
            "scope_mode": scope_mode,
            "scope_communes_count": scope_communes_count,
            "scope_communes_sample": scope_communes_sample,
            "warnings": list(dict.fromkeys(warnings)),
        }

    async def index_from_updates_db(
        self,
        updates_db_path: Path = UPDATES_DB_PATH,
        *,
        millesime: str | None = None,
        use_cadastre_communes: bool = False,
        batch_size: int = 4000,
    ) -> dict[str, Any]:
        """Géocode et indexe dans `sitadel_map.db` tous les dossiers archivés dans `sitadel_updates.db`."""
        if not updates_db_path.exists():
            raise FileNotFoundError(f"Base absente : {updates_db_path}")

        def _load_updates_sync() -> tuple[str, list[tuple[str, dict[str, Any]]]]:
            conn = sqlite3.connect(str(updates_db_path), timeout=20.0)
            conn.row_factory = sqlite3.Row
            try:
                target_mil = millesime
                if not target_mil:
                    row = conn.execute(
                        "SELECT millesime FROM millesime_runs WHERE status='completed' ORDER BY millesime DESC LIMIT 1"
                    ).fetchone()
                    if not row:
                        row = conn.execute(
                            "SELECT DISTINCT millesime FROM project_updates ORDER BY millesime DESC LIMIT 1"
                        ).fetchone()
                    if not row:
                        return "", []
                    target_mil = str(row["millesime"])
                db_rows = conn.execute(
                    "SELECT dataset, new_row_json FROM project_updates WHERE millesime = ?",
                    (target_mil,),
                ).fetchall()
                return target_mil, [
                    (str(r["dataset"]), json.loads(r["new_row_json"])) for r in db_rows
                ]
            finally:
                conn.close()

        target_mil, raw_pairs = await asyncio.to_thread(_load_updates_sync)
        if not raw_pairs:
            return {"millesime": target_mil, "source_rows": 0, "indexed": 0}

        # Pré-charge en une passe les centroïdes communes avant les lots
        await self.geo_client.fetch_commune_centroids()

        total_indexed = 0
        for i in range(0, len(raw_pairs), batch_size):
            chunk = raw_pairs[i : i + batch_size]
            normalized = [
                (ds, raw_row, normalize_row(self.registry, ds, raw_row))
                for ds, raw_row in chunk
                if ds in DATASETS
            ]
            records = await geocode_records_hybrid(
                self.geo_client,
                self.store,
                normalized,
                use_cadastre_communes=use_cadastre_communes,
            )
            is_last = i + batch_size >= len(raw_pairs)
            scope_key = f"updates:{target_mil}" if is_last else None
            scope_label = f"Suivi actualisation {target_mil}" if is_last else None
            total_indexed += await self.store.upsert_permits(
                records,
                scope_key=scope_key,
                scope_label=scope_label,
            )

        status = await self.store.get_status()
        return {
            "millesime": target_mil,
            "source_rows": len(raw_pairs),
            "indexed": total_indexed,
            "status": status,
        }
