"""Regroupement officiel et bijectif des 180 colonnes Sitadel en 10 catégories métier."""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class CategoryDef:
    """Définition d'une catégorie métier pour les filtres avancés et la fiche projet."""

    id: str
    label: str
    description: str
    order: int
    columns: tuple[str, ...]


CATEGORIES: Final[tuple[CategoryDef, ...]] = (
    CategoryDef(
        id="identification",
        label="Identification & Procédure",
        description="Numéro d'enregistrement, type d'autorisation, état d'avancement, architecte et zone opératoire.",
        order=1,
        columns=(
            "NUM_DAU",
            "NUM_PA",
            "NUM_PD",
            "TYPE_DAU",
            "ETAT_DAU",
            "ETAT_PA",
            "ETAT_PD",
            "AN_DEPOT",
            "REC_ARCHI",
            "ZONE_OP",
        ),
    ),
    CategoryDef(
        id="localisation",
        label="Localisation & Adresse du terrain",
        description="Région, département, code commune INSEE au dépôt et adresse complète du lieu des travaux.",
        order=2,
        columns=(
            "REG_CODE",
            "REG_LIBELLE",
            "DEP_CODE",
            "DEP_LIBELLE",
            "COMM",
            "ADR_NUM_TER",
            "ADR_LIBVOIE_TER",
            "ADR_LIEUDIT_TER",
            "ADR_LOCALITE_TER",
            "ADR_CODPOST_TER",
        ),
    ),
    CategoryDef(
        id="calendrier",
        label="Calendrier & Suivi Sitadel",
        description="Dates réelles (dépôt, autorisation, ouverture de chantier, achèvement) et dates de prise en compte (DPC).",
        order=3,
        columns=(
            "DR_DEPOT",
            "DATE_REELLE_AUTORISATION",
            "DATE_REELLE_DOC",
            "DATE_REELLE_DAACT",
            "DPC_AUT",
            "DPC_DOC",
            "DPC_DERN",
        ),
    ),
    CategoryDef(
        id="demandeur",
        label="Demandeur / Maître d'ouvrage",
        description="Identification des personnes morales (Sirène, NAF/APE) et localisation du demandeur (anonymisé pour les particuliers).",
        order=4,
        columns=(
            "DENOM_DEM",
            "SIREN_DEM",
            "SIRET_DEM",
            "CJ_DEM",
            "APE_DEM",
            "CODPOST_DEM",
            "LOCALITE_DEM",
        ),
    ),
    CategoryDef(
        id="terrain_emprise",
        label="Terrain, Emprise au sol & Énergie",
        description="Superficie du terrain, emprises au sol (avant, créée, supprimée) et indicateur agrivoltaïque / photovoltaïque.",
        order=5,
        columns=(
            "SUPERFICIE_TERRAIN",
            "EMPRISE_SOL_AVANT",
            "EMPRISE_SOL_CREEE",
            "EMPRISE_SOL_SUPPRIMEE",
            "AGRIVOLTAIQUE",
        ),
    ),
    CategoryDef(
        id="caracteristiques_bati",
        label="Nature du projet, Transformations & Bâti",
        description="Nature déclarée et complétée par le SDES, destination principale, transformations et hauteur du bâti.",
        order=6,
        columns=(
            "NATURE_PROJET_DECLAREE",
            "NATURE_PROJET_COMPLETEE",
            "DESTINATION_PRINCIPALE",
            "TYPE_TRANSFO_PRINCIPAL",
            "TYPE_PRINCIP_LOCAUX_TRANSFORMES",
            "I_EXTENSION",
            "I_SURELEVATION",
            "I_NIVSUPP",
            "NB_NIV_MAX",
        ),
    ),
    CategoryDef(
        id="logements_details",
        label="Logements — Typologie, Annexes, Résidences & Financements",
        description="Répartition des logements créés/démolis par type, nombre de pièces, résidences, annexes et prêts aidés.",
        order=7,
        columns=(
            "TYPE_PRINCIP_LOGTS_CREES",
            "UTILISATION",
            "RES_PRINCIP_OU_SECOND",
            "TYP_ANNEXE",
            "I_PISCINE",
            "I_GARAGE",
            "I_VERANDA",
            "I_ABRI_JARDIN",
            "I_AUTRE_ANNEXE",
            "RESIDENCE",
            "RES_PERS_AGEES",
            "RES_ETUDIANTS",
            "RES_TOURISME",
            "RES_HOTEL_SOCIALE",
            "RES_SOCIALE",
            "RES_HANDICAPES",
            "RES_AUTRE",
            "NB_LGT_TOT_CREES",
            "NB_LGT_IND_CREES",
            "NB_LGT_COL_CREES",
            "NB_LGT_INDIV_PURS",
            "NB_LGT_INDIV_GROUPES",
            "NB_LGT_RES",
            "NB_LGT_COL_HORS_RES",
            "NB_LGT_DEMOLIS",
            "NB_LGT_1P",
            "NB_LGT_2P",
            "NB_LGT_3P",
            "NB_LGT_4P",
            "NB_LGT_5P",
            "NB_LGT_6P_PLUS",
            "NB_LGT_PRET_LOC_SOCIAL",
            "NB_LGT_ACC_SOC_HORS_PTZ",
            "NB_LGT_PTZ",
        ),
    ),
    CategoryDef(
        id="surfaces_globales",
        label="Surfaces de plancher — Habitation & Total Locaux",
        description="Surfaces de plancher existantes, créées, issues de transformation, démolies et transformées (habitation et non résidentiel).",
        order=8,
        columns=(
            "SURF_HAB_AVANT",
            "SURF_HAB_CREEE",
            "SURF_HAB_ISSUE_TRANSFO",
            "SURF_HAB_DEMOLIE",
            "SURF_HAB_TRANSFORMEE",
            "SURF_LOC_AVANT",
            "SURF_LOC_CREEE",
            "SURF_LOC_ISSUE_TRANSFO",
            "SURF_LOC_DEMOLIE",
            "SURF_LOC_TRANSFORMEE",
            "SURF_AUTR_TRANSFORMEE",
        ),
    ),
    CategoryDef(
        id="surfaces_destinations",
        label="Locaux non résidentiels — Détail par destination",
        description="Surfaces détaillées par destination/sous-destination (commerce, bureaux, industrie, entrepôt, hôtels, agriculture, service public).",
        order=9,
        columns=(
            "NB_CHAMBRES",
            "TYPE_SERVICE_PUBLIC",
            "SURF_AGR_AVANT",
            "SURF_AGR_CREEE",
            "SURF_AGR_ISSUE_TRANSFO",
            "SURF_AGR_DEMOLIE",
            "SURF_AGR_TRANSFORMEE",
            "SURF_COM_AVANT",
            "SURF_COM_CREEE",
            "SURF_COM_ISSUE_TRANSFO",
            "SURF_COM_DEMOLIE",
            "SURF_COM_TRANSFORMEE",
            "SURF_PUB_AVANT",
            "SURF_PUB_CREEE",
            "SURF_PUB_ISSUE_TRANSFO",
            "SURF_PUB_DEMOLIE",
            "SURF_PUB_TRANSFORMEE",
            "SURF_HEB_AVANT",
            "SURF_HEB_CREEE",
            "SURF_HEB_ISSUE_TRANSFO",
            "SURF_HEB_DEMOLIE",
            "SURF_HEB_TRANSFORMEE",
            "SURF_BUR_AVANT",
            "SURF_BUR_CREEE",
            "SURF_BUR_ISSUE_TRANSFO",
            "SURF_BUR_DEMOLIE",
            "SURF_BUR_TRANSFORMEE",
            "SURF_IND_AVANT",
            "SURF_IND_CREEE",
            "SURF_IND_ISSUE_TRANSFO",
            "SURF_IND_DEMOLIE",
            "SURF_IND_TRANSFORMEE",
            "SURF_ENT_AVANT",
            "SURF_ENT_CREEE",
            "SURF_ENT_ISSUE_TRANSFO",
            "SURF_ENT_DEMOLIE",
            "SURF_ENT_TRANSFORMEE",
        ),
    ),
    CategoryDef(
        id="cadastre",
        label="Références cadastrales",
        description="Jusqu'à 25 couples (section cadastrale, numéro de parcelle) du lieu des travaux.",
        order=10,
        columns=tuple(
            col
            for i in range(1, 26)
            for col in (f"SEC_CADASTRE{i}", f"NUM_CADASTRE{i}")
        ),
    ),
)

COLUMN_TO_CATEGORY: Final[dict[str, str]] = {}
for _cat in CATEGORIES:
    for _col in _cat.columns:
        if _col in COLUMN_TO_CATEGORY:
            raise RuntimeError(f"Colonne dupliquée dans category_map: {_col}")
        COLUMN_TO_CATEGORY[_col] = _cat.id


def get_column_unit(col_name: str) -> str | None:
    """Retourne l'unité métier vérifiée depuis les dictionnaires SDES (.xls)."""
    if col_name == "SUPERFICIE_TERRAIN" or col_name.startswith(("EMPRISE_SOL_", "SURF_")):
        return "m²"
    if col_name.startswith("NB_LGT_"):
        return "logements"
    if col_name == "NB_CHAMBRES":
        return "chambres"
    if col_name == "NB_NIV_MAX":
        return "niveaux"
    return None


def verify_category_coverage(schemas_by_dataset: dict[str, list[str]]) -> None:
    """Vérifie au démarrage que 100 % des colonnes de chaque dataset API sont couvertes."""
    all_api_cols: set[str] = set()
    for ds_name, cols in schemas_by_dataset.items():
        for c in cols:
            all_api_cols.add(c)
            if c not in COLUMN_TO_CATEGORY:
                raise RuntimeError(f"Colonne API non catégorisée dans {ds_name}: {c}")

    extra_in_map = set(COLUMN_TO_CATEGORY.keys()) - all_api_cols
    if extra_in_map:
        raise RuntimeError(f"Colonnes inconnues dans category_map: {sorted(extra_in_map)}")
