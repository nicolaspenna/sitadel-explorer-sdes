"""Orchestrateur de la fiche projet exhaustive (100 % des colonnes + COG + RNE/INPI + Markdown)."""

import asyncio
from typing import Any

from app.clients.inpi_client import INPICompanyClient
from app.clients.sdes_client import SDESClient
from app.core.cache import TTLCache
from app.core.config import ACTIVE_MILLESIME, DATASETS, DETAIL_CACHE_TTL_SECONDS
from app.core.exceptions import ProjectNotFoundError, SDESValidationError
from app.core.utils import clean_siren
from app.dictionaries.category_map import CATEGORIES
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.project import DetailCategoryBlock, DetailField, ProjectDetail, ProjectSummary
from app.services.detail_builders import (
    build_applicant_card,
    build_cadastral_parcels,
    build_kpis,
    build_location_map,
    build_synthesis,
    build_timeline,
)
from app.services.markdown_exporter import build_agent_markdown
from app.services.search_service import SearchService


class DetailService:
    """Construit la fiche exhaustive (100 % colonnes) et la fiche synthèse Markdown."""

    def __init__(
        self,
        client: SDESClient,
        registry: DictionaryRegistry,
        search_service: SearchService,
        inpi_client: INPICompanyClient | None = None,
    ) -> None:
        self.client = client
        self.registry = registry
        self.search_service = search_service
        self.inpi_client = inpi_client
        self._detail_cache = TTLCache(max_size=1024)

    def _build_location_map(
        self, summary: ProjectSummary, parcels: list[dict[str, str]]
    ) -> dict[str, Any]:
        return build_location_map(summary, parcels)

    def _build_applicant_card(
        self, dataset: str, row: dict[str, Any], summary: ProjectSummary
    ) -> dict[str, Any]:
        return build_applicant_card(self.registry, dataset, row, summary)

    def _build_agent_markdown(
        self,
        dataset: str,
        summary: ProjectSummary,
        kpis: list[dict[str, Any]],
        synthesis_paragraphs: list[str],
        timeline: list[dict[str, Any]],
        applicant: dict[str, Any],
        parcels: list[dict[str, str]],
        categories: list[DetailCategoryBlock],
        traceability: dict[str, Any],
        mixed_sibling: dict[str, Any] | None,
        location_map: dict[str, Any] | None = None,
        company_governance: dict[str, Any] | None = None,
    ) -> str:
        return build_agent_markdown(
            dataset=dataset,
            summary=summary,
            kpis=kpis,
            synthesis_paragraphs=synthesis_paragraphs,
            timeline=timeline,
            applicant=applicant,
            parcels=parcels,
            categories=categories,
            traceability=traceability,
            mixed_sibling=mixed_sibling,
            location_map=location_map,
            company_governance=company_governance,
        )

    async def _safe_sibling_count(
        self, sibling_dataset: str | None, permit_id: str
    ) -> int:
        if not sibling_dataset:
            return 0
        try:
            return await self.client.fetch_count(sibling_dataset, {"NUM_DAU": f"eq:{permit_id}"})
        except Exception:
            return 0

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

    async def get_project_detail(self, dataset: str, permit_id: str) -> ProjectDetail:
        if dataset not in DATASETS:
            raise SDESValidationError(f"Jeu de données inconnu : '{dataset}'.")

        clean_id = permit_id.strip()
        cache_key = f"detail:{dataset}:{clean_id}"

        async def _load() -> ProjectDetail:
            cfg = DATASETS[dataset]
            id_filter = {cfg.id_col: f"eq:{clean_id}"}

            # Appel fiche complète (sans `columns=` -> 100 % des colonnes du millésime)
            rows = await self.client.fetch_page(
                dataset,
                id_filter,
                page=1,
                page_size=10,
                columns=None,
            )
            if not rows:
                raise ProjectNotFoundError(dataset, clean_id)

            raw_row = rows[0]

            sibling_dataset = (
                "locaux"
                if dataset == "logements"
                else ("logements" if dataset == "locaux" else None)
            )
            comm_code = str(raw_row.get("COMM") or "")
            siren_target = clean_siren(raw_row.get("SIREN_DEM")) or clean_siren(
                str(raw_row.get("SIRET_DEM") or "").strip()[:9]
            )

            sibling_count, comm_info, company_governance = await asyncio.gather(
                self._safe_sibling_count(sibling_dataset, clean_id),
                self._safe_resolve_commune(comm_code),
                self._safe_governance(siren_target),
            )

            summary = self.search_service.normalize_row(dataset, raw_row)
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

            category_blocks: list[DetailCategoryBlock] = []
            for cat in CATEGORIES:
                fields = cols_by_cat[cat.id]
                if not fields:
                    continue
                filled_in_cat = sum(1 for f in fields if not f.is_empty)
                category_blocks.append(
                    DetailCategoryBlock(
                        id=cat.id,
                        label=cat.label,
                        description=cat.description,
                        filled_count=filled_in_cat,
                        total_count=len(fields),
                        fields=fields,
                    )
                )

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
                    "permit_id": clean_id,
                    "exists": True,
                }
                if sibling_dataset and sibling_count > 0
                else None
            )

            traceability = {
                "dataset": dataset,
                "dataset_title": cfg.title,
                "rid": cfg.rid,
                "millesime": ACTIVE_MILLESIME,
                "catalogue_url": cfg.catalogue_url,
                "api_query_url": self.client.build_public_api_url(
                    dataset, id_filter, page=1, page_size=10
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

            return ProjectDetail(
                summary=summary,
                total_columns=len(ds_order),
                filled_columns=filled_columns,
                kpis=kpis,
                synthesis_title=synthesis_title,
                synthesis_paragraphs=synthesis_paragraphs,
                timeline=timeline,
                applicant=applicant,
                cadastral_parcels=parcels,
                categories=category_blocks,
                mixed_permit_sibling=mixed_sibling,
                company_governance=company_governance,
                location_map=location_map,
                traceability=traceability,
                agent_markdown=agent_markdown,
                raw_api_row=raw_row,
            )

        return await self._detail_cache.get_or_set(cache_key, DETAIL_CACHE_TTL_SECONDS, _load)
