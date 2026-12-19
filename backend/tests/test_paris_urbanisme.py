"""Tests unitaires du client Paris Open Data v2.1 (`dossiers-recents-durbanisme` & `autorisations-durbanisme-h`)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import paris as paris_routes
from app.clients.paris_urbanisme_client import (
    build_paris_diagnostic,
    comm_code_to_paris_arr,
    extract_street_tokens,
    is_paris_comm_code,
    match_paris_house_number,
    parse_paris_address,
)
from app.core.exceptions import register_exception_handlers


def test_paris_address_and_house_number_matching() -> None:
    assert comm_code_to_paris_arr("75108") == ("75008", 8)
    assert comm_code_to_paris_arr("75116") == ("75016", 16)
    assert comm_code_to_paris_arr("69382") is None
    assert is_paris_comm_code("75108") is True
    assert is_paris_comm_code("75056") is True
    assert is_paris_comm_code("92012") is False

    parsed = parse_paris_address("20 AVENUE MONTAIGNE 75008 PARIS")
    assert parsed is not None
    assert parsed["numero"] == "20"
    assert parsed["arrondissement"] == "75008"
    assert "montaigne" in extract_street_tokens(parsed["street"])

    assert match_paris_house_number("20", "20") is True
    assert match_paris_house_number("20 BIS", "20") is True
    assert match_paris_house_number("18-22", "20") is True
    assert match_paris_house_number("18-22", "19") is False  # côté opposé
    assert match_paris_house_number("200", "20") is False
    assert match_paris_house_number("2", "20") is False


def test_paris_diagnostic_zero_pc_single_old_pc_and_demandeur_match() -> None:
    ref_day = date(2026, 12, 19)

    # 1. SCI monopropriété + 0 PC historique (2 DP anciennes) -> cible prioritaire
    diag_zero = build_paris_diagnostic(
        majic_owners=[
            {
                "raw_siren": "400000001",
                "denomination": "SCI MONTAIGNE FAMILLE",
                "category": "sci",
                "droit_group": "pleine_propriete",
                "has_senior_dirigeant": True,
            },
            {
                "raw_siren": "582098026",
                "denomination": "FONCIA PARIS",
                "category": "societe",
                "droit_group": "gestionnaire",
            },
        ],
        recent_permits=[],
        historic_permits=[
            {"numero_dossier": "DP 075 108 12 V0011", "is_pc": False, "annee_depot_int": 2012}
        ],
        address_used="20 Avenue Montaigne, 75008 Paris",
        today=ref_day,
    )
    assert diag_zero["is_sci_monopropriete"] is True
    assert diag_zero["pc_status"] == "zero_pc"
    assert diag_zero["target_match"] is True

    # 2. Indivision (2 PM) + 1 seul PC ancien (1995) + demandeur < 6 mois qui matche Majic
    recents = [
        {
            "nom_dossier": "DP 075 116 26 V0361",
            "is_pc": False,
            "demandeur": "SCI VICTOR HUGO PATRIMOINE",
            "annee_depot_int": 2026,
        }
    ]
    diag_old = build_paris_diagnostic(
        majic_owners=[
            {
                "raw_siren": "400000010",
                "denomination": "SCI VICTOR HUGO",
                "category": "sci",
                "droit_group": "pleine_propriete",
            },
            {
                "raw_siren": "400000011",
                "denomination": "SCI PASSY INVEST",
                "category": "sci",
                "droit_group": "pleine_propriete",
            },
        ],
        recent_permits=recents,
        historic_permits=[
            {"numero_dossier": "PC 075 116 95 V0042", "is_pc": True, "annee_depot_int": 1995}
        ],
        address_used="14 Avenue Victor Hugo, 75016 Paris",
        today=ref_day,
    )
    assert diag_old["is_indivision"] is True
    assert diag_old["pc_status"] == "single_old_pc"
    assert diag_old["last_pc_year"] == 1995
    assert diag_old["target_match"] is True
    assert recents[0]["matches_majic_owner"] is True
    assert len(diag_old["matched_demandeurs"]) == 1


def test_paris_routes_recent_and_scan_targets() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(paris_routes.router, prefix="/api")

    class _FakeParisClient:
        async def fetch_recent_permits_area(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "total_count": 1,
                "items": [{"nom_dossier": "PC 075 108 26 V0001", "demandeur": "SCI TEST", "is_pc": True}],
            }

        async def inspect_paris_parcel(self, **kwargs: Any) -> dict[str, Any]:
            lon = kwargs.get("lon") or 0.0
            is_zero = lon < 2.31
            return {
                "is_paris": True,
                "address": {"label": "20 Avenue Montaigne, 75008 Paris"},
                "diagnostic": {
                    "pc_status": "zero_pc" if is_zero else "recent_pc",
                    "pc_status_label": "Aucun PC" if is_zero else "PC récent",
                    "pc_count": 0 if is_zero else 2,
                    "historic_total": 1,
                    "recent_total": 0,
                    "last_pc_year": None if is_zero else 2024,
                    "last_pc_age_years": None if is_zero else 2,
                    "target_match": is_zero,
                    "verdict": "Cible prioritaire" if is_zero else "PC récent",
                    "matched_demandeurs": [],
                },
            }

    app.state.paris_client = _FakeParisClient()
    tc = TestClient(app)

    assert tc.get("/api/paris/recent?comm_code=75108&only_pc=true").status_code == 200
    assert tc.get("/api/paris/recent?comm_code=69382").status_code == 400

    scan_resp = tc.post(
        "/api/paris/scan-targets",
        json={
            "parcels": [
                {"parcel_id": "75108000AK0001", "lon": 2.32, "lat": 48.87, "primary_owner": "SCI RECENT"},
                {"parcel_id": "75108000AK0002", "lon": 2.30, "lat": 48.87, "primary_owner": "SCI ZERO PC"},
            ]
        },
    )
    assert scan_resp.status_code == 200
    body = scan_resp.json()
    assert body["scanned"] == 2
    assert body["target_matches"] == 1
    assert body["zero_pc_count"] == 1
    assert body["items"][0]["parcel_id"] == "75108000AK0002"
