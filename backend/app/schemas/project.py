"""Modèles typés de réponse (vignettes/lignes, histogrammes, fiche complète)."""

from typing import Any
from pydantic import BaseModel


class ProjectSummary(BaseModel):
    """Résumé normalisé multi-fichiers pour vues Vignettes, Lignes et Grouper par."""

    dataset: str
    dataset_label: str
    accent_color: str
    permit_id: str
    permit_type: str | None = None
    permit_type_label: str | None = None
    etat_code: int | None = None
    etat_label: str
    auth_date: str | None = None
    depot_date: str | None = None
    doc_date: str | None = None
    daact_date: str | None = None
    an_depot: int | None = None
    reg_code: str | None = None
    reg_label: str | None = None
    dep_code: str | None = None
    dep_label: str | None = None
    comm_code: str | None = None
    commune_name: str | None = None
    localite: str | None = None
    postal_code: str | None = None
    address_line: str | None = None
    applicant_name: str | None = None
    applicant_siren: str | None = None
    applicant_siret: str | None = None
    applicant_ape: str | None = None
    applicant_ape_label: str | None = None
    applicant_cj: str | None = None
    applicant_postal_code: str | None = None
    applicant_localite: str | None = None
    is_anonymized_applicant: bool = False
    rec_archi: bool | None = None
    agrivoltaique: int | None = None
    cadastre_parcel_1: str | None = None
    nature_code: int | None = None
    nature_label: str | None = None
    destination_code: int | None = None
    destination_label: str | None = None
    zone_op_code: int | None = None
    zone_op_label: str | None = None
    nb_logements: int | None = None
    nb_logements_ind: int | None = None
    nb_logements_col: int | None = None
    nb_logements_demolis: int | None = None
    surface_principale: float | None = None
    surface_principale_label: str | None = None
    surface_demolie: float | None = None
    superficie_terrain: float | None = None
    emprise_sol_creee: float | None = None
    emprise_sol_supprimee: float | None = None
    nb_niv_max: int | None = None


class SearchResponse(BaseModel):
    """Réponse paginée de recherche Sitadel."""

    total: int
    total_is_approximate: bool = False
    page: int
    page_size: int
    total_pages: int
    datasets: list[str]
    dataset_counts: dict[str, int]
    items: list[ProjectSummary]
    warnings: list[str] = []


class BarBucket(BaseModel):
    """Barre verticale d'histogramme (année ou mois)."""

    key: str
    label: str
    count: int


class FacetOption(BaseModel):
    """Option à cocher façon Parking-Moto avec compteur en direct."""

    value: str
    label: str
    count: int | None = None


class FacetGroup(BaseModel):
    """Groupe de facettes pour la barre latérale."""

    key: str
    label: str
    options: list[FacetOption]


class HistogramsResponse(BaseModel):
    """Compteurs d'histogrammes verticaux (années, mois) et facettes latérales."""

    datasets: list[str]
    total: int
    years: list[BarBucket]
    month_target_year: int
    months: list[BarBucket]
    facets: list[FacetGroup]


class DetailField(BaseModel):
    """Champ exhaustif d'une fiche projet avec traduction officielle et traçabilité."""

    name: str
    label: str
    raw_value: Any
    display_value: str
    code_label: str | None = None
    unit: str | None = None
    is_empty: bool
    api_type: str
    observations: str | None = None
    origine: str | None = None
    note: str | None = None


class DetailCategoryBlock(BaseModel):
    """Bloc catégorisé de la fiche exhaustive."""

    id: str
    label: str
    description: str
    filled_count: int
    total_count: int
    fields: list[DetailField]


class ProjectDetail(BaseModel):
    """Fiche complète et fiche synthèse mode agent d'une autorisation Sitadel."""

    summary: ProjectSummary
    total_columns: int
    filled_columns: int
    kpis: list[dict[str, Any]]
    synthesis_title: str
    synthesis_paragraphs: list[str]
    timeline: list[dict[str, Any]]
    applicant: dict[str, Any]
    cadastral_parcels: list[dict[str, str]]
    categories: list[DetailCategoryBlock]
    mixed_permit_sibling: dict[str, Any] | None = None
    company_governance: dict[str, Any] | None = None
    location_map: dict[str, Any]
    traceability: dict[str, Any]
    agent_markdown: str
    raw_api_row: dict[str, Any]
