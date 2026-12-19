"""Tests unitaires et d'intégration live pour le 4e onglet Patrimoine (Majic + RNE/INPI + 2019)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.routes import patrimoine as patrimoine_routes
from app.clients.geo_client import GeoClient
from app.clients.inpi_client import INPICompanyClient
from app.clients.parcel_owners_client import ParcelOwnersClient, classify_owner_category
from app.core.exceptions import register_exception_handlers
from app.services.map_geo_store import MapGeoStore
from app.services.patrimoine_service import (
    PatrimoineService,
    classify_nature_juridique,
    compute_age_years,
)


def test_age_and_category_classification() -> None:
    today = date(2026, 12, 19)
    assert compute_age_years("2016-12-19", today=today) == pytest.approx(10.0, abs=0.1)
    assert compute_age_years("2010", today=today) == pytest.approx(17.0, abs=0.2)
    assert compute_age_years(None, today=today) is None
    assert compute_age_years("invalid", today=today) is None

    assert classify_nature_juridique("6540") == "sci"
    assert classify_nature_juridique("6541") == "sccv"
    assert classify_nature_juridique("1000") == "ei"
    assert classify_nature_juridique("7210") == "public"
    assert classify_nature_juridique("5710") == "societe"

    assert classify_owner_category("6540", "SCI", "6") == "sci"
    assert classify_owner_category("6541", "SCI", "6") == "sccv"
    assert classify_owner_category("7210", "COM", "2") == "public"
    assert classify_owner_category("5710", "SAS", "6") == "societe"


@pytest.mark.asyncio
async def test_patrimoine_service_commune_filters_and_parcel_profile(tmp_path: Path) -> None:
    class _FakeOwners:
        async def fetch_commune_majic_summary(self, comm_code: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "comm_code": comm_code,
                "millesime": 2026,
                "checked_2019": bool(kwargs.get("check_2019")),
                "total_majic_parcels": 2,
                "parcels": [
                    {
                        "parcel_id": "69382000AA0001",
                        "alt_parcel_id": "69123000AA0001",
                        "comm_code": "69382",
                        "surface_m2": 500,
                        "held_since_2019": True,
                        "owners": [
                            {
                                "siren": "400000001",
                                "raw_siren": "400000001",
                                "denomination": "SCI ANCIENNE",
                                "category": "sci",
                                "forme_juridique": "6540",
                                "forme_juridique_abregee": "SCI",
                                "code_droit_libelle": "Propriétaire",
                                "source": "parcelle",
                                "held_since_2019": True,
                            }
                        ],
                    },
                    {
                        "parcel_id": "69382000AA0002",
                        "alt_parcel_id": "69123000AA0002",
                        "comm_code": "69382",
                        "surface_m2": 120,
                        "held_since_2019": False,
                        "owners": [
                            {
                                "siren": "900000002",
                                "raw_siren": "900000002",
                                "denomination": "SCI JEUNE",
                                "category": "sci",
                                "forme_juridique": "6540",
                                "forme_juridique_abregee": "SCI",
                                "code_droit_libelle": "Propriétaire",
                                "source": "parcelle",
                                "held_since_2019": False,
                            }
                        ],
                    },
                ],
            }

        async def lookup_many(self, refs: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
            return {
                "any_found": True,
                "parcels": [
                    {
                        "parcel_id": refs[0]["parcel_id"],
                        "found": True,
                        "millesime": 2026,
                        "parcel_owners": [
                            {
                                "siren": "400000001",
                                "raw_siren": "400000001",
                                "denomination": "SCI ANCIENNE",
                                "code_droit_libelle": "Propriétaire",
                                "forme_juridique_abregee": "SCI",
                                "links": {},
                            }
                        ],
                        "local_owners": [],
                    }
                ],
            }

        async def check_parcel_held_since_2019(self, ref: dict[str, Any]) -> set[str]:
            return {"400000001"}

    class _FakeInpi:
        def _read_fresh_disk_entry(self, siren: str) -> dict[str, Any] | None:
            return None

        async def fetch_company_governance(self, siren: str, resolve_parents: bool = False) -> dict[str, Any]:
            return {
                "found": True,
                "siren": siren,
                "date_creation": "2010-05-01" if siren == "400000001" else "2023-01-15",
                "etat_administratif": "A",
                "nature_juridique": "6540",
                "dirigeants_physiques": [
                    {"nom_complet": "DUPONT JEAN", "qualite": "Gérant", "annee_de_naissance": "1975", "links": {}}
                ],
                "dirigeants_moraux": [],
            }

    class _FakeMapService:
        async def search_geo(self, q: str) -> dict[str, Any]:
            return {"results": []}

    store = MapGeoStore(tmp_path / "pat_map.db")
    svc = PatrimoineService(
        parcel_owners_client=_FakeOwners(),  # type: ignore[arg-type]
        inpi_client=_FakeInpi(),  # type: ignore[arg-type]
        geo_client=GeoClient(),
        map_store=store,
        map_service=_FakeMapService(),  # type: ignore[arg-type]
    )

    res = await svc.get_commune_parcels("69382", owner_types="sci", min_age_years=10)
    assert res["stats"]["matched_parcels"] == 1
    assert res["parcels"][0]["parcel_id"] == "69382000AA0001"
    assert res["parcels"][0]["category"] == "sci_old"

    profile = await svc.get_parcel_profile("69382000AA0001", lon=4.832, lat=45.760)
    assert profile["found_majic"] is True
    assert profile["held_since_2019"] is True
    assert profile["counts"]["owners"] == 1
    assert profile["counts"]["people"] == 1
    assert profile["linked_people"][0]["nom_complet"] == "DUPONT JEAN"


def test_patrimoine_routes_validation_and_mocked() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(patrimoine_routes.router, prefix="/api")

    class _FakeSvc:
        async def get_commune_parcels(self, comm_code: str, **kwargs: Any) -> dict[str, Any]:
            return {"comm_code": comm_code, "stats": {"matched_parcels": 0}, "parcels": []}

        async def get_companies_by_area(self, **kwargs: Any) -> dict[str, Any]:
            return {"matched_companies": 0, "clusters": []}

        async def get_parcel_profile(self, parcel_id: str, **kwargs: Any) -> dict[str, Any]:
            return {"parcel_id": parcel_id, "found_majic": False}

        async def search_patrimoine(self, q: str) -> dict[str, Any]:
            return {"query": q, "items": []}

    app.state.patrimoine_service = _FakeSvc()
    tc = TestClient(app)

    assert tc.get("/api/patrimoine/commune/69382?owner_types=sci&min_age_years=10").status_code == 200
    assert tc.get("/api/patrimoine/companies?lat=45.76&lon=4.83&min_age_years=10").status_code == 200
    assert tc.get("/api/patrimoine/parcel/69382000AE0137").status_code == 200
    assert tc.get("/api/patrimoine/search?q=Lyon").status_code == 200


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_patrimoine_lyon_2e_sci_2019(tmp_path: Path) -> None:
    owners = ParcelOwnersClient()
    inpi = INPICompanyClient()
    geo = GeoClient()
    await owners.startup()
    await inpi.startup()
    await geo.startup()
    store = MapGeoStore(tmp_path / "live_pat.db")

    class _DummyMapSvc:
        async def search_geo(self, q: str) -> dict[str, Any]:
            return {"results": []}

    svc = PatrimoineService(
        parcel_owners_client=owners,
        inpi_client=inpi,
        geo_client=geo,
        map_store=store,
        map_service=_DummyMapSvc(),  # type: ignore[arg-type]
    )
    await svc.startup()
    try:
        comm = await svc.get_commune_parcels("69382", owner_types="sci", held_since_2019=True)
        assert comm["stats"]["total_majic_parcels"] > 100
        assert comm["stats"]["matched_parcels"] > 20
        profile = await svc.get_parcel_profile("69382000AE0137", lon=4.8322, lat=45.7605)
        assert profile["found_majic"] is True
        assert profile["counts"]["companies"] > 0
        assert any(c.get("is_majic_owner") for c in profile["companies_at_address"]) or profile["counts"]["owners"] >= 3
    finally:
        await svc.shutdown()
        await geo.shutdown()
        await inpi.shutdown()
        await owners.shutdown()
