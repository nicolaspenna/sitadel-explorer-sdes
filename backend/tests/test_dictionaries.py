"""Tests unitaires hors-ligne des dictionnaires officiels, catégories (180 cols) et traductions."""

from app.core.config import ACTIVE_MILLESIME, DATASETS
from app.dictionaries.category_map import CATEGORIES, COLUMN_TO_CATEGORY, verify_category_coverage
from app.dictionaries.loader import DictionaryRegistry, repair_display_text


def test_registry_loads_exact_column_counts_and_100_percent_categories():
    reg = DictionaryRegistry()
    assert len(reg.column_order_by_dataset["logements"]) == 142
    assert len(reg.column_order_by_dataset["locaux"]) == 141
    assert len(reg.column_order_by_dataset["amenager"]) == 84
    assert len(reg.column_order_by_dataset["demolir"]) == 81

    # Vérifie que 100 % des 180 colonnes uniques sont couvertes sur les 10 catégories
    verify_category_coverage(reg.column_order_by_dataset)
    assert len(CATEGORIES) == 10
    assert len(COLUMN_TO_CATEGORY) == 180


def test_destination_principale_differs_between_logements_and_locaux():
    reg = DictionaryRegistry()
    log_val2 = reg.translate_value("logements", "DESTINATION_PRINCIPALE", 2)
    loc_val2 = reg.translate_value("locaux", "DESTINATION_PRINCIPALE", 2)
    assert log_val2["code_label"] == "Non résidentiel"
    assert loc_val2["code_label"] == "Hôtels"


def test_undocumented_code_5_and_cj_dem_never_invented():
    reg = DictionaryRegistry()
    code5 = reg.translate_value("logements", "TYPE_PRINCIP_LOCAUX_TRANSFORMES", 5)
    assert "non documenté" in code5["display"].lower()

    cj = reg.translate_value("locaux", "CJ_DEM", 5599)
    assert cj["display"] == "Code 5599"
    assert "non incluse" in (cj["note"] or "").lower()


def test_naf_and_booleans_and_units_translation():
    reg = DictionaryRegistry()
    assert len(reg.naf_codes) == 732
    ape = reg.translate_value("locaux", "APE_DEM", "84.11Z")
    assert "Administration publique générale" in ape["display"]

    archi = reg.translate_value("logements", "REC_ARCHI", True)
    assert archi["display"] == "Oui"

    surf = reg.translate_value("locaux", "SURF_LOC_CREEE", 642)
    assert surf["unit"] == "m²"
    assert surf["display"] == "642 m²"


def test_mojibake_cleanup_graceful():
    assert repair_display_text("PARIS") == "PARIS"
    assert repair_display_text(None) is None
    assert set(DATASETS.keys()) == {"logements", "locaux", "amenager", "demolir"}


def test_num_cadastre_integer_has_no_thousand_space_and_metadata_millesime():
    reg = DictionaryRegistry()
    cad7 = reg.translate_value("locaux", "NUM_CADASTRE7", 1234)
    assert cad7["display"] == "1234"
    payload = reg.get_metadata_payload()
    assert payload["active_millesime"] == ACTIVE_MILLESIME
