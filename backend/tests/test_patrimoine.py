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
                    {"full_name": "JEAN DUPONT", "qualite": "Gérant", "annee_de_naissance": "1975", "links": {}}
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
    assert profile["linked_people"][0]["nom_complet"] == "JEAN DUPONT"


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
    assert tc.get("/api/patrimoine/commune/69382?droit_groups=pleine_propriete,demembrement").status_code == 200
    assert tc.get("/api/patrimoine/companies?lat=45.76&lon=4.83&min_age_years=10").status_code == 200
    assert tc.get("/api/patrimoine/parcel/69382000AE0137").status_code == 200
    assert tc.get("/api/patrimoine/search?q=Lyon").status_code == 200


@pytest.mark.asyncio
async def test_droit_classification_syndic_demembrement_indivision_and_senior_dirigeant(tmp_path: Path) -> None:
    from app.clients.parcel_owners_client import classify_droit_group, classify_owner_category

    assert classify_droit_group("S", "5710", "SAS") == "gestionnaire"
    assert classify_droit_group("G", "5499", "SARL") == "gestionnaire"
    assert classify_droit_group("Z", "7210", "ETAT") == "gestionnaire"
    assert classify_droit_group("P", "9110", "SYCO") == "gestionnaire"
    assert classify_droit_group("P", "5710", "SAS", "7") == "gestionnaire"
    assert classify_droit_group("U", "6540", "SCI") == "demembrement"
    assert classify_droit_group("N", "6540", "SCI") == "demembrement"
    assert classify_droit_group("P", "6540", "SCI") == "pleine_propriete"
    assert classify_droit_group("E", "5710", "SAS") == "bail_special"
    assert classify_owner_category("5710", "SAS", "0") == "societe"
    assert classify_owner_category("7210", "COM", "4") == "public"

    class _StubOwners:
        async def fetch_commune_majic_summary(self, comm_code: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "comm_code": comm_code,
                "millesime": 2026,
                "checked_2019": False,
                "total_majic_parcels": 4,
                "parcels": [
                    {
                        "parcel_id": "75108000AA0001",
                        "alt_parcel_id": "75056000AA0001",
                        "comm_code": "75108",
                        "surface_m2": 2185,
                        "held_since_2019": False,
                        "owners": [
                            {
                                "siren": "582098026",
                                "raw_siren": "582098026",
                                "denomination": "FONCIA PARIS RIVE DROITE",
                                "category": "societe",
                                "forme_juridique": "5710",
                                "forme_juridique_abregee": "SAS",
                                "code_droit": "S",
                                "code_droit_libelle": "Syndic de copropriété",
                                "droit_group": "gestionnaire",
                                "source": "parcelle",
                                "held_since_2019": False,
                            }
                        ],
                    },
                    {
                        "parcel_id": "75108000AA0002",
                        "alt_parcel_id": "75056000AA0002",
                        "comm_code": "75108",
                        "surface_m2": 850,
                        "held_since_2019": False,
                        "owners": [
                            {
                                "siren": "582098026",
                                "raw_siren": "582098026",
                                "denomination": "FONCIA PARIS RIVE DROITE",
                                "category": "societe",
                                "forme_juridique": "5710",
                                "forme_juridique_abregee": "SAS",
                                "code_droit": "S",
                                "code_droit_libelle": "Syndic de copropriété",
                                "droit_group": "gestionnaire",
                                "source": "parcelle",
                                "held_since_2019": False,
                            },
                            {
                                "siren": "400000001",
                                "raw_siren": "400000001",
                                "denomination": "SCI FAMILIALE HAUSSMANN",
                                "category": "sci",
                                "forme_juridique": "6540",
                                "forme_juridique_abregee": "SCI",
                                "code_droit": "U",
                                "code_droit_libelle": "Usufruitier",
                                "droit_group": "demembrement",
                                "source": "local",
                                "held_since_2019": True,
                            },
                        ],
                    },
                    {
                        "parcel_id": "75108000AA0003",
                        "alt_parcel_id": "75056000AA0003",
                        "comm_code": "75108",
                        "surface_m2": 600,
                        "held_since_2019": False,
                        "owners": [
                            {
                                "siren": "400000002",
                                "raw_siren": "400000002",
                                "denomination": "SCI INDIVISION A",
                                "category": "sci",
                                "forme_juridique": "6540",
                                "forme_juridique_abregee": "SCI",
                                "code_droit": "P",
                                "code_droit_libelle": "Propriétaire",
                                "droit_group": "pleine_propriete",
                                "source": "parcelle",
                                "held_since_2019": False,
                            },
                            {
                                "siren": "400000003",
                                "raw_siren": "400000003",
                                "denomination": "SCI INDIVISION B",
                                "category": "sci",
                                "forme_juridique": "6540",
                                "forme_juridique_abregee": "SCI",
                                "code_droit": "P",
                                "code_droit_libelle": "Propriétaire",
                                "droit_group": "pleine_propriete",
                                "source": "parcelle",
                                "held_since_2019": False,
                            },
                        ],
                    },
                ],
            }

        async def lookup_many(self, refs: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
            return {
                "parcels": [
                    {
                        "found": True,
                        "millesime": 2026,
                        "parcel_owners": [
                            {
                                "siren": "582098026",
                                "raw_siren": "582098026",
                                "denomination": "FONCIA PARIS RIVE DROITE",
                                "code_droit": "S",
                                "code_droit_libelle": "Syndic de copropriété",
                                "forme_juridique_abregee": "SAS",
                                "links": {},
                            }
                        ],
                        "local_owners": [
                            {
                                "siren": "400000001",
                                "raw_siren": "400000001",
                                "denomination": "SCI FAMILIALE HAUSSMANN",
                                "code_droit": "U",
                                "code_droit_libelle": "Usufruitier",
                                "forme_juridique_abregee": "SCI",
                                "links": {},
                            }
                        ],
                    }
                ]
            }

        async def check_parcel_held_since_2019(self, ref: dict[str, Any]) -> set[str]:
            return {"400000001"}

    class _StubInpi:
        def _read_fresh_disk_entry(self, siren: str) -> dict[str, Any] | None:
            return None

        async def fetch_company_governance(self, siren: str, resolve_parents: bool = False) -> dict[str, Any]:
            if siren == "400000001":
                return {
                    "found": True,
                    "nature_juridique": "6540",
                    "date_creation": "1998-06-01",
                    "etat_administratif": "A",
                    "dirigeants_physiques": [
                        {"full_name": "HENRI MARTIN", "qualite": "Gérant", "annee_de_naissance": "1945"}
                    ],
                    "dirigeants_moraux": [],
                }
            return {
                "found": True,
                "nature_juridique": "5710",
                "date_creation": "1958-01-01",
                "etat_administratif": "A",
                "dirigeants_physiques": [],
                "dirigeants_moraux": [],
            }

    class _StubMapSvc:
        async def search_geo(self, q: str) -> dict[str, Any]:
            return {"results": []}

    store = MapGeoStore(tmp_path / "pat_droits.db")
    svc = PatrimoineService(
        parcel_owners_client=_StubOwners(),  # type: ignore[arg-type]
        inpi_client=_StubInpi(),  # type: ignore[arg-type]
        geo_client=GeoClient(),
        map_store=store,
        map_service=_StubMapSvc(),  # type: ignore[arg-type]
    )

    all_res = await svc.get_commune_parcels("75108")
    by_id = {p["parcel_id"]: p for p in all_res["parcels"]}
    assert by_id["75108000AA0001"]["category"] == "gestionnaire"
    assert by_id["75108000AA0002"]["category"] == "demembrement"
    assert by_id["75108000AA0003"]["category"] == "sci"
    assert by_id["75108000AA0003"]["is_indivision"] is True
    assert all_res["stats"]["gestionnaire_count"] == 1
    assert all_res["stats"]["demembrement_count"] == 1
    assert all_res["stats"]["indivision_count"] == 1

    # Filtre hors syndics / gestionnaires : la parcelle 0001 (Foncia seul) disparaît
    no_gest = await svc.get_commune_parcels("75108", droit_groups="pleine_propriete,demembrement")
    no_gest_ids = {p["parcel_id"] for p in no_gest["parcels"]}
    assert "75108000AA0001" not in no_gest_ids
    assert "75108000AA0002" in no_gest_ids
    assert "75108000AA0003" in no_gest_ids

    # Fiche parcelle : Usufruitier en premier + dirigeant âgé détecté, Syndic en dernier
    prof = await svc.get_parcel_profile("75108000AA0002", lon=2.309, lat=48.873)
    assert prof["owners"][0]["droit_group"] == "demembrement"
    assert prof["owners"][0]["has_senior_dirigeant"] is True
    assert prof["owners"][0]["max_dirigeant_age"] >= 70
    assert prof["owners"][1]["droit_group"] == "gestionnaire"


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
