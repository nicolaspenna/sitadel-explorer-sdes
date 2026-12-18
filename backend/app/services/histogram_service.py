"""Service de calcul des histogrammes temporels (années/mois) et facettes latérales."""

import asyncio
import hashlib
import json
from typing import Any

from app.clients.sdes_client import SDESClient
from app.core.cache import DiskCache, TTLCache
from app.core.config import (
    ACTIVE_MILLESIME,
    CACHE_DIR,
    DATASETS,
    FACET_CACHE_TTL_SECONDS,
    YEAR_MAX,
    YEAR_MIN,
)
from app.core.exceptions import SDESRateLimitError, SDESTimeoutError
from app.core.utils import to_int
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.filters import ProjectSearchParams
from app.schemas.project import BarBucket, FacetGroup, FacetOption, HistogramsResponse
from app.services.query_compiler import compile_dataset_query

MONTH_LABELS: tuple[tuple[str, str], ...] = (
    ("01", "Jan"),
    ("02", "Fév"),
    ("03", "Mar"),
    ("04", "Avr"),
    ("05", "Mai"),
    ("06", "Juin"),
    ("07", "Juil"),
    ("08", "Août"),
    ("09", "Sep"),
    ("10", "Oct"),
    ("11", "Nov"),
    ("12", "Déc"),
)

_MAX_FACET_BUCKET_QUERIES = 24


def is_unfiltered_except_date(params: ProjectSearchParams) -> bool:
    """Indique si aucun critère autre que les filtres de dates n'est actif."""
    return not any(
        [
            params.q,
            params.reg_codes,
            params.dep_codes,
            params.comm_codes,
            params.postal_code,
            params.etats,
            params.type_dau,
            params.nature_projet,
            params.destination_principale,
            params.zone_op,
            params.rec_archi is not None,
            params.agrivoltaique is not None,
            params.min_logements is not None,
            params.max_logements is not None,
            params.min_surface is not None,
            params.max_surface is not None,
            params.min_terrain is not None,
            params.max_terrain is not None,
            params.adv,
        ]
    )


def has_date_filters(params: ProjectSearchParams) -> bool:
    """Indique si un filtre temporel quelconque (années, mois ou plage) est actif."""
    return bool(params.years or params.months or params.date_from or params.date_to)


class HistogramService:
    """Calcule et met en cache les séries annuelles, mensuelles et facettes Sitadel."""

    def __init__(self, client: SDESClient, registry: DictionaryRegistry) -> None:
        self.client = client
        self.registry = registry
        self._hist_cache = TTLCache(max_size=512)
        self._disk_cache = DiskCache(CACHE_DIR)
        self._disk_lock = asyncio.Lock()
        self._global_facets_disk: dict[str, Any] = self._disk_cache.read_json(
            f"global_facets_{ACTIVE_MILLESIME}"
        )

    async def safe_count(self, dataset: str, filters: dict[str, str]) -> int | None:
        """Exécute fetch_count en tolérant un rate-limit ou timeout transitoire sur une facette."""
        try:
            return await self.client.fetch_count(dataset, filters)
        except (SDESRateLimitError, SDESTimeoutError):
            return None

    async def _count_facet_options(
        self,
        dataset: str,
        params: ProjectSearchParams,
        facet_key: str,
        col_name: str,
        codes: list[Any],
    ) -> dict[str, int | None]:
        """Compte les modalités d'une facette en agrégeant les `date_buckets` le cas échéant."""
        if not codes:
            return {}
        compiled = compile_dataset_query(
            self.registry, dataset, params, skip_facet=facet_key
        )
        dido_filters = compiled["dido_filters"]
        date_buckets: list[str] = compiled["date_buckets"]
        str_codes = [str(c) for c in codes]

        if not date_buckets:
            vals = await asyncio.gather(
                *(
                    self.safe_count(dataset, {**dido_filters, col_name: f"eq:{c}"})
                    for c in codes
                )
            )
            return dict(zip(str_codes, vals))

        if len(date_buckets) * len(codes) > _MAX_FACET_BUCKET_QUERIES:
            return {k: None for k in str_codes}

        async def _sum_for_code(code_val: Any) -> int | None:
            bucket_counts = await asyncio.gather(
                *(
                    self.safe_count(
                        dataset,
                        {
                            **dido_filters,
                            "DATE_REELLE_AUTORISATION": f"contains:{b}",
                            col_name: f"eq:{code_val}",
                        },
                    )
                    for b in date_buckets
                )
            )
            if any(c is None for c in bucket_counts):
                return None
            return sum(int(c) for c in bucket_counts if c is not None)

        vals = await asyncio.gather(*(_sum_for_code(c) for c in codes))
        return dict(zip(str_codes, vals))

    def _read_global_disk_cache(
        self,
        dataset: str,
        month_target_year: int,
        has_date: bool,
        years_list: list[int],
    ) -> tuple[dict[str, int] | None, dict[str, int] | None, dict[str, dict[str, int]] | None]:
        years_key = f"{dataset}:years"
        months_key = f"{dataset}:months:{month_target_year}"
        facets_key = f"{dataset}:facets:all"
        legacy_entry = self._global_facets_disk.get(f"{dataset}:y{month_target_year}")

        cached_years: dict[str, int] | None = None
        cached_months: dict[str, int] | None = None
        cached_facets: dict[str, dict[str, int]] | None = None

        raw_years = self._global_facets_disk.get(years_key)
        if raw_years is None and isinstance(legacy_entry, dict):
            raw_years = legacy_entry.get("years")
        if (
            isinstance(raw_years, dict)
            and all(str(y) in raw_years and raw_years[str(y)] is not None for y in years_list)
        ):
            cached_years = {str(y): int(raw_years[str(y)]) for y in years_list}

        raw_months = self._global_facets_disk.get(months_key)
        if raw_months is None and isinstance(legacy_entry, dict):
            raw_months = legacy_entry.get("months")
        if (
            isinstance(raw_months, dict)
            and all(mm in raw_months and raw_months[mm] is not None for mm, _ in MONTH_LABELS)
        ):
            cached_months = {mm: int(raw_months[mm]) for mm, _ in MONTH_LABELS}

        if not has_date:
            raw_facets = self._global_facets_disk.get(facets_key)
            if isinstance(raw_facets, dict) and all(
                k in raw_facets and isinstance(raw_facets[k], dict)
                for k in (
                    "etats",
                    "type_dau",
                    "nature_projet",
                    "zone_op",
                    "destination_principale",
                )
            ):
                all_vals = [
                    v for d in raw_facets.values() if isinstance(d, dict) for v in d.values()
                ]
                if raw_facets.get("etats") and all(v is not None for v in all_vals):
                    cached_facets = {
                        k: {fk: int(fv) for fk, fv in d.items()}
                        for k, d in raw_facets.items()
                    }

        return cached_years, cached_months, cached_facets

    async def compute_dataset_histograms(
        self,
        dataset: str,
        params: ProjectSearchParams,
        month_target_year: int,
    ) -> dict[str, Any]:
        """Calcule les séries et facettes pour un seul dataset (avec raccourcis cache & <=100 lignes)."""
        cfg = DATASETS[dataset]
        ds_cols = self.registry.columns_by_dataset[dataset]
        is_global = is_unfiltered_except_date(params)
        has_date = has_date_filters(params)
        years_list = list(range(YEAR_MIN, YEAR_MAX + 1))

        years_key = f"{dataset}:years"
        months_key = f"{dataset}:months:{month_target_year}"
        facets_key = f"{dataset}:facets:all"

        cached_years: dict[str, int] | None = None
        cached_months: dict[str, int] | None = None
        cached_facets: dict[str, dict[str, int]] | None = None

        if is_global:
            cached_years, cached_months, cached_facets = self._read_global_disk_cache(
                dataset, month_target_year, has_date, years_list
            )

        if cached_years is not None and cached_months is not None and cached_facets is not None:
            return {
                "years": cached_years,
                "months": cached_months,
                "etats": cached_facets["etats"],
                "type_dau": cached_facets["type_dau"],
                "nature_projet": cached_facets["nature_projet"],
                "zone_op": cached_facets["zone_op"],
                "destination_principale": (
                    cached_facets["destination_principale"] if len(params.datasets) == 1 else {}
                ),
            }

        base_no_date = compile_dataset_query(
            self.registry, dataset, params, skip_date=True
        )["dido_filters"]

        need_years = cached_years is None
        need_months = cached_months is None
        need_facets = cached_facets is None

        base_total: int | None = None
        if need_years or need_months:
            base_total = await self.safe_count(dataset, base_no_date)

        no_facet_filters = not any(
            [
                params.etats,
                params.type_dau,
                params.nature_projet,
                params.destination_principale,
                params.zone_op,
            ]
        )

        year_counts: dict[str, int | None] = dict(cached_years) if cached_years is not None else {}
        month_counts: dict[str, int | None] = (
            dict(cached_months) if cached_months is not None else {}
        )
        etat_codes = [2, 5, 6, 4]
        type_codes = ["PC", "DP", "PA", "PD"] if cfg.has_type_dau else []
        nature_codes = [1, 2, 3, 4, 5, 6] if "NATURE_PROJET_COMPLETEE" in ds_cols else []
        zone_codes = [1, 2, 3, 4]
        compute_dest = ("DESTINATION_PRINCIPALE" in ds_cols) and (
            len(params.datasets) == 1 or (is_global and not has_date)
        )
        dest_codes: list[int] = (
            ([1, 2] if dataset == "logements" else [1, 2, 3, 4, 6, 7, 8, 9])
            if compute_dest
            else []
        )

        etat_counts: dict[str, int | None] = (
            dict(cached_facets["etats"]) if cached_facets is not None else {}
        )
        type_counts: dict[str, int | None] = (
            dict(cached_facets["type_dau"]) if cached_facets is not None else {}
        )
        nature_counts: dict[str, int | None] = (
            dict(cached_facets["nature_projet"]) if cached_facets is not None else {}
        )
        zone_counts: dict[str, int | None] = (
            dict(cached_facets["zone_op"]) if cached_facets is not None else {}
        )
        dest_counts: dict[str, int | None] = (
            dict(cached_facets["destination_principale"]) if cached_facets is not None else {}
        )

        year_coros: list[Any] = []
        month_coros: list[Any] = []

        # Raccourci local lorsque la recherche contient <= 100 lignes au total
        if base_total is not None and base_total <= 100 and (need_years or need_months):
            hist_cols = [
                c
                for c in (
                    "DATE_REELLE_AUTORISATION",
                    cfg.etat_col,
                    "TYPE_DAU",
                    "NATURE_PROJET_COMPLETEE",
                    "DESTINATION_PRINCIPALE",
                    "ZONE_OP",
                )
                if c in ds_cols
            ]
            rows = (
                await self.client.fetch_page(
                    dataset, base_no_date, page=1, page_size=100, columns=hist_cols
                )
                if base_total > 0
                else []
            )
            if need_years:
                year_counts = {str(y): 0 for y in years_list}
            if need_months:
                month_counts = {mm: 0 for mm, _ in MONTH_LABELS}
            for r in rows:
                d = str(r.get("DATE_REELLE_AUTORISATION") or "")
                if need_years and len(d) >= 4 and d[:4] in year_counts:
                    year_counts[d[:4]] = (year_counts[d[:4]] or 0) + 1
                if (
                    need_months
                    and len(d) >= 7
                    and d[:4] == str(month_target_year)
                    and d[5:7] in month_counts
                ):
                    month_counts[d[5:7]] = (month_counts[d[5:7]] or 0) + 1

            if need_facets and no_facet_filters and not has_date:
                etat_counts = {str(c): 0 for c in etat_codes}
                type_counts = {c: 0 for c in type_codes}
                nature_counts = {str(c): 0 for c in nature_codes}
                zone_counts = {str(c): 0 for c in zone_codes}
                dest_counts = {str(c): 0 for c in dest_codes}
                for r in rows:
                    ev = str(to_int(r.get(cfg.etat_col)) or "")
                    if ev in etat_counts:
                        etat_counts[ev] = (etat_counts[ev] or 0) + 1
                    tv = str(r.get("TYPE_DAU") or "")
                    if tv in type_counts:
                        type_counts[tv] = (type_counts[tv] or 0) + 1
                    nv = str(to_int(r.get("NATURE_PROJET_COMPLETEE")) or "")
                    if nv in nature_counts:
                        nature_counts[nv] = (nature_counts[nv] or 0) + 1
                    zv = str(to_int(r.get("ZONE_OP")) or "")
                    if zv in zone_counts:
                        zone_counts[zv] = (zone_counts[zv] or 0) + 1
                    dv = str(to_int(r.get("DESTINATION_PRINCIPALE")) or "")
                    if dv in dest_counts:
                        dest_counts[dv] = (dest_counts[dv] or 0) + 1
                need_facets = False
        else:
            if need_years:
                year_coros = [
                    self.safe_count(
                        dataset, {**base_no_date, "DATE_REELLE_AUTORISATION": f"contains:{y}-"}
                    )
                    for y in years_list
                ]
            if need_months:
                month_coros = [
                    self.safe_count(
                        dataset,
                        {
                            **base_no_date,
                            "DATE_REELLE_AUTORISATION": f"contains:{month_target_year}-{mm}-",
                        },
                    )
                    for mm, _lbl in MONTH_LABELS
                ]

        facet_tasks = []
        if need_facets:
            facet_tasks = [
                self._count_facet_options(dataset, params, "etats", cfg.etat_col, etat_codes),
                self._count_facet_options(dataset, params, "type_dau", "TYPE_DAU", type_codes),
                self._count_facet_options(
                    dataset, params, "nature_projet", "NATURE_PROJET_COMPLETEE", nature_codes
                ),
                self._count_facet_options(dataset, params, "zone_op", "ZONE_OP", zone_codes),
                self._count_facet_options(
                    dataset,
                    params,
                    "destination_principale",
                    "DESTINATION_PRINCIPALE",
                    dest_codes,
                ),
            ]

        gathered = await asyncio.gather(*year_coros, *month_coros, *facet_tasks)

        idx = 0
        if year_coros:
            year_counts = dict(zip([str(y) for y in years_list], gathered[idx : idx + len(years_list)]))
            idx += len(years_list)
        if month_coros:
            month_counts = dict(zip([mm for mm, _ in MONTH_LABELS], gathered[idx : idx + 12]))
            idx += 12
        if need_facets:
            etat_counts, type_counts, nature_counts, zone_counts, dest_counts = gathered[idx : idx + 5]

        if is_global:
            await self._persist_global_snapshot(
                years_key=years_key,
                months_key=months_key,
                facets_key=facets_key,
                years_list=years_list,
                has_date=has_date,
                cached_years=cached_years,
                cached_months=cached_months,
                cached_facets=cached_facets,
                year_counts=year_counts,
                month_counts=month_counts,
                etat_counts=etat_counts,
                type_counts=type_counts,
                nature_counts=nature_counts,
                zone_counts=zone_counts,
                dest_counts=dest_counts,
            )

        return {
            "years": year_counts,
            "months": month_counts,
            "etats": etat_counts,
            "type_dau": type_counts,
            "nature_projet": nature_counts,
            "zone_op": zone_counts,
            "destination_principale": dest_counts if len(params.datasets) == 1 else {},
        }

    async def _persist_global_snapshot(
        self,
        *,
        years_key: str,
        months_key: str,
        facets_key: str,
        years_list: list[int],
        has_date: bool,
        cached_years: dict[str, int] | None,
        cached_months: dict[str, int] | None,
        cached_facets: dict[str, dict[str, int]] | None,
        year_counts: dict[str, int | None],
        month_counts: dict[str, int | None],
        etat_counts: dict[str, int | None],
        type_counts: dict[str, int | None],
        nature_counts: dict[str, int | None],
        zone_counts: dict[str, int | None],
        dest_counts: dict[str, int | None],
    ) -> None:
        snapshot: dict[str, Any] | None = None
        async with self._disk_lock:
            disk_updated = False
            if (
                cached_years is None
                and year_counts
                and all(year_counts.get(str(y)) is not None for y in years_list)
            ):
                self._global_facets_disk[years_key] = {
                    str(y): int(year_counts[str(y)]) for y in years_list  # type: ignore[arg-type]
                }
                disk_updated = True
            if (
                cached_months is None
                and month_counts
                and all(month_counts.get(mm) is not None for mm, _ in MONTH_LABELS)
            ):
                self._global_facets_disk[months_key] = {
                    mm: int(month_counts[mm]) for mm, _ in MONTH_LABELS  # type: ignore[arg-type]
                }
                disk_updated = True
            if not has_date and cached_facets is None:
                facet_bundle = {
                    "etats": etat_counts,
                    "type_dau": type_counts,
                    "nature_projet": nature_counts,
                    "zone_op": zone_counts,
                    "destination_principale": dest_counts,
                }
                all_facet_vals = [v for d in facet_bundle.values() for v in d.values()]
                if etat_counts and all(v is not None for v in all_facet_vals):
                    self._global_facets_disk[facets_key] = {
                        k: {fk: int(fv) for fk, fv in d.items() if fv is not None}
                        for k, d in facet_bundle.items()
                    }
                    disk_updated = True
            if disk_updated:
                snapshot = dict(self._global_facets_disk)

        if snapshot is not None:
            await self._disk_cache.write_json(f"global_facets_{ACTIVE_MILLESIME}", snapshot)

    async def get_histograms_and_facets(self, params: ProjectSearchParams) -> HistogramsResponse:
        """Retourne les histogrammes verticaux (années, mois) et compteurs de facettes latérales."""
        month_target_year = params.years[0] if len(params.years) == 1 else YEAR_MAX
        cache_payload = params.model_dump(exclude={"page", "page_size", "sort_by"})
        cache_key = (
            "hist:"
            + hashlib.sha256(json.dumps(cache_payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]
        )

        async def _compute() -> HistogramsResponse:
            ds_results = await asyncio.gather(
                *[
                    self.compute_dataset_histograms(ds, params, month_target_year)
                    for ds in params.datasets
                ]
            )

            year_totals = {str(y): 0 for y in range(YEAR_MIN, YEAR_MAX + 1)}
            month_totals = {mm: 0 for mm, _ in MONTH_LABELS}
            etat_totals: dict[str, int | None] = {"2": None, "5": None, "6": None, "4": None}
            type_totals: dict[str, int | None] = {"PC": None, "DP": None, "PA": None, "PD": None}
            nature_totals: dict[str, int | None] = {str(c): None for c in range(1, 7)}
            zone_totals: dict[str, int | None] = {str(c): None for c in range(1, 5)}
            dest_totals: dict[str, int | None] = {}

            def _accum_opt(target: dict[str, int | None], source: dict[str, int | None]) -> None:
                for k, v in source.items():
                    if v is None:
                        target.setdefault(k, None)
                        continue
                    target[k] = (target.get(k) or 0) + v

            for res in ds_results:
                for k, v in res["years"].items():
                    if v is not None:
                        year_totals[k] = year_totals.get(k, 0) + v
                for k, v in res["months"].items():
                    if v is not None:
                        month_totals[k] = month_totals.get(k, 0) + v
                _accum_opt(etat_totals, res["etats"])
                _accum_opt(type_totals, res["type_dau"])
                _accum_opt(nature_totals, res["nature_projet"])
                _accum_opt(zone_totals, res["zone_op"])
                _accum_opt(dest_totals, res["destination_principale"])

            is_global_shape = is_unfiltered_except_date(params)
            has_date = has_date_filters(params)

            async def _dataset_total(ds: str, res: dict[str, Any]) -> int:
                if is_global_shape and not has_date:
                    etat_vals = list((res.get("etats") or {}).values())
                    if len(etat_vals) == 4 and all(v is not None for v in etat_vals):
                        return sum(int(v) for v in etat_vals if v is not None)
                comp = compile_dataset_query(self.registry, ds, params)
                if comp["date_buckets"]:
                    bucket_counts = await asyncio.gather(
                        *[
                            self.safe_count(
                                ds,
                                {**comp["dido_filters"], "DATE_REELLE_AUTORISATION": f"contains:{b}"},
                            )
                            for b in comp["date_buckets"]
                        ]
                    )
                    return sum(c or 0 for c in bucket_counts)
                return (await self.safe_count(ds, comp["dido_filters"])) or 0

            total_counts = await asyncio.gather(
                *[_dataset_total(ds, res) for ds, res in zip(params.datasets, ds_results)]
            )

            ref_ds = params.datasets[0]
            facets: list[FacetGroup] = [
                FacetGroup(
                    key="etats",
                    label="État d'avancement",
                    options=[
                        FacetOption(
                            value=code,
                            label=self.registry.translate_value(
                                ref_ds, DATASETS[ref_ds].etat_col, int(code)
                            )["display"],
                            count=etat_totals[code],
                        )
                        for code in ("2", "5", "6", "4")
                    ],
                )
            ]

            if any(DATASETS[ds].has_type_dau for ds in params.datasets):
                type_ds = next(ds for ds in params.datasets if DATASETS[ds].has_type_dau)
                facets.append(
                    FacetGroup(
                        key="type_dau",
                        label="Type d'autorisation",
                        options=[
                            FacetOption(
                                value=code,
                                label=self.registry.translate_value(type_ds, "TYPE_DAU", code)[
                                    "display"
                                ],
                                count=type_totals[code],
                            )
                            for code in ("PC", "DP", "PA", "PD")
                        ],
                    )
                )

            if any(
                "NATURE_PROJET_COMPLETEE" in self.registry.columns_by_dataset[ds]
                for ds in params.datasets
            ):
                nat_ds = next(
                    ds
                    for ds in params.datasets
                    if "NATURE_PROJET_COMPLETEE" in self.registry.columns_by_dataset[ds]
                )
                facets.append(
                    FacetGroup(
                        key="nature_projet",
                        label="Nature du projet",
                        options=[
                            FacetOption(
                                value=str(c),
                                label=self.registry.translate_value(
                                    nat_ds, "NATURE_PROJET_COMPLETEE", c
                                )["display"],
                                count=nature_totals[str(c)],
                            )
                            for c in range(1, 7)
                        ],
                    )
                )

            if len(params.datasets) == 1 and dest_totals:
                ds_only = params.datasets[0]
                col = self.registry.get_column(ds_only, "DESTINATION_PRINCIPALE")
                if col:
                    facets.append(
                        FacetGroup(
                            key="destination_principale",
                            label="Destination principale",
                            options=[
                                FacetOption(
                                    value=code,
                                    label=lbl,
                                    count=dest_totals.get(code),
                                )
                                for code, lbl in col.code_labels.items()
                            ],
                        )
                    )

            facets.append(
                FacetGroup(
                    key="zone_op",
                    label="Zone opératoire",
                    options=[
                        FacetOption(
                            value=str(c),
                            label=self.registry.translate_value(ref_ds, "ZONE_OP", c)["display"],
                            count=zone_totals[str(c)],
                        )
                        for c in range(1, 5)
                    ],
                )
            )

            return HistogramsResponse(
                datasets=list(params.datasets),
                total=sum(total_counts),
                years=[
                    BarBucket(key=str(y), label=str(y), count=year_totals[str(y)])
                    for y in range(YEAR_MIN, YEAR_MAX + 1)
                ],
                month_target_year=month_target_year,
                months=[
                    BarBucket(key=mm, label=lbl, count=month_totals[mm])
                    for mm, lbl in MONTH_LABELS
                ],
                facets=facets,
            )

        return await self._hist_cache.get_or_set(cache_key, FACET_CACHE_TTL_SECONDS, _compute)
