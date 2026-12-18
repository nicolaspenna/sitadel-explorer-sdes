"""Tests unitaires hors-ligne pour l'enrichissement dirigeants RNE / INPI et la résolution SCCV."""

from pathlib import Path
from typing import Any

from app.clients.inpi_client import INPICompanyClient, parse_dirigeants
from app.clients.sdes_client import SDESClient
from app.core.cache import DiskCache
from app.dictionaries.loader import DictionaryRegistry
from app.services.detail_service import DetailService
from app.services.search_service import SearchService


class _FakeINPIClient(INPICompanyClient):
    """Sous-classe de test servant des payloads RNE simulés hors ligne."""

    def __init__(self, tmp_dir: Path, records: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self._disk_cache = DiskCache(tmp_dir)
        self._disk_map = {}
        self._records = records

    async def _fetch_raw_by_siren(self, siren: str) -> dict[str, Any] | None:
        return self._records.get(siren)


def test_parse_multiple_natural_dirigeants_priority_and_links():
    raw = [
        {
            "type_dirigeant": "personne physique",
            "nom": "MARTIN",
            "prenoms": "CLAIRE",
            "qualite": "Associé indéfiniment responsable",
            "annee_de_naissance": "1982",
        },
        {
            "type_dirigeant": "personne physique",
            "nom": "DUPONT",
            "prenoms": "JEAN",
            "qualite": "Gérant",
            "annee_de_naissance": "1975",
        },
    ]
    phys, moraux = parse_dirigeants(raw, "SCI TEST")
    assert moraux == []
    assert len(phys) == 2
    assert phys[0]["full_name"] == "JEAN DUPONT"
    assert phys[0]["qualite"] == "Gérant"
    assert phys[1]["full_name"] == "CLAIRE MARTIN"
    assert "google.com/search?q=" in phys[0]["links"]["google_url"]
    assert "linkedin.com/search/results/people/" in phys[0]["links"]["linkedin_url"]
    assert "site%3Alinkedin.com%2Fin" in phys[0]["links"]["google_linkedin_url"]


async def test_sccv_parent_resolution_level2_and_anti_loop(tmp_path: Path):
    records = {
        "984894352": {
            "siren": "984894352",
            "nom_complet": "SCCV LES CEDRES",
            "nature_juridique": "6541",
            "etat_administratif": "A",
            "date_creation": "2024-03-01",
            "date_mise_a_jour_rne": "2026-01-15",
            "siege": {"adresse": "5 RUE CASANOVA", "code_postal": "93200", "libelle_commune": "SAINT-DENIS"},
            "dirigeants": [
                {
                    "type_dirigeant": "personne morale",
                    "siren": "314226960",
                    "denomination": "PROMOTION MERIDIONALE SAS",
                    "qualite": "Gérant",
                },
                {
                    "type_dirigeant": "personne morale",
                    "siren": "984894352",
                    "denomination": "AUTO REF LOOP",
                    "qualite": "Associé",
                },
            ],
        },
        "314226960": {
            "siren": "314226960",
            "nom_complet": "PROMOTION MERIDIONALE SAS",
            "nature_juridique": "5710",
            "etat_administratif": "A",
            "date_creation": "2008-05-10",
            "date_mise_a_jour_rne": "2026-01-12",
            "siege": {"adresse": "10 AV JEAN JAURES", "code_postal": "69007", "libelle_commune": "LYON"},
            "dirigeants": [
                {
                    "type_dirigeant": "personne physique",
                    "nom": "LAURENT",
                    "prenoms": "MARC",
                    "qualite": "Président",
                    "annee_de_naissance": "1971",
                },
                {
                    "type_dirigeant": "personne physique",
                    "nom": "MOREL",
                    "prenoms": "SOPHIE",
                    "qualite": "Directeur Général",
                    "annee_de_naissance": "1979",
                },
            ],
        },
    }
    client = _FakeINPIClient(tmp_path, records)
    gov = await client.fetch_company_governance("984894352", resolve_parents=True)

    assert gov["found"] is True
    assert gov["is_sccv"] is True
    assert gov["total_dirigeants"] == 2
    assert gov["resolved_parent_leaders_count"] == 2

    parent = gov["dirigeants_moraux"][0]["parent_company"]
    assert parent is not None
    assert parent["siren"] == "314226960"
    assert len(parent["dirigeants_physiques"]) == 2
    assert parent["dirigeants_physiques"][0]["full_name"] == "MARC LAURENT"
    assert "data.inpi.fr/entreprises/314226960" in gov["dirigeants_moraux"][0]["links"]["inpi_url"]

    # L'auto-référence sur le même SIREN ne doit pas boucler ni être résolue comme société mère
    assert gov["dirigeants_moraux"][1]["parent_company"] is None


async def test_no_published_dirigeant_graceful_and_markdown_export(tmp_path: Path):
    records = {
        "123456789": {
            "siren": "123456789",
            "nom_complet": "SCCV SANS MANDATAIRE",
            "nature_juridique": "6541",
            "siege": {"libelle_commune": "BORDEAUX"},
            "dirigeants": [],
        }
    }
    inpi = _FakeINPIClient(tmp_path, records)
    gov = await inpi.fetch_company_governance("123456789")
    assert gov["found"] is True
    assert gov["dirigeants_physiques"] == []
    assert gov["dirigeants_moraux"] == []
    assert gov["links"]["google_url"] is not None

    reg = DictionaryRegistry()
    search_svc = SearchService(client=SDESClient(), registry=reg)
    detail_svc = DetailService(client=SDESClient(), registry=reg, search_service=search_svc, inpi_client=inpi)

    raw_row = {
        "NUM_DAU": "03306326V0001",
        "ETAT_DAU": 2,
        "TYPE_DAU": "PC",
        "COMM": "33063",
        "DEP_CODE": "33",
        "DEP_LIBELLE": "Gironde",
        "ADR_LOCALITE_TER": "BORDEAUX",
        "DENOM_DEM": "PROMOTEUR ALPHA",
        "SIREN_DEM": "984894352",
        "REC_ARCHI": True,
    }
    summary = search_svc.normalize_row("logements", raw_row)
    applicant = detail_svc._build_applicant_card("logements", raw_row, summary)
    gov_with_leaders = {
        "found": True,
        "siren": "984894352",
        "links": {
            "google_url": "https://google.test",
            "linkedin_company_url": "https://linkedin.test",
            "inpi_url": "https://data.inpi.fr/entreprises/984894352",
        },
        "dirigeants_moraux": [
            {
                "denomination": "HOLDING ALPHA",
                "qualite": "Gérant",
                "siren": "314226960",
                "links": {"google_url": "https://g.test", "linkedin_company_url": "https://li.test", "inpi_url": "https://inpi.test"},
                "parent_company": {
                    "dirigeants_physiques": [
                        {
                            "full_name": "MARC LAURENT",
                            "qualite": "Président",
                            "annee_de_naissance": "1971",
                            "links": {"google_url": "https://g2.test", "linkedin_url": "https://li2.test"},
                        }
                    ]
                },
            }
        ],
        "dirigeants_physiques": [],
    }
    md = detail_svc._build_agent_markdown(
        "logements",
        summary,
        [{"label": "Logements", "value": "20 lgts", "sublabel": "Neuf"}],
        ["Synthèse"],
        [{"label": "Autorisation", "date": "01/03/2026", "meta": "ok", "done": True}],
        applicant,
        [],
        [],
        {"rid": "rid", "catalogue_url": "https://cat", "api_query_url": "https://api"},
        None,
        None,
        gov_with_leaders,
    )
    assert "## Dirigeants & Structures mères (INPI / RNE)" in md
    assert "HOLDING ALPHA" in md
    assert "MARC LAURENT" in md
