"""Configuration officielle Sitadel / SDES DiDo (vérifiée en Phase 0)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

# Racine du projet dédié (sitadel-explorer/)
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
DOCS_SDES_DIR: Final[Path] = PROJECT_ROOT / "docs_sdes"
ATTACHMENTS_DIR: Final[Path] = DOCS_SDES_DIR / "attachments"
API_SPECS_DIR: Final[Path] = DOCS_SDES_DIR / "api_specs"
REFERENTIELS_DIR: Final[Path] = DOCS_SDES_DIR / "referentiels"
FRONTEND_DIR: Final[Path] = PROJECT_ROOT / "frontend"
CACHE_DIR: Final[Path] = PROJECT_ROOT / "backend" / ".cache"
DATA_DIR: Final[Path] = PROJECT_ROOT / "backend" / "data"
UPDATES_DB_PATH: Final[Path] = DATA_DIR / "sitadel_updates.db"
UPDATES_PREV_LOOKUP_BATCH_SIZE: Final[int] = 250
MAP_DB_PATH: Final[Path] = DATA_DIR / "sitadel_map.db"
MAP_ON_DEMAND_HYDRATE_LIMIT: Final[int] = 2500

DIDO_API_BASE: Final[str] = "https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1"
CATALOGUE_BASE: Final[str] = "https://www.statistiques.developpement-durable.gouv.fr/catalogue"
PARENT_DATASET_ID: Final[str] = "6513f0189d7d312c80ec5b5b"

GEOPF_GEOCODE_BASE: Final[str] = "https://data.geopf.fr/geocodage"
ETALAB_CADASTRE_BASE: Final[str] = "https://cadastre.data.gouv.fr/data/etalab-cadastre/latest/geojson/communes"
GEO_API_GOUV_BASE: Final[str] = "https://geo.api.gouv.fr"

ACTIVE_MILLESIME: Final[str] = "2026-11"
AVAILABLE_MILLESIMES: Final[tuple[str, ...]] = ("2026-11", "2026-10")
TEMPORAL_COVERAGE_START: Final[str] = "2013-01-01"
TEMPORAL_COVERAGE_END: Final[str] = "2026-10-31"
YEAR_MIN: Final[int] = 2013
YEAR_MAX: Final[int] = 2026

COG_MILLESIME_REF: Final[str] = "2022"
COG_COMMUNE_MILLESIME: Final[str] = "2024"

# API officielle Registre National des Entreprises (INPI / RNE) via data.gouv.fr
RNE_API_BASE: Final[str] = "https://recherche-entreprises.api.gouv.fr"
MAX_CONCURRENT_RNE_REQUESTS: Final[int] = 4
MIN_RNE_REQUEST_INTERVAL_SECONDS: Final[float] = 0.18
RNE_CACHE_TTL_SECONDS: Final[int] = 86400

# Fichiers des locaux et des parcelles des personnes morales (version unifiée — data.gouv.fr)
FPMU_DATASET_URL: Final[str] = (
    "https://www.data.gouv.fr/datasets/fichiers-des-locaux-et-des-parcelles-des-personnes-morales-version-unifiee/"
)
FPMU_PARCELLES_RESOURCE_ID: Final[str] = "913b0f65-3a22-4049-beb0-c33e5084df79"
FPMU_LOCAUX_RESOURCE_ID: Final[str] = "984539d4-51d4-40e5-afc0-66fac85039b7"
FPMU_PARCELLES_FALLBACK_URL: Final[str] = (
    "https://static.data.gouv.fr/resources/fichiers-des-locaux-et-des-parcelles-des-personnes-morales-version-unifiee/20261117-165448/parcelles-personnes-morales-latest.parquet"
)
FPMU_LOCAUX_FALLBACK_URL: Final[str] = (
    "https://static.data.gouv.fr/resources/fichiers-des-locaux-et-des-parcelles-des-personnes-morales-version-unifiee/20261117-165458/locaux-personnes-morales-latest.parquet"
)
FPMU_PARCELLES_2019_RESOURCE_ID: Final[str] = "be42c48f-37e6-4abc-9be4-744213004b53"
FPMU_PARCELLES_2019_FALLBACK_URL: Final[str] = (
    "https://static.data.gouv.fr/resources/fichiers-des-personnes-morales-unifies/20251028-093051/parcelles-personnes-morales-2019.parquet"
)
FPMU_CACHE_TTL_SECONDS: Final[int] = 7 * 86400

VALID_DIDO_PAGE_SIZES: Final[tuple[int, ...]] = (10, 20, 50, 100)
MAX_CONCURRENT_SDES_REQUESTS: Final[int] = 3
MIN_REQUEST_INTERVAL_SECONDS: Final[float] = 0.05
REQUEST_TIMEOUT_SECONDS: Final[float] = 25.0
MAX_RETRIES: Final[int] = 3

# TTL cache (secondes)
COUNT_CACHE_TTL_SECONDS: Final[int] = 1800
PAGE_CACHE_TTL_SECONDS: Final[int] = 300
DETAIL_CACHE_TTL_SECONDS: Final[int] = 1800
FACET_CACHE_TTL_SECONDS: Final[int] = 1800
COG_CACHE_TTL_SECONDS: Final[int] = 86400

# Fenêtre maximale de scan côté backend lorsqu'une double borne [min, max] est posée sur une même colonne
MAX_DUAL_RANGE_SCAN_PAGES: Final[int] = 6


@dataclass(frozen=True)
class DatasetConfig:
    """Métadonnées statiques vérifiées pour chacun des 4 fichiers Sitadel."""

    key: str
    rid: str
    title: str
    short_label: str
    id_col: str
    etat_col: str
    has_type_dau: bool
    has_doc_daact: bool
    primary_metric_col: str
    primary_metric_label: str
    primary_metric_unit: str
    surface_col: str | None
    dict_filename: str
    metadata_filename: str
    swagger_filename: str
    accent_color: str

    @property
    def catalogue_url(self) -> str:
        return f"{CATALOGUE_BASE}?page=datafile&datafileRid={self.rid}&datafileMillesime={ACTIVE_MILLESIME}"

    @property
    def swagger_url(self) -> str:
        return f"{DIDO_API_BASE}/datafiles/{self.rid}/swagger.json?millesime={ACTIVE_MILLESIME}"

    @property
    def dict_path(self) -> Path:
        return ATTACHMENTS_DIR / self.dict_filename

    @property
    def metadata_path(self) -> Path:
        return API_SPECS_DIR / self.metadata_filename

    @property
    def swagger_path(self) -> Path:
        return API_SPECS_DIR / self.swagger_filename


DATASETS: Final[dict[str, DatasetConfig]] = {
    "logements": DatasetConfig(
        key="logements",
        rid="8b35affb-55fc-4c1f-915b-7750f974446a",
        title="Liste des autorisations d'urbanisme créant des logements",
        short_label="Logements",
        id_col="NUM_DAU",
        etat_col="ETAT_DAU",
        has_type_dau=True,
        has_doc_daact=True,
        primary_metric_col="NB_LGT_TOT_CREES",
        primary_metric_label="Logements créés",
        primary_metric_unit="logements",
        surface_col="SURF_HAB_CREEE",
        dict_filename="dictionnaire-variables-logements-permis-construire-20261027-modification.xls",
        metadata_filename="metadata_logements.json",
        swagger_filename="swagger_logements_2026-11.json",
        accent_color="#2563eb",
    ),
    "locaux": DatasetConfig(
        key="locaux",
        rid="f8f0700f-806c-40a7-83b1-f21cf507e7c4",
        title="Liste des autorisations d'urbanisme créant des locaux non résidentiels",
        short_label="Locaux",
        id_col="NUM_DAU",
        etat_col="ETAT_DAU",
        has_type_dau=True,
        has_doc_daact=True,
        primary_metric_col="SURF_LOC_CREEE",
        primary_metric_label="Surface locaux créée",
        primary_metric_unit="m²",
        surface_col="SURF_LOC_CREEE",
        dict_filename="dictionnaire-variables-locaux-permis-construire-20261027-modification.xls",
        metadata_filename="metadata_locaux.json",
        swagger_filename="swagger_locaux_2026-11.json",
        accent_color="#0f766e",
    ),
    "amenager": DatasetConfig(
        key="amenager",
        rid="96883f50-538b-41f9-a059-c6eb97e6a23a",
        title="Liste des permis d'aménager",
        short_label="Aménagement",
        id_col="NUM_PA",
        etat_col="ETAT_PA",
        has_type_dau=False,
        has_doc_daact=True,
        primary_metric_col="SUPERFICIE_TERRAIN",
        primary_metric_label="Superficie terrain",
        primary_metric_unit="m²",
        surface_col="EMPRISE_SOL_CREEE",
        dict_filename="dictionnaire-variables-permis-amenager-20261027-modification.xls",
        metadata_filename="metadata_amenager.json",
        swagger_filename="swagger_amenager_2026-11.json",
        accent_color="#b45309",
    ),
    "demolir": DatasetConfig(
        key="demolir",
        rid="1a9a2f0c-56fe-4e69-84a7-fbbda2121f02",
        title="Liste des permis de démolir",
        short_label="Démolition",
        id_col="NUM_PD",
        etat_col="ETAT_PD",
        has_type_dau=False,
        has_doc_daact=False,
        primary_metric_col="EMPRISE_SOL_SUPPRIMEE",
        primary_metric_label="Emprise démolie",
        primary_metric_unit="m²",
        surface_col="EMPRISE_SOL_SUPPRIMEE",
        dict_filename="dictionnaire-variables-permis-demolir-20261027-modification.xls",
        metadata_filename="metadata_demolir.json",
        swagger_filename="swagger_demolir_2026-11.json",
        accent_color="#be123c",
    ),
}

DATASET_ORDER: Final[tuple[str, ...]] = ("logements", "locaux", "amenager", "demolir")
