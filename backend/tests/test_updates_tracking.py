"""Tests unitaires et API hors-ligne pour le suivi mensuel d'actualisation."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.clients.sdes_client import SDESClient
from app.dictionaries.loader import DictionaryRegistry
from app.main import app
from app.services.updates_diff import (
    TAG_LABELS,
    build_update_record,
    coerce_csv_row,
    compute_row_diff,
    enumerate_dpc_months,
)
from app.services.updates_service import UpdatesService
from app.services.updates_store import UpdatesStore


class _FakeUpdatesSDESClient(SDESClient):
    """Client DiDo simulé sans aucun accès réseau pour tester la synchro et les fiches."""

    def __init__(
        self,
        *,
        millesimes: list[str],
        csv_by_key: dict[tuple[str, str, str], list[dict[str, str]]] | None = None,
        max_dpc_by_key: dict[tuple[str, str], Any] | None = None,
    ) -> None:
        super().__init__()
        self._millesimes = millesimes
        self._csv_by_key = csv_by_key or {}
        self._max_dpc_by_key = max_dpc_by_key or {}

    async def fetch_dataset_millesimes(self, force_refresh: bool = False) -> dict[str, Any]:
        return {
            "millesimes": self._millesimes,
            "by_dataset": {
                "logements": [
                    {"millesime": m, "date_diffusion": f"{m}-27"} for m in self._millesimes
                ]
            },
        }

    async def fetch_page(
        self,
        dataset: str,
        filters: dict[str, str],
        *,
        page: int = 1,
        page_size: int = 20,
        order_by: str | None = None,
        columns: list[str] | None = None,
        millesime: str | None = None,
    ) -> list[dict[str, Any]]:
        val = self._max_dpc_by_key.get((dataset, millesime or ""))
        return [{"DPC_DERN": val}] if val is not None else []

    async def fetch_csv_rows(
        self,
        dataset: str,
        filters: dict[str, str],
        *,
        millesime: str | None = None,
        columns: list[str] | None = None,
    ) -> list[dict[str, str]]:
        mil = millesime or ""
        if "DPC_DERN" in filters:
            return list(self._csv_by_key.get((dataset, mil, "dpc"), []))
        return list(self._csv_by_key.get((dataset, mil, "ids"), []))

    async def fetch_count(
        self,
        dataset: str,
        filters: dict[str, str],
        *,
        millesime: str | None = None,
    ) -> int:
        return 0

    async def resolve_commune(self, comm_code: str) -> dict[str, Any] | None:
        if comm_code == "75116":
            return {"code": "75116", "name": "Paris 16e Arrondissement"}
        return None


def _base_logement_row(
    permit_id: str,
    *,
    etat: int = 2,
    dpc_dern: str = "2026-10",
    auth_date: str = "2026-09-12",
    doc_date: str | None = None,
    daact_date: str | None = None,
    nb_lgt: int = 12,
    surf_hab: float | int = 840,
    siren: str | None = "552081317",
    denom: str | None = "SCCV RIVE GAUCHE",
    dep_code: str = "75",
    comm_code: str = "75116",
    postal_code: str = "75016",
    localite: str = "PARIS 16",
    adresse: str = "18 RUE DE LA POMPE",
) -> dict[str, Any]:
    return {
        "NUM_DAU": permit_id,
        "TYPE_DAU": "PC",
        "ETAT_DAU": etat,
        "DPC_DERN": dpc_dern,
        "DPC_AUT": "2026-09",
        "DATE_REELLE_AUTORISATION": auth_date,
        "DATE_REELLE_DOC": doc_date,
        "DATE_REELLE_DAACT": daact_date,
        "NB_LGT_TOT_CREES": nb_lgt,
        "SURF_HAB_CREEE": surf_hab,
        "SUPERFICIE_TERRAIN": 1250,
        "REC_ARCHI": True,
        "REG_CODE": "11",
        "REG_LIBELLE": "Île-de-France",
        "DEP_CODE": dep_code,
        "DEP_LIBELLE": "Paris",
        "COMM": comm_code,
        "ADR_CODPOST_TER": postal_code,
        "ADR_LOCALITE_TER": localite,
        "ADR_LIBVOIE_TER": adresse,
        "DENOM_DEM": denom,
        "SIREN_DEM": siren,
        "SIRET_DEM": f"{siren}00019" if siren else None,
    }


def test_coerce_csv_row_types_by_dataset() -> None:
    registry = DictionaryRegistry()

    log_row = coerce_csv_row(
        registry,
        "logements",
        {
            "NUM_DAU": "PC07511626V0001",
            "COMM": "01053",
            "ETAT_DAU": "5",
            "NB_LGT_TOT_CREES": "24",
            "SURF_HAB_CREEE": "1420.0",
            "SUPERFICIE_TERRAIN": "950.5",
            "REC_ARCHI": "true",
            "DPC_DERN": "2026-10",
            "DATE_REELLE_DOC": "2026-10-08",
            "DATE_REELLE_DAACT": "",
        },
    )
    assert log_row["NUM_DAU"] == "PC07511626V0001"
    assert log_row["COMM"] == "01053"
    assert log_row["ETAT_DAU"] == 5 and isinstance(log_row["ETAT_DAU"], int)
    assert log_row["NB_LGT_TOT_CREES"] == 24
    assert log_row["SURF_HAB_CREEE"] == 1420
    assert log_row["SUPERFICIE_TERRAIN"] == pytest.approx(950.5)
    assert log_row["REC_ARCHI"] is True
    assert log_row["DATE_REELLE_DAACT"] is None

    dem_row = coerce_csv_row(
        registry,
        "demolir",
        {
            "NUM_PD": "PD069123260001",
            "ETAT_PD": "2",
            "DPC_DERN": "202610",
            "EMPRISE_SOL_SUPPRIMEE": "185",
        },
    )
    assert dem_row["DPC_DERN"] == 202610 and isinstance(dem_row["DPC_DERN"], int)
    assert dem_row["ETAT_PD"] == 2
    assert dem_row["EMPRISE_SOL_SUPPRIMEE"] == 185


def test_enumerate_dpc_months_cross_year_and_integer() -> None:
    assert enumerate_dpc_months("2026-10", "2026-11", False) == ["2026-11"]
    assert enumerate_dpc_months("2026-10", "2027-02", False) == [
        "2026-11",
        "2026-12",
        "2027-01",
        "2027-02",
    ]
    assert enumerate_dpc_months(202612, 202702, True) == ["202701", "202702"]
    assert enumerate_dpc_months("2026-10", "2026-10", False) == ["2026-10"]
    assert enumerate_dpc_months(None, "2026-11", False) == ["2026-11"]
    assert len(enumerate_dpc_months("2026-01", "2026-12", False)) == 6


def test_compute_row_diff_new_updated_tags_and_numeric_equivalence() -> None:
    registry = DictionaryRegistry()

    new_only = _base_logement_row("PC07511626V0100", nb_lgt=15, surf_hab=1120)
    diff_new = compute_row_diff(registry, "logements", None, new_only)
    assert diff_new["change_type"] == "new"
    assert diff_new["update_tags"] == []
    assert diff_new["changed_count"] == 0
    assert diff_new["etat_prev_code"] is None
    assert "Nouveau dossier" in diff_new["change_summary"]
    assert "15 lgts" in diff_new["change_summary"]

    # Équivalence numérique/booléenne : seul DPC_DERN change
    old_eq = {**_base_logement_row("PC07511626V0101", dpc_dern="2026-09", surf_hab=840.0), "IND_ANNULATION": None}
    new_eq = {**_base_logement_row("PC07511626V0101", dpc_dern="2026-10", surf_hab="840"), "IND_ANNULATION": ""}
    diff_eq = compute_row_diff(registry, "logements", old_eq, new_eq)
    assert diff_eq["change_type"] == "updated"
    assert diff_eq["changed_count"] == 1
    assert diff_eq["changed_fields"][0]["col"] == "DPC_DERN"
    assert diff_eq["update_tags"] == ["autre"]

    # Transitions multi-tags complètes (etat + doc + daact + volumes + demandeur)
    old_multi = _base_logement_row(
        "PC07511626V0102",
        etat=2,
        dpc_dern="2026-09",
        doc_date=None,
        daact_date=None,
        nb_lgt=10,
        surf_hab=700,
        siren="552081317",
    )
    new_multi = _base_logement_row(
        "PC07511626V0102",
        etat=6,
        dpc_dern="2026-10",
        doc_date="2026-10-05",
        daact_date="2026-10-22",
        nb_lgt=14,
        surf_hab=980,
        siren="880123456",
        denom="SCCV NOUVELLE HORIZON",
    )
    diff_multi = compute_row_diff(registry, "logements", old_multi, new_multi)
    assert diff_multi["change_type"] == "updated"
    assert diff_multi["etat_prev_code"] == 2
    assert diff_multi["update_tags"] == ["etat", "doc", "daact", "volumes", "demandeur"]
    assert diff_multi["changed_fields"][0]["col"] == "ETAT_DAU"

    # Annulation explicite : ETAT_DAU == 4
    old_cancel = _base_logement_row("PC07511626V0103", etat=2, dpc_dern="2026-09")
    new_cancel = _base_logement_row("PC07511626V0103", etat=4, dpc_dern="2026-10")
    diff_cancel = compute_row_diff(registry, "logements", old_cancel, new_cancel)
    assert set(["etat", "annulation"]).issubset(set(diff_cancel["update_tags"]))


@pytest.mark.asyncio
async def test_updates_store_atomic_replace_filters_and_facets(tmp_path: Path) -> None:
    registry = DictionaryRegistry()
    store = UpdatesStore(tmp_path / "updates.db")

    await store.upsert_run(
        {
            "millesime": "2026-11",
            "prev_millesime": "2026-10",
            "date_diffusion": "2026-11-27",
            "prev_date_diffusion": "2026-10-28",
            "target_dpc": {"logements": ["2026-10"], "locaux": ["2026-10"]},
            "status": "completed",
            "started_at": "2026-11-28T08:00:00+00:00",
            "completed_at": "2026-11-28T08:01:00+00:00",
            "total_count": 3,
            "new_count": 2,
            "updated_count": 1,
            "dataset_stats": {
                "logements": {"total": 2, "new": 1, "updated": 1},
                "locaux": {"total": 1, "new": 1, "updated": 0},
            },
        }
    )

    rec_stale = build_update_record(
        registry,
        millesime="2026-11",
        prev_millesime="2026-10",
        dataset="logements",
        old_row=None,
        new_row=_base_logement_row("PC_STALE", auth_date="2026-10-01"),
    )
    await store.replace_dataset_updates("2026-11", "logements", [rec_stale])

    rec_log_new = build_update_record(
        registry,
        millesime="2026-11",
        prev_millesime="2026-10",
        dataset="logements",
        old_row=None,
        new_row=_base_logement_row(
            "PC07511626V0001",
            auth_date="2026-10-20",
            nb_lgt=20,
            surf_hab=1400,
            siren="552081317",
            denom="NEXITY PROMOTION",
        ),
    )
    rec_log_upd = build_update_record(
        registry,
        millesime="2026-11",
        prev_millesime="2026-10",
        dataset="logements",
        old_row=_base_logement_row(
            "PC06912326V0002",
            etat=2,
            dpc_dern="2026-09",
            auth_date="2026-07-10",
            nb_lgt=4,
            surf_hab=320,
            siren=None,
            denom=None,
            dep_code="69",
            comm_code="69123",
            postal_code="69003",
            localite="LYON 3E",
            adresse="45 COURS GAMBETTA",
        ),
        new_row=_base_logement_row(
            "PC06912326V0002",
            etat=5,
            dpc_dern="2026-10",
            auth_date="2026-07-10",
            doc_date="2026-10-12",
            nb_lgt=4,
            surf_hab=320,
            siren=None,
            denom=None,
            dep_code="69",
            comm_code="69123",
            postal_code="69003",
            localite="LYON 3E",
            adresse="45 COURS GAMBETTA",
        ),
    )
    # Remplacement atomique : PC_STALE doit disparaître, locaux reste intact
    rec_loc_new = build_update_record(
        registry,
        millesime="2026-11",
        prev_millesime="2026-10",
        dataset="locaux",
        old_row=None,
        new_row={
            "NUM_DAU": "PC07511626V9001",
            "TYPE_DAU": "PC",
            "ETAT_DAU": 2,
            "DPC_DERN": "2026-10",
            "DATE_REELLE_AUTORISATION": "2026-10-18",
            "SURF_LOC_CREEE": 2200,
            "DEP_CODE": "75",
            "COMM": "75116",
            "ADR_CODPOST_TER": "75016",
            "ADR_LOCALITE_TER": "PARIS 16",
            "DENOM_DEM": "FONCIERE TERTIAIRE",
            "SIREN_DEM": "443061841",
        },
    )
    await store.replace_dataset_updates("2026-11", "locaux", [rec_loc_new])
    await store.replace_dataset_updates("2026-11", "logements", [rec_log_new, rec_log_upd])

    summary = await store.get_summary("2026-11")
    assert summary["total"] == 3
    assert summary["new_count"] == 2
    assert summary["updated_count"] == 1
    assert summary["companies_count"] == 2
    assert summary["sum_logements"] == 24
    assert summary["sum_surface_m2"] == pytest.approx(3920.0)
    assert summary["by_tag"]["doc"] == 1
    assert summary["by_tag"]["etat"] == 1

    # Filtres & facettes
    res_all = await store.query_updates(millesime="2026-11", sort_by="-surface")
    assert res_all["total"] == 3
    assert res_all["items"][0]["permit_id"] == "PC07511626V9001"
    assert res_all["dataset_counts"] == {"logements": 2, "locaux": 1, "amenager": 0, "demolir": 0}
    assert res_all["change_type_counts"] == {"new": 2, "updated": 1}
    assert res_all["tag_counts"]["doc"] == 1

    res_doc = await store.query_updates(millesime="2026-11", update_tags=["doc"])
    assert res_doc["total"] == 1
    assert res_doc["items"][0]["permit_id"] == "PC06912326V0002"
    # La facette dataset_counts s'adapte mais change_type reste cohérent
    assert res_doc["change_type_counts"] == {"new": 0, "updated": 1}

    res_siren = await store.query_updates(
        millesime="2026-11", q="443 061 841", q_mode="siren", companies_only=True
    )
    assert res_siren["total"] == 1
    assert res_siren["items"][0]["permit_id"] == "PC07511626V9001"

    res_addr = await store.query_updates(millesime="2026-11", q="GAMBETTA", q_mode="address")
    assert res_addr["total"] == 1
    assert res_addr["items"][0]["postal_code"] == "69003"


def test_updates_service_sync_and_api_routes(tmp_path: Path) -> None:
    registry = DictionaryRegistry()
    store = UpdatesStore(tmp_path / "api_updates.db")

    csv_new_row = {
        "NUM_DAU": "PC07511626V0011",
        "TYPE_DAU": "PC",
        "ETAT_DAU": "2",
        "DPC_DERN": "2026-10",
        "DPC_AUT": "2026-10",
        "DATE_REELLE_AUTORISATION": "2026-10-15",
        "NB_LGT_TOT_CREES": "18",
        "SURF_HAB_CREEE": "1250",
        "SUPERFICIE_TERRAIN": "900",
        "REC_ARCHI": "true",
        "REG_CODE": "11",
        "REG_LIBELLE": "Île-de-France",
        "DEP_CODE": "75",
        "DEP_LIBELLE": "Paris",
        "COMM": "75116",
        "ADR_CODPOST_TER": "75016",
        "ADR_LOCALITE_TER": "PARIS 16",
        "ADR_LIBVOIE_TER": "10 AVENUE FOCH",
        "DENOM_DEM": "SCCV FOCH",
        "SIREN_DEM": "552081317",
    }
    csv_upd_new_row = {
        "NUM_DAU": "PC07511626V0022",
        "TYPE_DAU": "PC",
        "ETAT_DAU": "5",
        "DPC_DERN": "2026-10",
        "DPC_AUT": "2026-08",
        "DATE_REELLE_AUTORISATION": "2026-08-05",
        "DATE_REELLE_DOC": "2026-10-09",
        "NB_LGT_TOT_CREES": "8",
        "SURF_HAB_CREEE": "610",
        "SUPERFICIE_TERRAIN": "520",
        "REC_ARCHI": "true",
        "REG_CODE": "11",
        "REG_LIBELLE": "Île-de-France",
        "DEP_CODE": "75",
        "DEP_LIBELLE": "Paris",
        "COMM": "75116",
        "ADR_CODPOST_TER": "75016",
        "ADR_LOCALITE_TER": "PARIS 16",
        "ADR_LIBVOIE_TER": "24 RUE VICTOR HUGO",
        "DENOM_DEM": "PROMOTEUR ALPHA",
        "SIREN_DEM": "443061841",
    }
    csv_upd_prev_row = {
        **csv_upd_new_row,
        "ETAT_DAU": "2",
        "DPC_DERN": "2026-09",
        "DATE_REELLE_DOC": "",
    }

    fake_client = _FakeUpdatesSDESClient(
        millesimes=["2026-11", "2026-10"],
        max_dpc_by_key={
            ("logements", "2026-11"): "2026-10",
            ("logements", "2026-10"): "2026-09",
        },
        csv_by_key={
            ("logements", "2026-11", "dpc"): [csv_new_row, csv_upd_new_row],
            ("logements", "2026-10", "ids"): [csv_upd_prev_row],
        },
    )
    fake_service = UpdatesService(
        client=fake_client, registry=registry, store=store, inpi_client=None
    )

    with TestClient(app) as client:
        orig_store = app.state.updates_store
        orig_service = app.state.updates_service
        app.state.updates_store = store
        app.state.updates_service = fake_service
        try:
            # Pré-remplissage synchrone contrôlé avant les requêtes HTTP
            import asyncio

            run = asyncio.run(fake_service.sync_millesime_blocking("2026-11", "2026-10"))
            assert run["status"] == "completed"
            assert run["total_count"] == 2
            assert run["new_count"] == 1
            assert run["updated_count"] == 1

            page_resp = client.get("/suivi-actualisation")
            assert page_resp.status_code == 200
            assert "no-cache" in page_resp.headers.get("cache-control", "").lower()
            assert "Suivi actualisation" in page_resp.text

            status_resp = client.get("/api/updates/status")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            assert status_data["pending_transition"] is None
            assert status_data["runs"][0]["millesime"] == "2026-11"
            assert status_data["tag_labels"] == TAG_LABELS

            sum_resp = client.get("/api/updates/summary?millesime=2026-11")
            assert sum_resp.status_code == 200
            assert sum_resp.json()["total"] == 2
            assert sum_resp.json()["by_tag"]["doc"] == 1

            list_resp = client.get(
                "/api/updates/projects?millesime=2026-11&change_type=updated&update_tags=doc"
            )
            assert list_resp.status_code == 200
            items = list_resp.json()["items"]
            assert len(items) == 1
            assert items[0]["permit_id"] == "PC07511626V0022"
            assert items[0]["etat_prev_code"] == 2

            bad_resp = client.get("/api/updates/projects?page_size=25")
            assert bad_resp.status_code == 400

            detail_resp = client.get("/api/updates/projects/2026-11/logements/PC07511626V0022")
            assert detail_resp.status_code == 200
            detail = detail_resp.json()
            assert detail["summary"]["commune_name"] == "Paris 16e Arrondissement"
            assert detail["update_diff"]["change_type"] == "updated"
            assert detail["update_diff"]["etat_prev_code"] == 2
            changed_cols = [f["col"] for f in detail["update_diff"]["changed_fields"]]
            assert "ETAT_DAU" in changed_cols and "DATE_REELLE_DOC" in changed_cols

            csv_resp = client.get("/api/updates/export.csv?millesime=2026-11")
            assert csv_resp.status_code == 200
            assert csv_resp.text.startswith("\ufeff")
            assert "PC07511626V0011" in csv_resp.text
            assert "PC07511626V0022" in csv_resp.text
        finally:
            app.state.updates_store = orig_store
            app.state.updates_service = orig_service
