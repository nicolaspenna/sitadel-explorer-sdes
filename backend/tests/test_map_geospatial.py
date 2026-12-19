"""Tests unitaires et API hors-ligne pour l'onglet Carte (MVT, R-Tree, cadastre, /api/map/*)."""

import gzip
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.clients.geo_client import GeoClient
from app.clients.sdes_client import SDESClient
from app.dictionaries.loader import DictionaryRegistry
from app.main import app
from app.schemas.filters import ProjectSearchParams
from app.schemas.project import ProjectSummary
from app.services.map_geo_store import MapGeoStore
from app.services.map_service import MapService
from app.services.mvt_encoder import (
    encode_points_mvt,
    lonlat_to_tile_px,
    tile_xyz_to_bbox,
)
from app.services.parcel_geocoder import (
    build_parcel_id,
    extract_parcel_lookup_key,
    format_ban_address,
    geocode_records_hybrid,
    normalize_parcel_number,
    normalize_section,
)


def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _decode_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    pos = 0
    out: list[tuple[int, int, Any]] = []
    while pos < len(buf):
        key, pos = _decode_varint(buf, pos)
        field_num = key >> 3
        wire_type = key & 0x07
        if wire_type == 0:
            v, pos = _decode_varint(buf, pos)
            out.append((field_num, wire_type, v))
        elif wire_type == 1:
            out.append((field_num, wire_type, buf[pos : pos + 8]))
            pos += 8
        elif wire_type == 2:
            ln, pos = _decode_varint(buf, pos)
            out.append((field_num, wire_type, buf[pos : pos + ln]))
            pos += ln
        else:
            raise AssertionError(f"Unexpected wire type {wire_type}")
    return out


class _FakeGeoClient(GeoClient):
    """Client géomatique simulé sans aucun appel réseau."""

    def __init__(self, cadastre_by_comm: dict[str, list[dict[str, Any]]] | None = None) -> None:
        super().__init__()
        self._cadastre_by_comm = cadastre_by_comm or {}

    async def fetch_commune_centroids(self, force_refresh: bool = False) -> dict[str, dict[str, Any]]:
        return {
            "69382": {"lon": 4.832, "lat": 45.752, "nom": "Lyon 2e Arrondissement", "dep": "69", "reg": "84"},
            "69123": {"lon": 4.8357, "lat": 45.7640, "nom": "Lyon", "dep": "69", "reg": "84"},
            "75116": {"lon": 2.276, "lat": 48.863, "nom": "Paris 16e Arrondissement", "dep": "75", "reg": "11"},
        }

    async def batch_geocode_addresses(
        self, items: list[dict[str, str]], chunk_size: int = 2000
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for it in items:
            if "BELLECOUR" in (it.get("addr") or "").upper():
                out[it["key"]] = {
                    "lon": 4.8322,
                    "lat": 45.7578,
                    "score": 0.94,
                    "result_type": "housenumber",
                    "label": it["addr"],
                }
        return out

    async def fetch_commune_cadastre_parcels(self, comm_code: str) -> list[dict[str, Any]]:
        return list(self._cadastre_by_comm.get(comm_code, []))

    async def lookup_parcel_geopf(self, parcel_id: str) -> dict[str, Any] | None:
        if parcel_id == "69382000AK0096":
            return {"lon": 4.8321, "lat": 45.7579, "parcel_id": parcel_id, "label": "Lyon 2e"}
        return None

    async def search_address_ban(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        if "bellecour" in query.lower():
            return [
                {
                    "label": "7 Place Bellecour 69002 Lyon",
                    "lon": 4.8321,
                    "lat": 45.7579,
                    "citycode": "69382",
                    "postcode": "69002",
                    "type": "housenumber",
                    "score": 0.95,
                }
            ]
        return []


def _sample_record(
    *,
    dataset: str,
    permit_id: str,
    lon: float,
    lat: float,
    parcel_id: str | None = None,
    geo_precision: str = "parcel",
    dep_code: str = "69",
    comm_code: str = "69382",
    auth_date: str = "2026-09-14",
    etat_code: int = 2,
    siren: str | None = "552081317",
    denom: str | None = "SCCV BELLECOUR",
    nb_lgt: int | None = 10,
    surface: float | None = 720.0,
) -> dict[str, Any]:
    summary = ProjectSummary(
        dataset=dataset,
        dataset_label="Logements" if dataset == "logements" else "Locaux",
        accent_color="#2563eb" if dataset == "logements" else "#0f766e",
        permit_id=permit_id,
        permit_type="PC",
        etat_code=etat_code,
        etat_label="Autorisé" if etat_code == 2 else "Commencé",
        auth_date=auth_date,
        dep_code=dep_code,
        dep_label="Rhône" if dep_code == "69" else "Paris",
        comm_code=comm_code,
        localite="LYON 2E" if dep_code == "69" else "PARIS 16",
        postal_code="69002" if dep_code == "69" else "75016",
        address_line="7 PLACE BELLECOUR" if dep_code == "69" else "18 RUE DE LA POMPE",
        applicant_name=denom,
        applicant_siren=siren,
        applicant_siret=f"{siren}00019" if siren else None,
        is_anonymized_applicant=not bool(siren or denom),
        nature_code=1,
        nature_label="Nouvelle construction",
        nb_logements=nb_lgt,
        surface_principale=surface,
        surface_principale_label="Surface",
    )
    return {
        "dataset": dataset,
        "permit_id": permit_id,
        "lon": lon,
        "lat": lat,
        "geo_precision": geo_precision,
        "geo_confidence": 1.0 if geo_precision == "parcel" else 0.4,
        "parcel_id": parcel_id,
        "section_id": parcel_id[:10] if parcel_id else None,
        "reg_code": "84" if dep_code == "69" else "11",
        "dep_code": dep_code,
        "comm_code": comm_code,
        "postal_code": summary.postal_code,
        "localite": summary.localite,
        "permit_type": "PC",
        "etat_code": etat_code,
        "etat_label": summary.etat_label,
        "auth_date": auth_date,
        "auth_year": int(auth_date[:4]),
        "auth_month": auth_date[5:7],
        "doc_date": None,
        "daact_date": None,
        "depot_date": None,
        "nature_code": 1,
        "destination_code": 1,
        "zone_op_code": None,
        "rec_archi": 1,
        "agrivoltaique": None,
        "applicant_name": denom,
        "applicant_siren": siren,
        "applicant_siret": summary.applicant_siret,
        "is_company": 1 if (siren or denom) else 0,
        "nb_logements": nb_lgt,
        "surface_principale": surface,
        "superficie_terrain": 1100.0,
        "address_line": summary.address_line,
        "summary_json": summary.model_dump_json(),
    }


def test_parcel_id_normalization_and_ban_formatting() -> None:
    assert normalize_section("F") == ("000", "0F")
    assert normalize_section("0B") == ("000", "0B")
    assert normalize_section("BN") == ("000", "BN")
    assert normalize_section("123AB") == ("123", "AB")
    assert normalize_section(None) is None

    assert normalize_parcel_number("5") == "0005"
    assert normalize_parcel_number(1319) == "1319"
    assert normalize_parcel_number("0000") is None

    assert build_parcel_id("01034", "BN", "5") == "01034000BN0005"
    assert extract_parcel_lookup_key("02498", "F", 1637) == (
        "024980000F1637",
        "02498",
        "F",
        "1637",
    )
    assert (
        format_ban_address({"ADR_NUM_TER": "0093", "ADR_LIBVOIE_TER": "ROUTE DE MESSIMY"})
        == "93 ROUTE DE MESSIMY"
    )
    assert format_ban_address({"ADR_LIEUDIT_TER": "LA FULY"}) == "LA FULY"


def test_mvt_encoder_valid_protobuf_points() -> None:
    assert encode_points_mvt("permits", [], 6, 32, 22) == b""

    # Tuile z=14 contenant Place Bellecour (4.8321, 45.7579) : x=8411, y=5844
    px, py = lonlat_to_tile_px(4.8321, 45.7579, 14, 8411, 5844)
    assert 0 <= px <= 4096 and 0 <= py <= 4096

    bbox = tile_xyz_to_bbox(14, 8411, 5844)
    assert bbox[0] < 4.8321 < bbox[2] and bbox[1] < 45.7579 < bbox[3]

    payload = encode_points_mvt(
        "permits",
        [
            {
                "id": 42,
                "lon": 4.8321,
                "lat": 45.7579,
                "props": {
                    "dataset": "logements",
                    "permit_id": "0693822600001",
                    "etat_code": 2,
                    "cnt": 1,
                },
            }
        ],
        14,
        8411,
        5844,
    )
    tile_fields = _decode_fields(payload)
    assert len(tile_fields) == 1 and tile_fields[0][0] == 3
    layer_fields = _decode_fields(tile_fields[0][2])
    layer_map = {}
    keys = []
    features = []
    for fnum, _, fval in layer_fields:
        if fnum == 1:
            layer_map["name"] = fval.decode("utf-8")
        elif fnum == 3:
            keys.append(fval.decode("utf-8"))
        elif fnum == 2:
            features.append(_decode_fields(fval))
        else:
            layer_map[fnum] = fval
    assert layer_map["name"] == "permits"
    assert layer_map[15] == 2  # version
    assert layer_map[5] == 4096  # extent
    assert set(keys) >= {"dataset", "permit_id", "etat_code", "cnt"}
    assert len(features) == 1
    feat_dict = {fnum: val for fnum, _, val in features[0]}
    assert feat_dict[1] == 42  # id
    assert feat_dict[3] == 1  # POINT
    geom_packed = feat_dict[4]
    cmd, p0 = _decode_varint(geom_packed, 0)
    gx, p1 = _decode_varint(geom_packed, p0)
    gy, _ = _decode_varint(geom_packed, p1)
    assert cmd == 9
    assert gx == ((px << 1) ^ (px >> 31))
    assert gy == ((py << 1) ^ (py >> 31))


@pytest.mark.asyncio
async def test_map_geo_store_rtree_filters_sampling_and_cadastre_upgrade(tmp_path: Path) -> None:
    store = MapGeoStore(tmp_path / "map_test.db")
    records = [
        _sample_record(
            dataset="logements",
            permit_id="0693822600001",
            lon=4.8320,
            lat=45.7520,
            parcel_id="69382000AK0096",
            geo_precision="commune",
            siren="552081317",
            denom="SCCV BELLECOUR",
            nb_lgt=20,
            surface=1400.0,
        ),
        _sample_record(
            dataset="locaux",
            permit_id="0693822600001",
            lon=4.8320,
            lat=45.7520,
            parcel_id="69382000AK0096",
            geo_precision="commune",
            siren="552081317",
            denom="SCCV BELLECOUR",
            nb_lgt=None,
            surface=450.0,
        ),
        _sample_record(
            dataset="amenager",
            permit_id="0751162500099",
            lon=2.276,
            lat=48.863,
            parcel_id=None,
            geo_precision="commune",
            dep_code="75",
            comm_code="75116",
            auth_date="2025-04-10",
            etat_code=5,
            siren=None,
            denom=None,
            nb_lgt=None,
            surface=800.0,
        ),
    ]
    inserted = await store.upsert_permits(
        records, scope_key="test:1", scope_label="Test Jeu"
    )
    assert inserted == 3

    # Tuiles z=6 : bucket spatial, Lyon groupé -> cnt=2
    all_params = ProjectSearchParams(datasets=["logements", "locaux", "amenager", "demolir"])
    bbox_fr = tile_xyz_to_bbox(6, 32, 22)
    z6_pts = await store.query_tile_points(6, 32, 22, bbox_fr, all_params)
    lyon_pts = [p for p in z6_pts if p["props"]["dep_code"] == "69"]
    assert len(lyon_pts) == 1
    assert lyon_pts[0]["props"]["cnt"] == 2

    # Upgrade cadastre sur 69382 -> recalage précis des 2 permis vers le centroïde parcelle
    upgraded = await store.upgrade_commune_with_cadastre(
        "69382",
        [
            {
                "parcel_id": "69382000AK0096",
                "comm_code": "69382",
                "sec_norm": "AK",
                "num_norm": "0096",
                "lon": 4.83215,
                "lat": 45.75795,
            }
        ],
    )
    assert upgraded == 2

    # Inspection respectant le filtre actif (`datasets=['logements']` vs all)
    insp_log = await store.query_inspect(
        ProjectSearchParams(datasets=["logements"]),
        parcel_id="69382000AK0096",
    )
    assert len(insp_log) == 1
    assert insp_log[0]["dataset"] == "logements"
    assert insp_log[0]["geo_precision"] == "parcel"
    assert insp_log[0]["lon"] == pytest.approx(4.83215)

    insp_all_b2b = await store.query_inspect(
        all_params,
        companies_only=True,
        lon=4.83215,
        lat=45.75795,
        radius_m=30.0,
    )
    assert len(insp_all_b2b) == 2

    # Choroplèthe & Stats filtrées
    choro = await store.query_choropleth("departement", all_params)
    assert choro["items"]["69"]["count"] == 2
    assert choro["items"]["75"]["count"] == 1

    stats_2026 = await store.query_stats(
        ProjectSearchParams(datasets=["logements", "locaux", "amenager"], years=[2026])
    )
    assert stats_2026["total"] == 2
    assert stats_2026["sum_logements"] == 20
    assert stats_2026["by_precision"]["parcel"] == 2

    stats_lyon = await store.query_stats(all_params, level="commune", code="69123")
    assert stats_lyon["total"] == 2
    stats_paris = await store.query_stats(all_params, level="commune", code="75056")
    assert stats_paris["total"] == 1


@pytest.mark.asyncio
async def test_hybrid_geocoding_cascade(tmp_path: Path) -> None:
    store = MapGeoStore(tmp_path / "hybrid.db")
    geo = _FakeGeoClient(
        cadastre_by_comm={
            "69382": [
                {
                    "parcel_id": "69382000AK0096",
                    "comm_code": "69382",
                    "sec_norm": "AK",
                    "num_norm": "0096",
                    "lon": 4.8321,
                    "lat": 45.7579,
                }
            ]
        }
    )
    s1 = ProjectSummary(
        dataset="logements",
        dataset_label="Logements",
        accent_color="#2563eb",
        permit_id="P_PARCEL",
        comm_code="69382",
        dep_code="69",
        etat_code=2,
        etat_label="Autorisé",
    )
    s2 = ProjectSummary(
        dataset="locaux",
        dataset_label="Locaux",
        accent_color="#0f766e",
        permit_id="P_ADDR",
        comm_code="69382",
        dep_code="69",
        etat_code=2,
        etat_label="Autorisé",
    )
    s3 = ProjectSummary(
        dataset="demolir",
        dataset_label="Démolition",
        accent_color="#be123c",
        permit_id="P_COMM",
        comm_code="75116",
        dep_code="75",
        etat_code=2,
        etat_label="Autorisé",
    )
    rows = [
        ("logements", {"COMM": "69382", "SEC_CADASTRE1": "AK", "NUM_CADASTRE1": "96"}, s1),
        ("locaux", {"COMM": "69382", "ADR_NUM_TER": "7", "ADR_LIBVOIE_TER": "PL BELLECOUR"}, s2),
        ("demolir", {"COMM": "75116"}, s3),
    ]
    out = await geocode_records_hybrid(geo, store, rows, use_cadastre_communes=True)
    by_pid = {r["permit_id"]: r for r in out}
    assert by_pid["P_PARCEL"]["geo_precision"] == "parcel"
    assert by_pid["P_PARCEL"]["lon"] == pytest.approx(4.8321)
    assert by_pid["P_ADDR"]["geo_precision"] == "address"
    assert by_pid["P_COMM"]["geo_precision"] == "commune"
    assert by_pid["P_COMM"]["lon"] == pytest.approx(2.276)


def test_map_routes_end_to_end_isolated_store(tmp_path: Path) -> None:
    registry = DictionaryRegistry()
    store = MapGeoStore(tmp_path / "api_map.db")
    geo = _FakeGeoClient(
        cadastre_by_comm={
            "69382": [
                {
                    "parcel_id": "69382000AK0096",
                    "comm_code": "69382",
                    "sec_norm": "AK",
                    "num_norm": "0096",
                    "lon": 4.8321,
                    "lat": 45.7579,
                }
            ]
        }
    )
    service = MapService(
        client=SDESClient(),
        registry=registry,
        geo_client=geo,
        store=store,
    )

    with TestClient(app) as client:
        orig_store = app.state.map_store
        orig_svc = app.state.map_service
        app.state.map_store = store
        app.state.map_service = service
        try:
            import asyncio

            asyncio.run(
                store.upsert_permits(
                    [
                        _sample_record(
                            dataset="logements",
                            permit_id="0693822600001",
                            lon=4.8321,
                            lat=45.7579,
                            parcel_id="69382000AK0096",
                            geo_precision="parcel",
                        ),
                        _sample_record(
                            dataset="locaux",
                            permit_id="0693822600002",
                            lon=4.8321,
                            lat=45.7579,
                            parcel_id="69382000AK0096",
                            geo_precision="parcel",
                        ),
                    ]
                )
            )

            page_resp = client.get("/carte")
            assert page_resp.status_code == 200
            assert "no-cache" in page_resp.headers.get("cache-control", "").lower()
            assert "?v=" not in page_resp.text

            st_resp = client.get("/api/map/status")
            assert st_resp.status_code == 200
            assert st_resp.json()["total"] == 2

            # Tuile couvrant Lyon au zoom 14
            tile_resp = client.get("/api/map/tiles/14/8411/5844.pbf?datasets=all")
            assert tile_resp.status_code == 200
            assert tile_resp.headers["content-type"] == "application/vnd.mapbox-vector-tile"
            assert len(tile_resp.content) > 10

            oob_resp = client.get("/api/map/tiles/4/999/999.pbf?datasets=all")
            assert oob_resp.status_code == 200
            assert oob_resp.content == b""

            ch_resp = client.get("/api/map/choropleth?level=departement&datasets=all")
            assert ch_resp.status_code == 200
            assert ch_resp.json()["items"]["69"]["count"] == 2

            stats_resp = client.get("/api/map/stats?datasets=logements")
            assert stats_resp.status_code == 200
            assert stats_resp.json()["total"] == 1

            insp_resp = client.get(
                "/api/map/inspect?parcel_id=69382000AK0096&datasets=logements"
            )
            assert insp_resp.status_code == 200
            assert insp_resp.json()["total"] == 1
            assert insp_resp.json()["items"][0]["dataset"] == "logements"

            geo_resp = client.get("/api/map/search-geo?q=Bellecour")
            assert geo_resp.status_code == 200
            assert len(geo_resp.json()["suggestions"]) >= 1

            upg_resp = client.post("/api/map/upgrade-commune/69382")
            assert upg_resp.status_code == 200

            assert client.get("/api/map/choropleth?level=invalid").status_code == 400
            assert client.get("/api/map/stats?bbox=1,2,3").status_code == 400
            assert client.post("/api/map/hydrate?bbox=1,2,3").status_code == 400
        finally:
            app.state.map_store = orig_store
            app.state.map_service = orig_svc


@pytest.mark.asyncio
async def test_resolve_communes_in_bbox_uses_plm_arrondissements(tmp_path: Path) -> None:
    from app.clients.geo_client import GeoClient

    geo = GeoClient(cache_dir=tmp_path)
    geo._commune_centroids = {
        "75056": {"lon": 2.347, "lat": 48.859, "nom": "Paris", "dep": "75", "reg": "11"},
        "92012": {"lon": 2.240, "lat": 48.835, "nom": "Boulogne-Billancourt", "dep": "92", "reg": "11"},
        "92051": {"lon": 2.269, "lat": 48.885, "nom": "Neuilly-sur-Seine", "dep": "92", "reg": "11"},
        "69123": {"lon": 4.835, "lat": 45.758, "nom": "Lyon", "dep": "69", "reg": "84"},
    }
    geo._commune_centroids_ts = 9e12
    geo._plm_centroids = {
        "75116": {"lon": 2.261, "lat": 48.860, "nom": "Paris 16e Arrondissement", "dep": "75", "reg": "11"},
        "75115": {"lon": 2.292, "lat": 48.841, "nom": "Paris 15e Arrondissement", "dep": "75", "reg": "11"},
        "75112": {"lon": 2.421, "lat": 48.835, "nom": "Paris 12e Arrondissement", "dep": "75", "reg": "11"},
        "69382": {"lon": 4.832, "lat": 45.758, "nom": "Lyon 2e Arrondissement", "dep": "69", "reg": "84"},
    }
    geo._plm_centroids_ts = 9e12

    hits = await geo.resolve_communes_in_bbox((2.20, 48.82, 2.30, 48.89))
    codes = [h["code"] for h in hits]
    assert "75116" in codes
    assert "75115" in codes
    assert "92012" in codes
    assert "92051" in codes
    assert "75056" not in codes
    assert "69382" not in codes


@pytest.mark.asyncio
async def test_hydrate_filter_with_bbox_queries_viewport_communes(tmp_path: Path) -> None:
    from app.dictionaries.loader import DictionaryRegistry

    registry = DictionaryRegistry()
    store = MapGeoStore(tmp_path / "bbox_hydrate.db")

    class _StubGeo(_FakeGeoClient):
        async def fetch_commune_centroids(self, force_refresh: bool = False) -> dict[str, dict[str, Any]]:
            base = await super().fetch_commune_centroids(force_refresh=force_refresh)
            base["92012"] = {"lon": 2.240, "lat": 48.835, "nom": "Boulogne-Billancourt", "dep": "92", "reg": "11"}
            return base

        async def resolve_communes_in_bbox(self, bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
            return [
                {"code": "75116", "nom": "Paris 16e Arrondissement", "dep": "75", "reg": "11", "lon": 2.261, "lat": 48.860},
                {"code": "92012", "nom": "Boulogne-Billancourt", "dep": "92", "reg": "11", "lon": 2.240, "lat": 48.835},
            ]

    seen_filters: list[dict[str, str]] = []

    class _StubSdes:
        async def fetch_count(self, dataset: str, flt: dict[str, str]) -> int:
            seen_filters.append(dict(flt))
            return 1 if flt.get("DATE_REELLE_AUTORISATION") == "contains:2026-" else 0

        async def fetch_csv_rows(
            self, dataset: str, flt: dict[str, str], columns: list[str] | None = None
        ) -> list[dict[str, Any]]:
            return [
                {
                    "NUM_DAU": "0920122600101",
                    "DEP_CODE": "92",
                    "REG_CODE": "11",
                    "COMM": "92012",
                    "ETAT_DAU": "2",
                    "DATE_REELLE_AUTORISATION": "2026-03-12",
                    "DENOM_DEM": "SCI BOULOGNE BUREAUX",
                    "SIREN_DEM": "552081317",
                    "SURF_LOC_CREEE": "1250",
                    "ADR_LOCALITE_TER": "BOULOGNE-BILLANCOURT",
                    "ADR_CODPOST_TER": "92100",
                }
            ]

    geo = _StubGeo()
    svc = MapService(client=_StubSdes(), registry=registry, geo_client=geo, store=store)  # type: ignore[arg-type]

    res = await svc.hydrate_filter_from_dido(
        ProjectSearchParams(datasets=["locaux"], years=[2024, 2025, 2026], min_surface=500),
        companies_only=True,
        max_rows=500,
        bbox=(2.18, 48.80, 2.33, 48.91),
    )

    assert res["scope_mode"] == "viewport_communes"
    assert res["scope_communes_count"] == 2
    assert res["indexed"] == 1
    assert len(seen_filters) == 3
    assert all(f.get("COMM") == "in:75116,92012" for f in seen_filters)
    assert all(f.get("SURF_LOC_CREEE") == "gte:500.0" for f in seen_filters)
