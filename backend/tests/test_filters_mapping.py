"""Tests unitaires hors-ligne du compilateur de filtres DiDo (limites Phase 0)."""

import json
import re
from pathlib import Path

import pytest

from app.clients.sdes_client import SDESClient
from app.core.cache import DiskCache
from app.core.config import ACTIVE_MILLESIME
from app.core.exceptions import SDESValidationError
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.filters import AdvancedColumnFilter, ProjectSearchParams, parse_search_params_from_query
from app.services.detail_service import DetailService
from app.services.search_service import SearchService


def _service() -> SearchService:
    return SearchService(client=SDESClient(), registry=DictionaryRegistry())


def test_boolean_filter_uses_in_never_eq():
    svc = _service()
    params = ProjectSearchParams(datasets=["logements"], rec_archi=True)
    compiled = svc._compile_dataset_query("logements", params)
    assert compiled["dido_filters"]["REC_ARCHI"] == "in:true"


def test_single_year_and_month_compile_to_contains():
    svc = _service()
    p1 = ProjectSearchParams(datasets=["locaux"], years=[2025])
    c1 = svc._compile_dataset_query("locaux", p1)
    assert c1["dido_filters"]["DATE_REELLE_AUTORISATION"] == "contains:2025-"

    p2 = ProjectSearchParams(datasets=["locaux"], years=[2025], months=["06"])
    c2 = svc._compile_dataset_query("locaux", p2)
    assert c2["dido_filters"]["DATE_REELLE_AUTORISATION"] == "contains:2025-06-"


def test_dual_date_range_never_emits_two_dido_params_and_warns():
    svc = _service()
    params = ProjectSearchParams(datasets=["locaux"], date_from="2025-02-10", date_to="2025-08-20")
    compiled = svc._compile_dataset_query("locaux", params)
    assert compiled["dido_filters"]["DATE_REELLE_AUTORISATION"] == "gte:2025-02-10"
    assert compiled["needs_bounded_scan"] is True
    assert len(compiled["post_predicates"]) == 1
    assert compiled["warnings"]


def test_amenager_and_demolir_handle_string_terrain_and_unique_id_cols():
    svc = _service()
    params = ProjectSearchParams(
        datasets=["amenager", "demolir"],
        q="07512023V0007",
        etats=[2, 6],
        min_terrain=500,
    )
    c_am = svc._compile_dataset_query("amenager", params)
    assert c_am["dido_filters"]["NUM_PA"] == "eq:07512023V0007"
    assert c_am["dido_filters"]["ETAT_PA"] == "in:2,6"
    # SUPERFICIE_TERRAIN est string dans amenager -> pas de gte envoyé à DiDo
    assert "SUPERFICIE_TERRAIN" not in c_am["dido_filters"]
    assert c_am["needs_bounded_scan"] is True

    c_dem = svc._compile_dataset_query("demolir", params)
    assert c_dem["dido_filters"]["NUM_PD"] == "eq:07512023V0007"
    assert c_dem["dido_filters"]["ETAT_PD"] == "in:2,6"
    assert "SUPERFICIE_TERRAIN" not in c_dem["dido_filters"]


def test_parse_query_params_all_datasets():
    p = parse_search_params_from_query(datasets="all", dep_codes="75,92", page_size=50)
    assert p.datasets == ["logements", "locaux", "amenager", "demolir"]
    assert p.dep_codes == ["75", "92"]
    assert p.page_size == 50


class _FakeHistogramClient:
    """Faux client DiDo déterministe pour tester le cache disque des histogrammes hors ligne."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def fetch_count(self, dataset: str, filters: dict[str, str], millesime: str = ACTIVE_MILLESIME) -> int:
        self.calls.append((dataset, dict(filters)))
        date_f = filters.get("DATE_REELLE_AUTORISATION", "")
        is_march_2025 = date_f == "contains:2025-03-"

        if not filters:
            return 500_000
        if "ETAT_DAU" in filters:
            code = filters["ETAT_DAU"].removeprefix("eq:")
            if is_march_2025:
                return {"2": 700, "5": 800, "6": 900, "4": 100}[code]
            return {"2": 120_000, "5": 130_000, "6": 200_000, "4": 50_000}[code]
        if any(k in filters for k in ("TYPE_DAU", "NATURE_PROJET_COMPLETEE", "ZONE_OP", "DESTINATION_PRINCIPALE")):
            return 42 if is_march_2025 else 1_000
        if re.fullmatch(r"contains:\d{4}-", date_f):
            return 30_000 if date_f == "contains:2025-" else 10_000
        if date_f == "contains:2025-03-":
            return 2_500
        if re.fullmatch(r"contains:\d{4}-\d{2}-", date_f):
            return 1_000
        return 0


async def test_histogram_disk_cache_separates_date_filtered_facets(tmp_path: Path):
    fake_client = _FakeHistogramClient()
    svc = SearchService(client=fake_client, registry=DictionaryRegistry())  # type: ignore[arg-type]
    svc._disk_cache = DiskCache(tmp_path)
    svc._global_facets_disk = {}

    # 1. Appel global sans filtre : remplit years, months:2026 et facets:all
    res1 = await svc.get_histograms_and_facets(ProjectSearchParams(datasets=["logements"]))
    assert res1.total == 500_000
    assert "logements:years" in svc._global_facets_disk
    assert "logements:months:2026" in svc._global_facets_disk
    assert "logements:facets:all" in svc._global_facets_disk
    assert next(f for f in res1.facets if f.key == "etats").options[0].count == 120_000

    disk_file = tmp_path / f"global_facets_{ACTIVE_MILLESIME}.json"
    assert disk_file.exists()

    # 2. Second appel filtré par date (years=[2025], months=["03"])
    fake_client.calls.clear()
    res2 = await svc.get_histograms_and_facets(
        ProjectSearchParams(datasets=["logements"], years=[2025], months=["03"])
    )

    # Les 14 années doivent être réutilisées depuis le cache sans aucun appel DiDo contains:YYYY-
    bare_year_calls = [
        flt for _ds, flt in fake_client.calls
        if re.fullmatch(r"contains:\d{4}-", flt.get("DATE_REELLE_AUTORISATION", ""))
    ]
    assert bare_year_calls == []
    assert next(b for b in res2.years if b.key == "2025").count == 30_000

    # Les facettes doivent refléter 2025-03 (700) et NE PAS polluer facets:all (120 000)
    assert res2.total == 2_500
    assert next(f for f in res2.facets if f.key == "etats").options[0].count == 700
    assert "logements:months:2025" in svc._global_facets_disk

    disk_data = json.loads(disk_file.read_text(encoding="utf-8"))
    assert disk_data["logements:facets:all"]["etats"]["2"] == 120_000
    assert disk_data["logements:months:2025"]["03"] == 2_500


def test_siren_with_spaces_and_enriched_summary_normalization():
    svc = _service()
    compiled = svc._compile_dataset_query("locaux", ProjectSearchParams(datasets=["locaux"], q="842 123 456"))
    assert compiled["dido_filters"]["SIREN_DEM"] == "eq:842123456"

    summary = svc.normalize_row(
        "locaux",
        {
            "NUM_DAU": "07510126V0001",
            "ETAT_DAU": 2,
            "TYPE_DAU": "PC",
            "DENOM_DEM": "SCI EXEMPLE",
            "SIREN_DEM": "842123456 ",
            "SIRET_DEM": "84212345600017",
            "CJ_DEM": 6540,
            "APE_DEM": "68.20B",
            "CODPOST_DEM": "75008",
            "LOCALITE_DEM": "PARIS",
            "SEC_CADASTRE1": "AB",
            "NUM_CADASTRE1": "0123",
            "REC_ARCHI": True,
            "SURF_LOC_CREEE": 450,
            "SURF_LOC_DEMOLIE": 120,
        },
    )
    assert summary.applicant_siren == "842123456"
    assert summary.applicant_siret == "84212345600017"
    assert summary.applicant_cj == "6540"
    assert summary.applicant_postal_code == "75008"
    assert summary.applicant_localite == "PARIS"
    assert summary.cadastre_parcel_1 == "AB 0123"
    assert summary.rec_archi is True
    assert summary.surface_demolie == 120.0
    assert summary.is_anonymized_applicant is False


def test_location_map_precision_and_agent_markdown_siren_without_siret():
    reg = DictionaryRegistry()
    client = SDESClient()
    search_svc = SearchService(client=client, registry=reg)
    detail_svc = DetailService(client=client, registry=reg, search_service=search_svc)

    raw_row = {
        "NUM_DAU": "06912326V0002",
        "ETAT_DAU": 2,
        "TYPE_DAU": "PC",
        "COMM": "69123",
        "ADR_NUM_TER": "10",
        "ADR_LIBVOIE_TER": "RUE DE LA REPUBLIQUE",
        "ADR_CODPOST_TER": "69002",
        "ADR_LOCALITE_TER": "LYON",
        "DEP_CODE": "69",
        "DEP_LIBELLE": "Rhône",
        "DENOM_DEM": "FONCIERE DU RHONE",
        "SIREN_DEM": "842123456",
        "SIRET_DEM": None,
        "REC_ARCHI": True,
    }
    summary = search_svc.normalize_row("locaux", raw_row)
    summary.commune_name = "Lyon"
    parcels = [{"index": "1", "section": "AB", "numero": "0123"}]

    map_addr = detail_svc._build_location_map(summary, parcels)
    assert map_addr["available"] is True
    assert map_addr["precision"] == "address"
    assert map_addr["zoom"] == 17
    assert "output=embed" in map_addr["embed_url_roadmap"]
    assert "&t=k&" in map_addr["embed_url_satellite"]
    assert "&t=h&" in map_addr["embed_url_hybrid"]
    assert map_addr["parcel_preview"] == "AB 0123"

    summary_comm = summary.model_copy(update={"address_line": None})
    map_comm = detail_svc._build_location_map(summary_comm, [])
    assert map_comm["available"] is True
    assert map_comm["precision"] == "commune"
    assert map_comm["zoom"] == 13

    applicant = detail_svc._build_applicant_card("locaux", raw_row, summary)
    md = detail_svc._build_agent_markdown(
        "locaux",
        summary,
        [{"label": "Surface", "value": "500 m²", "sublabel": "Commerces"}],
        ["Synthèse test"],
        [{"label": "Autorisation", "date": "01/05/2026", "meta": "ok", "done": True}],
        applicant,
        parcels,
        [],
        {"rid": "rid-test", "catalogue_url": "https://cat", "api_query_url": "https://api"},
        None,
        map_addr,
    )
    assert 'applicant_siren: "842123456"' in md
    assert "**SIREN** : `842123456`" in md
    assert "annuaire-entreprises.data.gouv.fr/entreprise/842123456" in md
    assert "Localisation Google Maps" in md


def test_p0_adv_range_predicates_no_unbound_or_late_binding_and_string_cols():
    svc = _service()
    params = ProjectSearchParams(
        datasets=["logements"],
        adv={
            "SURF_HAB_CREEE": AdvancedColumnFilter(op="range", min="100", max="300"),
            "DR_DEPOT": AdvancedColumnFilter(op="range", min="2025-01-01", max="2025-06-30"),
        },
    )
    compiled = svc._compile_dataset_query("logements", params)
    assert compiled["dido_filters"]["SURF_HAB_CREEE"] == "gte:100"
    assert compiled["dido_filters"]["DR_DEPOT"] == "gte:2025-01-01"
    assert compiled["needs_bounded_scan"] is True
    assert len(compiled["post_predicates"]) == 2

    preds = compiled["post_predicates"]
    row_ok = {"SURF_HAB_CREEE": 200, "DR_DEPOT": "2025-03-15"}
    row_bad_surf = {"SURF_HAB_CREEE": 450, "DR_DEPOT": "2025-03-15"}
    row_bad_date = {"SURF_HAB_CREEE": 200, "DR_DEPOT": "2025-09-01"}
    assert all(p(row_ok) for p in preds)
    assert not all(p(row_bad_surf) for p in preds)
    assert not all(p(row_bad_date) for p in preds)

    # Borne numérique invalide doit lever SDESValidationError
    bad_params = ProjectSearchParams(
        datasets=["logements"],
        adv={"SURF_HAB_CREEE": AdvancedColumnFilter(op="range", min="pas-un-nombre")},
    )
    with pytest.raises(SDESValidationError):
        svc._compile_dataset_query("logements", bad_params)

    # SUPERFICIE_TERRAIN dans amenager (sans gte DiDo) ne doit PAS être ignorée
    am_params = ProjectSearchParams(
        datasets=["amenager"],
        adv={"SUPERFICIE_TERRAIN": AdvancedColumnFilter(op="range", min="500", max="2000")},
    )
    c_am = svc._compile_dataset_query("amenager", am_params)
    assert c_am["needs_bounded_scan"] is True
    assert len(c_am["post_predicates"]) == 2
    assert all(p({"SUPERFICIE_TERRAIN": "1200"}) for p in c_am["post_predicates"])
    assert not all(p({"SUPERFICIE_TERRAIN": "2500"}) for p in c_am["post_predicates"])


def test_p0_spaceless_siren_siret_auto_routing_and_desc_sort_keys():
    svc = _service()
    # SIREN 9 chiffres sans espaces -> SIREN_DEM (jamais NUM_DAU)
    c_siren = svc._compile_dataset_query("locaux", ProjectSearchParams(datasets=["locaux"], q="540090867"))
    assert c_siren["dido_filters"] == {"SIREN_DEM": "eq:540090867"}

    # SIRET 14 chiffres sans espaces -> SIRET_DEM (jamais NUM_DAU)
    c_siret = svc._compile_dataset_query("locaux", ProjectSearchParams(datasets=["locaux"], q="84212345600017"))
    assert c_siret["dido_filters"] == {"SIRET_DEM": "eq:84212345600017"}

    # Vrai N° DAU 13 caractères avec lettre -> NUM_DAU
    c_dau = svc._compile_dataset_query("logements", ProjectSearchParams(datasets=["logements"], q="07510112V0009"))
    assert c_dau["dido_filters"] == {"NUM_DAU": "eq:07510112V0009"}

    # Tris descendants -commune, -permit_id, -etat
    p = parse_search_params_from_query(datasets="logements", sort_by="-permit_id")
    assert p.sort_by == "-permit_id"
    assert svc._map_order_by("logements", "-permit_id") == "-NUM_DAU"
    assert svc._map_order_by("logements", "-commune") == "-ADR_LOCALITE_TER"
    assert svc._map_order_by("amenager", "-etat") == "-ETAT_PA"

    # Tri Python descendant avec chaînes préfixes ("PARIS", "PARIS 1ER")
    s1 = svc.normalize_row("logements", {"NUM_DAU": "07500126V0001", "ETAT_DAU": 2, "ADR_LOCALITE_TER": "PARIS"})
    s2 = svc.normalize_row("logements", {"NUM_DAU": "07500126V0002", "ETAT_DAU": 2, "ADR_LOCALITE_TER": "PARIS 1ER"})
    ordered = sorted([s1, s2], key=lambda s: svc._sort_key(s, "-commune"))
    assert [x.localite for x in ordered] == ["PARIS 1ER", "PARIS"]


def test_p0_validation_rejects_invalid_dates_and_inverted_bounds():
    with pytest.raises(SDESValidationError):
        parse_search_params_from_query(date_from="2025-02-31")
    with pytest.raises(SDESValidationError):
        parse_search_params_from_query(date_from="2025-10-01", date_to="2025-01-01")
    with pytest.raises(SDESValidationError):
        parse_search_params_from_query(min_logements=20, max_logements=5)
    with pytest.raises(SDESValidationError):
        parse_search_params_from_query(adv="[1, 2]")


async def test_p0_bounded_scan_reads_all_pages_when_sort_differs_and_multibucket_facets(tmp_path: Path):
    class _ScanFakeClient:
        async def fetch_count(self, dataset: str, filters: dict[str, str], millesime: str = ACTIVE_MILLESIME) -> int:
            if filters.get("DATE_REELLE_AUTORISATION", "").startswith("contains:2024-"):
                return 30
            if filters.get("DATE_REELLE_AUTORISATION", "").startswith("contains:2025-"):
                return 40
            return 120

        async def fetch_page(
            self,
            dataset: str,
            filters: dict[str, str],
            page: int = 1,
            page_size: int = 20,
            order_by: str | None = None,
            columns: list[str] | None = None,
            millesime: str = ACTIVE_MILLESIME,
        ) -> list[dict]:
            # Page 1 contient des dates plus anciennes, page 2 la date plus récente (scan ascendant vs tri desc)
            if page == 1:
                return [{"NUM_DAU": f"07510125V{i:04d}", "ETAT_DAU": 2, "DATE_REELLE_AUTORISATION": f"2025-02-{10 + (i % 10):02d}"} for i in range(100)]
            if page == 2:
                return [{"NUM_DAU": "07510125V9999", "ETAT_DAU": 2, "DATE_REELLE_AUTORISATION": "2025-06-15"}]
            return []

    svc = SearchService(client=_ScanFakeClient(), registry=DictionaryRegistry())  # type: ignore[arg-type]
    svc._disk_cache = DiskCache(tmp_path)
    svc._global_facets_disk = {}

    # Double borne de dates (scan ascendant) mais sort_by="-auth_date" : doit lire la page 2!
    res = await svc.search(
        ProjectSearchParams(
            datasets=["logements"],
            date_from="2025-02-01",
            date_to="2025-06-30",
            sort_by="-auth_date",
            page=1,
            page_size=10,
        )
    )
    assert res.items[0].permit_id == "07510125V9999"

    # Multi-années (2024 + 2025) : les facettes doivent agréger les buckets et préserver None en cas de dépassement du cap
    hres = await svc.get_histograms_and_facets(
        ProjectSearchParams(datasets=["locaux"], years=[2020, 2021, 2022, 2023, 2024])
    )
    # 5 buckets * 8 destinations = 40 > 24 -> destination_principale doit rester None (jamais 0)
    dest_grp = next(f for f in hres.facets if f.key == "destination_principale")
    assert all(opt.count is None for opt in dest_grp.options)


async def test_p0_detail_service_resilient_cog_and_yaml_frontmatter_escaping():
    class _FlakyDetailClient(SDESClient):
        async def fetch_page(self, *args, **kwargs):
            return [
                {
                    "NUM_DAU": "07512026V0123",
                    "ETAT_DAU": 2,
                    "TYPE_DAU": "PC",
                    "COMM": "75056",
                    "SIRET_DEM": "84212345600017",
                    "DENOM_DEM": 'SOCIETE "TEST"\nLIGNE2',
                    "REC_ARCHI": True,
                }
            ]

        async def fetch_count(self, *args, **kwargs):
            raise RuntimeError("Transient sibling count error")

        async def resolve_commune(self, comm_code: str):
            raise RuntimeError("Transient COG error")

    reg = DictionaryRegistry()
    fake = _FlakyDetailClient()
    search_svc = SearchService(client=fake, registry=reg)
    detail_svc = DetailService(client=fake, registry=reg, search_service=search_svc)

    detail = await detail_svc.get_project_detail("logements", "07512026V0123")
    assert detail.applicant["siren"] == "842123456"
    assert detail.mixed_permit_sibling is None
    assert 'applicant_name: "SOCIETE \\"TEST\\"\\nLIGNE2"' in detail.agent_markdown
    assert 'applicant_siren: "842123456"' in detail.agent_markdown
