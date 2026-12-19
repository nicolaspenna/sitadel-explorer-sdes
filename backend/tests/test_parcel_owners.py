"""Tests unitaires et d'intégration live pour la vérification FPMU (Majic personnes morales)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.routes import parcels as parcels_routes
from app.core.exceptions import register_exception_handlers
from app.clients.parcel_owners_client import (
    ParcelOwnersClient,
    _aggregate_local_rows,
    _aggregate_parcel_rows,
    _finalize_parcel_payload,
    parse_parcel_ref,
)


def test_parse_parcel_ref_variants_plm_dom_marseille() -> None:
    # Section 1 lettre avec zéro initial -> sans zéro pour FPMU
    r1 = parse_parcel_ref(comm_code="02498", section="0F", numero="1637")
    assert r1 is not None
    assert r1["departement"] == "02"
    assert r1["section"] == "F"
    assert r1["numero_parcelle"] == 1637
    assert r1["code_insee_candidates"] == ["02498"]
    assert r1["prefixe"] is None

    # Section préfixée 5 caractères (communes fusionnées)
    r2 = parse_parcel_ref(comm_code="01001", section="123AB", numero=45)
    assert r2 is not None
    assert r2["prefixe"] == "123"
    assert r2["section"] == "AB"
    assert r2["numero_parcelle"] == 45

    # ID 14 car. Etalab sur Lyon parent (69123 -> expansion arrondissements 69381..69389)
    r3 = parse_parcel_ref(parcel_id="69123000AE0137")
    assert r3 is not None
    assert r3["departement"] == "69"
    assert "69382" in r3["code_insee_candidates"]
    assert "69123" in r3["code_insee_candidates"]
    assert r3["prefixe"] is None
    assert r3["section"] == "AE"
    assert r3["numero_parcelle"] == 137

    # DOM : 97411 -> 97411 et 974411 (format 6 chiffres FPMU)
    r4 = parse_parcel_ref(comm_code="97411", section="AK", numero="12")
    assert r4 is not None
    assert r4["departement"] == "974"
    assert "97411" in r4["code_insee_candidates"]
    assert "974411" in r4["code_insee_candidates"]

    # Marseille arrondissement avec préfixe explicite
    r5 = parse_parcel_ref(parcel_id="132018020A0010")
    assert r5 is not None
    assert r5["comm_code"] == "13201"
    assert r5["prefixe"] == "802"
    assert r5["section"] == "A"
    assert r5["numero_parcelle"] == 10

    # Entrée invalide
    assert parse_parcel_ref(comm_code="BAD", section="A", numero="1") is None
    assert parse_parcel_ref(parcel_id="TOO_SHORT") is None


def test_aggregation_fictional_siren_and_applicant_match() -> None:
    mil_p, p_owners = _aggregate_parcel_rows(
        [
            (
                2026,
                "U33622241",
                "COMMUNE EXEMPLE",
                "P",
                "Propriétaire",
                "Collectivités",
                "Commune",
                "COM",
                "LYON",
                450,
                "Sols",
            ),
            (
                2026,
                "U33622241",
                "COMMUNE EXEMPLE",
                "P",
                "Propriétaire",
                "Collectivités",
                "Commune",
                "COM",
                "LYON",
                450,
                "Sols",
            ),
        ]
    )
    assert mil_p == 2026
    assert len(p_owners) == 1

    mil_l, l_owners = _aggregate_local_rows(
        [
            (2026, "478535735", "FONCIERE QUADRAL", "P", "Propriétaire", "PM", "SAS", "SAS", "LYON"),
            (2026, "478535735", "FONCIERE QUADRAL", "P", "Propriétaire", "PM", "SAS", "SAS", "LYON"),
            (2026, "505256883", "NOLY", "P", "Propriétaire", "PM", "SCI", "SCI", "LYON"),
        ]
    )
    assert mil_l == 2026
    assert len(l_owners) == 2
    assert l_owners[0]["lot_count"] == 2

    ref = parse_parcel_ref(parcel_id="69382000AE0137")
    assert ref is not None
    payload = _finalize_parcel_payload(
        ref,
        {"status": "found", "millesime": 2026, "parcel_owners": p_owners, "local_owners": l_owners},
        applicant_siren="478535735",
    )
    assert payload["found"] is True
    assert payload["parcel_owners"][0]["is_fictional_siren"] is True
    assert payload["parcel_owners"][0]["siren"] is None
    assert payload["parcel_owners"][0]["links"]["inpi_url"] is None
    assert payload["local_owners"][0]["matches_applicant"] is True
    assert payload["local_owners"][0]["links"]["inpi_url"] == "https://data.inpi.fr/entreprises/478535735"
    assert payload["local_owners"][1]["matches_applicant"] is False


def test_parcels_owners_route_validation_and_mocked_response() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(parcels_routes.router, prefix="/api")

    class _FakeClient:
        async def lookup_many(self, refs, applicant_siren=None):  # type: ignore[no-untyped-def]
            return {
                "any_found": False,
                "any_unavailable": False,
                "total_parcels": len(refs),
                "found_parcels": 0,
                "total_owners": 0,
                "millesime": 2026,
                "source_label": "Majic",
                "source_url": "https://example.org",
                "parcels": [
                    _finalize_parcel_payload(
                        r,
                        {"status": "not_found", "millesime": 2026, "parcel_owners": [], "local_owners": []},
                        applicant_siren=applicant_siren,
                    )
                    for r in refs
                ],
            }

    app.state.parcel_owners_client = _FakeClient()
    tc = TestClient(app)

    bad = tc.get("/api/parcels/owners")
    assert bad.status_code == 400

    ok = tc.get("/api/parcels/owners?parcels=69382:AE:137&applicant_siren=478535735")
    assert ok.status_code == 200
    body = ok.json()
    assert body["total_parcels"] == 1
    assert body["any_found"] is False
    assert body["parcels"][0]["status"] == "not_found"


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_fpmu_lyon_ae_137() -> None:
    client = ParcelOwnersClient()
    await client.startup()
    try:
        ref = parse_parcel_ref(parcel_id="69123000AE0137")
        assert ref is not None
        res = await client.lookup_many([ref], applicant_siren="478535735")
        assert res["any_found"] is True
        p = res["parcels"][0]
        assert p["found"] is True
        p_names = " ".join(o["denomination"] for o in p["parcel_owners"])
        l_names = " ".join(o["denomination"] for o in p["local_owners"])
        assert "PETITPIERRE" in p_names
        assert "FONCIERE QUADRAL" in l_names
        assert any(o["matches_applicant"] for o in p["local_owners"])
    finally:
        await client.shutdown()
