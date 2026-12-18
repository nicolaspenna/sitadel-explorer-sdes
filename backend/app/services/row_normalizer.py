"""Normalisation multi-fichiers des lignes DiDo en `ProjectSummary` et clé de tri Python."""

from typing import Any

from app.core.config import DATASETS
from app.core.utils import repair_display_text, to_float, to_int
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.project import ProjectSummary


class _RevStr:
    """Comparateur inverse sûr pour le tri texte descendant (sans arithmétique Unicode)."""

    __slots__ = ("val",)

    def __init__(self, val: str) -> None:
        self.val = val

    def __lt__(self, other: "_RevStr") -> bool:
        return self.val > other.val

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _RevStr) and self.val == other.val


def build_address_line(row: dict[str, Any]) -> str | None:
    """Compose une ligne d'adresse terrain lisible depuis les champs DiDo officiels."""
    num = row.get("ADR_NUM_TER")
    voie = repair_display_text(row.get("ADR_LIBVOIE_TER"))
    lieudit = repair_display_text(row.get("ADR_LIEUDIT_TER"))
    parts: list[str] = []
    if num and voie:
        parts.append(f"{num} {voie}")
    elif voie:
        parts.append(str(voie))
    if lieudit and (not voie or str(lieudit).lower() not in str(voie).lower()):
        parts.append(str(lieudit))
    return ", ".join(parts) if parts else None


def normalize_row(
    registry: DictionaryRegistry, dataset: str, row: dict[str, Any]
) -> ProjectSummary:
    """Transforme une ligne brute DiDo en `ProjectSummary` normalisé multi-fichiers."""
    cfg = DATASETS[dataset]
    permit_id = str(row.get(cfg.id_col) or "")
    etat_code = to_int(row.get(cfg.etat_col))
    etat_trans = registry.translate_value(dataset, cfg.etat_col, etat_code)

    permit_type = (
        row.get("TYPE_DAU")
        if cfg.has_type_dau
        else ("PA" if dataset == "amenager" else "PD")
    )
    if cfg.has_type_dau:
        type_trans = registry.translate_value(dataset, "TYPE_DAU", permit_type)
        permit_type_label = type_trans["display"] if not type_trans["is_empty"] else None
    else:
        permit_type_label = cfg.title

    nature_code = to_int(row.get("NATURE_PROJET_COMPLETEE"))
    nature_label = (
        registry.translate_value(dataset, "NATURE_PROJET_COMPLETEE", nature_code)["display"]
        if nature_code is not None
        else None
    )

    dest_code = to_int(row.get("DESTINATION_PRINCIPALE"))
    dest_label = (
        registry.translate_value(dataset, "DESTINATION_PRINCIPALE", dest_code)["display"]
        if dest_code is not None
        else None
    )

    zone_code = to_int(row.get("ZONE_OP"))
    zone_label = (
        registry.translate_value(dataset, "ZONE_OP", zone_code)["display"]
        if zone_code is not None
        else None
    )

    denom = repair_display_text(row.get("DENOM_DEM"))
    raw_siren = row.get("SIREN_DEM")
    siren = str(raw_siren).strip() if raw_siren not in (None, "") else None
    raw_siret = row.get("SIRET_DEM")
    siret = str(raw_siret).strip() if raw_siret not in (None, "") else None
    raw_ape = row.get("APE_DEM")
    ape = str(raw_ape).strip() if raw_ape not in (None, "") else None
    ape_label = registry.naf_codes[ape].label if ape and ape in registry.naf_codes else None
    raw_cj = row.get("CJ_DEM")
    cj_code = str(raw_cj).strip() if raw_cj not in (None, "") else None
    raw_cp_dem = row.get("CODPOST_DEM")
    cp_dem = str(raw_cp_dem).strip() if raw_cp_dem not in (None, "") else None
    loc_dem = repair_display_text(row.get("LOCALITE_DEM"))

    rec_raw = row.get("REC_ARCHI")
    if rec_raw in (None, ""):
        rec_archi: bool | None = None
    elif isinstance(rec_raw, bool):
        rec_archi = rec_raw
    else:
        rec_archi = str(rec_raw).strip().lower() == "true"

    sec1 = str(row.get("SEC_CADASTRE1") or "").strip()
    num1 = str(row.get("NUM_CADASTRE1") or "").strip()
    cadastre_1 = f"{sec1} {num1}".strip() or None

    surf_val = to_float(row.get(cfg.surface_col)) if cfg.surface_col else None
    surf_demolie = (
        to_float(row.get("SURF_HAB_DEMOLIE"))
        if dataset == "logements"
        else (to_float(row.get("SURF_LOC_DEMOLIE")) if dataset == "locaux" else None)
    )

    surf_label = (
        "Surface habitation créée"
        if dataset == "logements"
        else "Surface locaux créée"
        if dataset == "locaux"
        else "Emprise au sol créée"
        if dataset == "amenager"
        else "Emprise au sol supprimée"
    )

    return ProjectSummary(
        dataset=dataset,
        dataset_label=cfg.short_label,
        accent_color=cfg.accent_color,
        permit_id=permit_id,
        permit_type=permit_type,
        permit_type_label=permit_type_label,
        etat_code=etat_code,
        etat_label=etat_trans["display"],
        auth_date=row.get("DATE_REELLE_AUTORISATION"),
        depot_date=row.get("DR_DEPOT"),
        doc_date=row.get("DATE_REELLE_DOC"),
        daact_date=row.get("DATE_REELLE_DAACT"),
        an_depot=to_int(row.get("AN_DEPOT")),
        reg_code=row.get("REG_CODE"),
        reg_label=row.get("REG_LIBELLE"),
        dep_code=row.get("DEP_CODE"),
        dep_label=row.get("DEP_LIBELLE"),
        comm_code=row.get("COMM"),
        localite=repair_display_text(row.get("ADR_LOCALITE_TER")),
        postal_code=row.get("ADR_CODPOST_TER"),
        address_line=build_address_line(row),
        applicant_name=denom,
        applicant_siren=siren,
        applicant_siret=siret,
        applicant_ape=ape,
        applicant_ape_label=ape_label,
        applicant_cj=cj_code,
        applicant_postal_code=cp_dem,
        applicant_localite=loc_dem,
        is_anonymized_applicant=not any((denom, siren, siret)),
        rec_archi=rec_archi,
        agrivoltaique=to_int(row.get("AGRIVOLTAIQUE")),
        cadastre_parcel_1=cadastre_1,
        nature_code=nature_code,
        nature_label=nature_label,
        destination_code=dest_code,
        destination_label=dest_label,
        zone_op_code=zone_code,
        zone_op_label=zone_label,
        nb_logements=to_int(row.get("NB_LGT_TOT_CREES")) if dataset == "logements" else None,
        nb_logements_ind=to_int(row.get("NB_LGT_IND_CREES")) if dataset == "logements" else None,
        nb_logements_col=to_int(row.get("NB_LGT_COL_CREES")) if dataset == "logements" else None,
        nb_logements_demolis=to_int(row.get("NB_LGT_DEMOLIS")) if dataset == "logements" else None,
        surface_principale=surf_val,
        surface_principale_label=surf_label,
        surface_demolie=surf_demolie,
        superficie_terrain=to_float(row.get("SUPERFICIE_TERRAIN")),
        emprise_sol_creee=to_float(row.get("EMPRISE_SOL_CREEE")),
        emprise_sol_supprimee=to_float(row.get("EMPRISE_SOL_SUPPRIMEE")),
        nb_niv_max=to_int(row.get("NB_NIV_MAX")),
    )


def project_sort_key(item: ProjectSummary, sort_by: str) -> tuple[int, Any]:
    """Construit une clé de tri Python cohérente avec `map_order_by` (valeurs nulles en fin)."""
    desc = sort_by.startswith("-")
    field = sort_by.lstrip("-")
    val: Any = None
    if field == "auth_date":
        val = item.auth_date
    elif field == "surface":
        val = (
            item.surface_principale
            if item.surface_principale is not None
            else item.superficie_terrain
        )
    elif field == "logements":
        val = item.nb_logements
    elif field == "terrain":
        val = item.superficie_terrain
    elif field == "commune":
        val = (item.localite or item.comm_code or "").lower() or None
    elif field == "permit_id":
        val = item.permit_id or None
    elif field == "etat":
        val = item.etat_code

    if val is None:
        return (1, "")
    if isinstance(val, (int, float)):
        return (0, -val if desc else val)
    return (0, _RevStr(str(val)) if desc else str(val))
