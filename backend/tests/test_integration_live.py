"""Tests d'intégration en conditions réelles sur les 4 fichiers Sitadel (API DiDo SDES)."""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.parametrize(
    "dataset,expected_cols",
    [
        ("logements", 142),
        ("locaux", 141),
        ("amenager", 84),
        ("demolir", 81),
    ],
)
def test_live_search_and_exhaustive_detail_all_4_datasets(dataset: str, expected_cols: int):
    with TestClient(app) as client:
        # 1. Recherche filtrée sur Paris (DEP_CODE=75)
        res = client.get(
            "/api/projects",
            params={"datasets": dataset, "dep_codes": "75", "page": 1, "page_size": 10},
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["total"] > 0
        assert len(payload["items"]) > 0

        first = payload["items"][0]
        assert first["dataset"] == dataset
        permit_id = first["permit_id"]
        assert permit_id

        # 2. Fiche complète 100 % des colonnes du schéma officiel
        detail_res = client.get(f"/api/projects/{dataset}/{permit_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["total_columns"] == expected_cols
        assert len(detail["raw_api_row"]) == expected_cols
        cat_field_count = sum(len(cat["fields"]) for cat in detail["categories"])
        assert cat_field_count == expected_cols
        assert f'permit_id: "{permit_id}"' in detail["agent_markdown"]
        assert detail["location_map"]["available"] is True
        assert "output=embed" in detail["location_map"]["embed_url_roadmap"]
        assert detail["location_map"]["precision"] in ("address", "commune")


def test_live_combined_filters_and_multi_dataset_and_histograms():
    with TestClient(app) as client:
        # Recherche combinée sur Logements : Paris + 2025 + Autorisé + >= 5 logements
        res = client.get(
            "/api/projects",
            params={
                "datasets": "logements",
                "dep_codes": "75",
                "years": "2025",
                "etats": "2",
                "min_logements": "5",
                "page": 1,
                "page_size": 10,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["total"] > 0
        for item in data["items"]:
            assert item["dep_code"] == "75"
            assert str(item["auth_date"]).startswith("2025-")
            assert item["etat_code"] == 2
            assert (item["nb_logements"] or 0) >= 5

        # Recherche multi-fichiers simultanée (Logements + Locaux)
        multi = client.get(
            "/api/projects",
            params={"datasets": "logements,locaux", "dep_codes": "75", "years": "2026", "page_size": 20},
        )
        assert multi.status_code == 200
        mdata = multi.json()
        assert mdata["dataset_counts"]["logements"] > 0
        assert mdata["dataset_counts"]["locaux"] > 0

        # Histogrammes annuels (2013-2026) & mensuels (12 mois)
        hist = client.get(
            "/api/projects/histograms",
            params={"datasets": "locaux", "dep_codes": "75", "years": "2025"},
        )
        assert hist.status_code == 200
        hdata = hist.json()
        assert len(hdata["years"]) == 14
        assert len(hdata["months"]) == 12
        assert hdata["month_target_year"] == 2025
        assert len(hdata["facets"]) >= 4


def test_live_locations_autocomplete_and_mixed_permit():
    with TestClient(app) as client:
        loc_res = client.get("/api/locations/suggest", params={"q": "lyon"})
        assert loc_res.status_code == 200
        suggestions = loc_res.json()["suggestions"]
        assert any(s["kind"] == "commune" and s["code"] == "69123" for s in suggestions)

        # Vérifie le dossier mixte 07510112V0009 présent dans logements et locaux
        mixed_res = client.get("/api/projects/logements/07510112V0009")
        assert mixed_res.status_code == 200
        mixed = mixed_res.json()
        assert mixed["mixed_permit_sibling"] is not None
        assert mixed["mixed_permit_sibling"]["dataset"] == "locaux"


def test_live_inpi_rne_governance_single_and_sccv_parent_and_batch():
    with TestClient(app) as client:
        # 1. SCI simple (dirigeant personne physique)
        r_sci = client.get("/api/companies/540090867")
        assert r_sci.status_code == 200
        sci = r_sci.json()
        assert sci["found"] is True
        assert any("DAVID" in d["full_name"] for d in sci["dirigeants_physiques"])
        assert "google.com/search?q=" in sci["links"]["google_url"]
        assert "linkedin.com" in sci["links"]["linkedin_company_url"]

        # 2. SCCV avec structures dirigeantes (personnes morales résolues niveau 2)
        r_sccv = client.get("/api/companies/984894352")
        assert r_sccv.status_code == 200
        sccv = r_sccv.json()
        assert sccv["found"] is True
        assert sccv["is_sccv"] is True
        assert len(sccv["dirigeants_moraux"]) >= 1
        assert sccv["resolved_parent_leaders_count"] >= 1

        # 3. Batch rapide
        r_batch = client.get("/api/companies/batch", params={"sirens": "540090867,984894352"})
        assert r_batch.status_code == 200
        batch = r_batch.json()["companies"]
        assert "540090867" in batch
        assert "984894352" in batch

        # 4. Fiche projet Sitadel enrichie avec company_governance
        r_proj = client.get("/api/projects/locaux/0122082500023")
        assert r_proj.status_code == 200
        proj = r_proj.json()
        assert proj["company_governance"] is not None
        assert proj["company_governance"]["found"] is True
        assert len(proj["company_governance"]["dirigeants_physiques"]) >= 1
