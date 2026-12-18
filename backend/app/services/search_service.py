"""Orchestrateur de recherche Sitadel (multi-fichiers, scan borné, délégation vers compilateur & histogrammes)."""

import asyncio
import math
from typing import Any, Callable

from app.clients.sdes_client import SDESClient
from app.core.cache import DiskCache
from app.core.config import MAX_DUAL_RANGE_SCAN_PAGES
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.filters import ProjectSearchParams
from app.schemas.project import HistogramsResponse, ProjectSummary, SearchResponse
from app.services.histogram_service import HistogramService
from app.services.query_compiler import compile_dataset_query, map_order_by, summary_columns_for
from app.services.row_normalizer import normalize_row, project_sort_key


class SearchService:
    """Orchestre les recherches multi-fichiers, le mapping des filtres et les histogrammes."""

    def __init__(self, client: SDESClient, registry: DictionaryRegistry) -> None:
        self.client = client
        self.registry = registry
        self._histogram_service = HistogramService(client=client, registry=registry)

    @property
    def _disk_cache(self) -> DiskCache:
        return self._histogram_service._disk_cache

    @_disk_cache.setter
    def _disk_cache(self, value: DiskCache) -> None:
        self._histogram_service._disk_cache = value

    @property
    def _global_facets_disk(self) -> dict[str, Any]:
        return self._histogram_service._global_facets_disk

    @_global_facets_disk.setter
    def _global_facets_disk(self, value: dict[str, Any]) -> None:
        self._histogram_service._global_facets_disk = value

    def _compile_dataset_query(
        self,
        dataset: str,
        params: ProjectSearchParams,
        *,
        skip_date: bool = False,
        skip_facet: str | None = None,
    ) -> dict[str, Any]:
        return compile_dataset_query(
            self.registry, dataset, params, skip_date=skip_date, skip_facet=skip_facet
        )

    def _map_order_by(self, dataset: str, sort_by: str) -> str | None:
        return map_order_by(self.registry, dataset, sort_by)

    def normalize_row(self, dataset: str, row: dict[str, Any]) -> ProjectSummary:
        return normalize_row(self.registry, dataset, row)

    def _sort_key(self, item: ProjectSummary, sort_by: str) -> tuple[int, Any]:
        return project_sort_key(item, sort_by)

    async def get_histograms_and_facets(self, params: ProjectSearchParams) -> HistogramsResponse:
        return await self._histogram_service.get_histograms_and_facets(params)

    async def _query_single_dataset(
        self,
        dataset: str,
        params: ProjectSearchParams,
        target_page: int,
        target_page_size: int,
    ) -> dict[str, Any]:
        compiled = compile_dataset_query(self.registry, dataset, params)
        dido_filters = compiled["dido_filters"]
        date_buckets: list[str] = compiled["date_buckets"]
        post_preds: list[Callable[[dict[str, Any]], bool]] = compiled["post_predicates"]
        needs_scan: bool = compiled["needs_bounded_scan"]
        order_by = map_order_by(self.registry, dataset, params.sort_by)
        proj_cols = summary_columns_for(self.registry, dataset, compiled["extra_proj_cols"])
        warnings: list[str] = list(compiled["warnings"])

        # Cas 1 : plusieurs buckets de dates discrets (ex. 2 années ou 3 mois)
        if date_buckets:
            bucket_filters_list = [
                {**dido_filters, "DATE_REELLE_AUTORISATION": f"contains:{b}"}
                for b in date_buckets
            ]
            per_bucket_size = 100 if (target_page * target_page_size) > 20 else 20
            counts = await asyncio.gather(
                *(self.client.fetch_count(dataset, bf) for bf in bucket_filters_list)
            )
            pages = await asyncio.gather(
                *(
                    self.client.fetch_page(
                        dataset,
                        bf,
                        page=1,
                        page_size=per_bucket_size,
                        order_by=order_by,
                        columns=proj_cols,
                    )
                    for bf in bucket_filters_list
                )
            )
            total = sum(counts)
            raw_rows = [r for page_rows in pages for r in page_rows]
            if post_preds:
                raw_rows = [r for r in raw_rows if all(pred(r) for pred in post_preds)]
            summaries = [normalize_row(self.registry, dataset, r) for r in raw_rows]
            summaries.sort(key=lambda s: project_sort_key(s, params.sort_by))
            offset = (target_page - 1) * target_page_size
            if offset >= len(summaries) and total > len(summaries):
                warnings.append(
                    f"La page demandée dépasse la fenêtre fusionnée ({len(summaries)} résultats chargés sur {total}). Affinez les filtres ou la date pour paginer au-delà."
                )
            return {
                "total": total,
                "approximate": bool(post_preds),
                "items": summaries[offset : offset + target_page_size],
                "warnings": warnings,
            }

        # Cas 2 : scan borné côté serveur (double borne [min, max] ou SUPERFICIE_TERRAIN string)
        if needs_scan:
            scan_order = compiled["scan_order_by"] or order_by
            total_api = await self.client.fetch_count(dataset, dido_filters)
            matched_rows: list[dict[str, Any]] = []
            max_needed = target_page * target_page_size
            scanned = 0
            for scan_page in range(1, MAX_DUAL_RANGE_SCAN_PAGES + 1):
                batch = await self.client.fetch_page(
                    dataset,
                    dido_filters,
                    page=scan_page,
                    page_size=100,
                    order_by=scan_order,
                    columns=proj_cols,
                )
                if not batch:
                    break
                scanned += len(batch)
                for row in batch:
                    if all(pred(row) for pred in post_preds):
                        matched_rows.append(row)
                # Arrêt anticipé si tri croissant sur DATE_REELLE_AUTORISATION et borne haute dépassée
                if (
                    params.date_to
                    and scan_order == "DATE_REELLE_AUTORISATION"
                    and batch[-1].get("DATE_REELLE_AUTORISATION")
                    and str(batch[-1]["DATE_REELLE_AUTORISATION"]) > params.date_to
                ):
                    break
                # Si l'ordre de scan diffère du tri demandé ou total_api <= 600, lire toutes les pages disponibles
                if len(batch) < 100 or (
                    scan_order == order_by
                    and len(matched_rows) >= max_needed
                    and total_api > MAX_DUAL_RANGE_SCAN_PAGES * 100
                ):
                    break

            summaries = [normalize_row(self.registry, dataset, r) for r in matched_rows]
            summaries.sort(key=lambda s: project_sort_key(s, params.sort_by))
            is_approx = total_api > scanned
            est_total = len(summaries) if not is_approx else max(len(summaries), total_api)
            offset = (target_page - 1) * target_page_size
            if offset >= len(summaries) and est_total > len(summaries):
                warnings.append(
                    f"Page au-delà de la fenêtre analysée côté serveur ({len(summaries)} résultats retenus). Précisez les filtres pour réduire le volume."
                )
            return {
                "total": est_total,
                "approximate": is_approx,
                "items": summaries[offset : offset + target_page_size],
                "warnings": warnings,
            }

        # Cas 3 : requête native directe (/count + /page en parallèle)
        total, raw_rows = await asyncio.gather(
            self.client.fetch_count(dataset, dido_filters),
            self.client.fetch_page(
                dataset,
                dido_filters,
                page=target_page,
                page_size=target_page_size,
                order_by=order_by,
                columns=proj_cols,
            ),
        )
        summaries = [normalize_row(self.registry, dataset, r) for r in raw_rows]
        return {
            "total": total,
            "approximate": False,
            "items": summaries,
            "warnings": warnings,
        }

    async def search(self, params: ProjectSearchParams) -> SearchResponse:
        """Exécute la recherche sur 1 ou plusieurs fichiers Sitadel."""
        if len(params.datasets) == 1:
            ds = params.datasets[0]
            res = await self._query_single_dataset(ds, params, params.page, params.page_size)
            total = res["total"]
            total_pages = max(1, math.ceil(total / params.page_size)) if total > 0 else 1
            return SearchResponse(
                total=total,
                total_is_approximate=res["approximate"],
                page=params.page,
                page_size=params.page_size,
                total_pages=total_pages,
                datasets=list(params.datasets),
                dataset_counts={ds: total},
                items=res["items"],
                warnings=res["warnings"],
            )

        # Multi-fichiers : requête parallèle avec fenêtre suffisante pour fusion triée propre
        fetch_size = 50 if params.page * params.page_size <= 50 else 100
        results = await asyncio.gather(
            *[self._query_single_dataset(ds, params, 1, fetch_size) for ds in params.datasets]
        )

        dataset_counts: dict[str, int] = {}
        merged_items: list[ProjectSummary] = []
        warnings: list[str] = []
        approx = False

        for ds, res in zip(params.datasets, results):
            dataset_counts[ds] = res["total"]
            merged_items.extend(res["items"])
            approx = approx or res["approximate"]
            for w in res["warnings"]:
                if w not in warnings:
                    warnings.append(w)

        merged_items.sort(key=lambda s: project_sort_key(s, params.sort_by))
        total = sum(dataset_counts.values())
        offset = (params.page - 1) * params.page_size
        page_items = merged_items[offset : offset + params.page_size]
        total_pages = max(1, math.ceil(total / params.page_size)) if total > 0 else 1

        if offset + params.page_size > fetch_size * len(params.datasets):
            warnings.append(
                "En recherche multi-fichiers simultanée, la pagination est optimisée sur les premiers résultats fusionnés ; sélectionnez un fichier précis pour explorer au-delà."
            )

        return SearchResponse(
            total=total,
            total_is_approximate=approx,
            page=params.page,
            page_size=params.page_size,
            total_pages=total_pages,
            datasets=list(params.datasets),
            dataset_counts=dataset_counts,
            items=page_items,
            warnings=warnings,
        )
