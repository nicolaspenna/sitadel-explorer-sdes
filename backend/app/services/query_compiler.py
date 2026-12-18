"""Compilateur de filtres DiDo, projection de colonnes et mapping de tri."""

import datetime as dt
import re
from typing import Any, Callable

from app.core.config import DATASETS, MAX_DUAL_RANGE_SCAN_PAGES
from app.core.exceptions import SDESValidationError
from app.core.utils import to_float
from app.dictionaries.loader import ColumnMeta, DictionaryRegistry
from app.schemas.filters import AdvancedColumnFilter, ProjectSearchParams

_PERMIT_ID_RE = re.compile(r"^\d{5,6}[A-Za-z0-9]{2,8}$")

SUMMARY_CANDIDATE_COLS: tuple[str, ...] = (
    "REG_CODE",
    "REG_LIBELLE",
    "DEP_CODE",
    "DEP_LIBELLE",
    "COMM",
    "TYPE_DAU",
    "NUM_DAU",
    "NUM_PA",
    "NUM_PD",
    "ETAT_DAU",
    "ETAT_PA",
    "ETAT_PD",
    "DATE_REELLE_AUTORISATION",
    "DATE_REELLE_DOC",
    "DATE_REELLE_DAACT",
    "AN_DEPOT",
    "DR_DEPOT",
    "DPC_AUT",
    "DPC_DOC",
    "DPC_DERN",
    "APE_DEM",
    "DENOM_DEM",
    "SIREN_DEM",
    "SIRET_DEM",
    "CJ_DEM",
    "CODPOST_DEM",
    "LOCALITE_DEM",
    "ADR_NUM_TER",
    "ADR_LIBVOIE_TER",
    "ADR_LIEUDIT_TER",
    "ADR_LOCALITE_TER",
    "ADR_CODPOST_TER",
    "SEC_CADASTRE1",
    "NUM_CADASTRE1",
    "AGRIVOLTAIQUE",
    "EMPRISE_SOL_CREEE",
    "EMPRISE_SOL_SUPPRIMEE",
    "SUPERFICIE_TERRAIN",
    "ZONE_OP",
    "NATURE_PROJET_COMPLETEE",
    "DESTINATION_PRINCIPALE",
    "REC_ARCHI",
    "NB_NIV_MAX",
    "NB_CHAMBRES",
    "NB_LGT_TOT_CREES",
    "NB_LGT_IND_CREES",
    "NB_LGT_COL_CREES",
    "NB_LGT_DEMOLIS",
    "SURF_HAB_CREEE",
    "SURF_HAB_DEMOLIE",
    "SURF_LOC_CREEE",
    "SURF_LOC_DEMOLIE",
)


def summary_columns_for(
    registry: DictionaryRegistry,
    dataset: str,
    extra_cols: set[str] | None = None,
) -> list[str]:
    """Retourne les colonnes de projection à demander à `/page` pour ce fichier."""
    valid = registry.columns_by_dataset[dataset]
    cols = [c for c in SUMMARY_CANDIDATE_COLS if c in valid]
    if extra_cols:
        for c in sorted(extra_cols):
            if c in valid and c not in cols:
                cols.append(c)
    return cols


def _validate_range_bound(
    col_name: str, raw_bound: str | int | float, is_date: bool
) -> float | str:
    if is_date:
        text = str(raw_bound).strip()
        try:
            dt.date.fromisoformat(text)
        except ValueError as exc:
            raise SDESValidationError(
                f"Borne de date invalide pour '{col_name}' : '{raw_bound}'."
            ) from exc
        return text
    num = to_float(raw_bound)
    if num is None:
        raise SDESValidationError(
            f"Borne numérique invalide pour '{col_name}' : '{raw_bound}'."
        )
    return num


def _make_lower_predicate(
    col_name: str, bound_val: float | str, is_date: bool
) -> Callable[[dict[str, Any]], bool]:
    if is_date:
        lo_str = str(bound_val)

        def _pred_date_lo(r: dict[str, Any]) -> bool:
            val = r.get(col_name)
            return val is not None and str(val) != "" and str(val) >= lo_str

        return _pred_date_lo

    lo_num = float(bound_val)

    def _pred_num_lo(r: dict[str, Any]) -> bool:
        fv = to_float(r.get(col_name))
        return fv is not None and fv >= lo_num

    return _pred_num_lo


def _make_upper_predicate(
    col_name: str, bound_val: float | str, is_date: bool
) -> Callable[[dict[str, Any]], bool]:
    if is_date:
        hi_str = str(bound_val)

        def _pred_date_hi(r: dict[str, Any]) -> bool:
            val = r.get(col_name)
            return val is not None and str(val) != "" and str(val) <= hi_str

        return _pred_date_hi

    hi_num = float(bound_val)

    def _pred_num_hi(r: dict[str, Any]) -> bool:
        fv = to_float(r.get(col_name))
        return fv is not None and fv <= hi_num

    return _pred_num_hi


def _compile_adv_range(
    col_name: str,
    col_meta: ColumnMeta,
    flt: AdvancedColumnFilter,
    dido_filters: dict[str, str],
    post_predicates: list[Callable[[dict[str, Any]], bool]],
    warnings: list[str],
) -> bool:
    """Compile un filtre avancé par plage [min, max] et retourne `needs_bounded_scan`."""
    is_date = col_meta.api_type == "date"
    lo_val = _validate_range_bound(col_name, flt.min, is_date) if flt.min is not None else None
    hi_val = _validate_range_bound(col_name, flt.max, is_date) if flt.max is not None else None

    if lo_val is not None and hi_val is not None:
        if (str(lo_val) > str(hi_val)) if is_date else (float(lo_val) > float(hi_val)):
            raise SDESValidationError(
                f"Plage inversée pour '{col_name}' : min ({flt.min}) > max ({flt.max})."
            )

    can_range_in_dido = "gte" in col_meta.filters and col_name not in dido_filters
    if can_range_in_dido:
        if lo_val is not None and hi_val is not None:
            dido_filters[col_name] = f"gte:{flt.min}"
            post_predicates.append(_make_upper_predicate(col_name, hi_val, is_date))
            warnings.append(
                f"Filtre avancé plage sur {col_name} : borne haute appliquée côté serveur."
            )
            return True
        if lo_val is not None:
            dido_filters[col_name] = f"gte:{flt.min}"
            return False
        if hi_val is not None:
            dido_filters[col_name] = f"lte:{flt.max}"
            return False
        return False

    # Cas des colonnes texte/non-indexées ou déjà filtrées sur DiDo
    if lo_val is not None:
        post_predicates.append(_make_lower_predicate(col_name, lo_val, is_date))
    if hi_val is not None:
        post_predicates.append(_make_upper_predicate(col_name, hi_val, is_date))
    warnings.append(
        f"Filtre avancé plage sur {col_name} : filtrage appliqué côté serveur (fenêtre bornée)."
    )
    return True


def compile_dataset_query(
    registry: DictionaryRegistry,
    dataset: str,
    params: ProjectSearchParams,
    *,
    skip_date: bool = False,
    skip_facet: str | None = None,
) -> dict[str, Any]:
    """Compile `ProjectSearchParams` en filtres DiDo sûrs + prédicats post-filtrage éventuels."""
    cfg = DATASETS[dataset]
    ds_cols = registry.columns_by_dataset[dataset]
    dido_filters: dict[str, str] = {}
    post_predicates: list[Callable[[dict[str, Any]], bool]] = []
    date_buckets: list[str] = []
    warnings: list[str] = []
    needs_bounded_scan = False
    scan_order_by: str | None = None
    extra_proj_cols: set[str] = set()

    def _set_list_filter(col_name: str, vals: list[Any]) -> None:
        if not vals or col_name not in ds_cols or col_name in dido_filters:
            return
        if len(vals) == 1:
            dido_filters[col_name] = f"eq:{vals[0]}"
        else:
            dido_filters[col_name] = "in:" + ",".join(str(v) for v in vals)

    # 1. Territoire
    _set_list_filter("REG_CODE", params.reg_codes)
    _set_list_filter("DEP_CODE", params.dep_codes)
    _set_list_filter("COMM", params.comm_codes)
    if params.postal_code:
        pc = params.postal_code.strip()
        if len(pc) == 5 and pc.isdigit():
            dido_filters["ADR_CODPOST_TER"] = f"eq:{pc}"
        else:
            dido_filters["ADR_CODPOST_TER"] = f"startsWith:{pc}"

    # 2. Recherche libre routée selon la nature de la saisie (SIREN/SIRET 9/14 avant permit_id!)
    if params.q:
        q_val = params.q.strip()
        compact_digits = re.sub(r"\s+", "", q_val)
        mode = params.q_mode
        if mode == "auto":
            if compact_digits.isdigit() and len(compact_digits) in (9, 14):
                mode = "siren"
            elif _PERMIT_ID_RE.match(q_val):
                mode = "permit_id"
            elif q_val.isdigit() and len(q_val) == 5 and "ADR_CODPOST_TER" not in dido_filters:
                dido_filters["ADR_CODPOST_TER"] = f"eq:{q_val}"
                mode = "done"  # type: ignore[assignment]
            else:
                mode = "applicant"

        if mode == "permit_id":
            upper_q = q_val.upper()
            op = "eq" if len(upper_q) == 13 else "startsWith"
            dido_filters[cfg.id_col] = f"{op}:{upper_q}"
        elif mode == "siren":
            siren_digits = compact_digits if compact_digits.isdigit() else q_val
            col = "SIRET_DEM" if len(siren_digits) == 14 else "SIREN_DEM"
            dido_filters[col] = (
                f"eq:{siren_digits}"
                if len(siren_digits) in (9, 14)
                else f"startsWith:{siren_digits}"
            )
        elif mode == "address":
            dido_filters["ADR_LIBVOIE_TER"] = f"contains:{q_val}"
        elif mode == "applicant":
            dido_filters["DENOM_DEM"] = f"contains:{q_val}"

    # 3. Facettes métier
    if skip_facet != "etats":
        _set_list_filter(cfg.etat_col, params.etats)
    if skip_facet != "type_dau" and cfg.has_type_dau:
        _set_list_filter("TYPE_DAU", params.type_dau)
    if skip_facet != "nature_projet" and "NATURE_PROJET_COMPLETEE" in ds_cols:
        _set_list_filter("NATURE_PROJET_COMPLETEE", params.nature_projet)
    if skip_facet != "destination_principale" and "DESTINATION_PRINCIPALE" in ds_cols:
        _set_list_filter("DESTINATION_PRINCIPALE", params.destination_principale)
    if skip_facet != "zone_op":
        _set_list_filter("ZONE_OP", params.zone_op)
    if params.rec_archi is not None:
        # DiDo impose in/nin sur les booléens (eq renvoie HTTP 400)
        dido_filters["REC_ARCHI"] = f"in:{'true' if params.rec_archi else 'false'}"
    if params.agrivoltaique is not None:
        dido_filters["AGRIVOLTAIQUE"] = f"eq:{params.agrivoltaique}"

    # 4. Dates (DATE_REELLE_AUTORISATION)
    if not skip_date:
        if params.years or params.months:
            if params.years and not params.months:
                if len(params.years) == 1:
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:{params.years[0]}-"
                elif len(params.years) <= 5:
                    date_buckets = [f"{y}-" for y in params.years]
                else:
                    years_str = {str(y) for y in params.years}
                    post_predicates.append(
                        lambda r, ys=years_str: str(r.get("DATE_REELLE_AUTORISATION") or "")[:4]
                        in ys
                    )
                    needs_bounded_scan = True
                    warnings.append(
                        "Plus de 5 années sélectionnées : filtrage temporel effectué côté serveur sur un échantillon borné."
                    )
            elif params.years and params.months:
                combos = [f"{y}-{m}-" for y in params.years for m in params.months]
                if len(combos) == 1:
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:{combos[0]}"
                elif len(combos) <= 6:
                    date_buckets = combos
                else:
                    year_set = {str(y) for y in params.years}
                    month_set = set(params.months)
                    post_predicates.append(
                        lambda r, ys=year_set, ms=month_set: (
                            str(r.get("DATE_REELLE_AUTORISATION") or "")[:4] in ys
                            and str(r.get("DATE_REELLE_AUTORISATION") or "")[5:7] in ms
                        )
                    )
                    needs_bounded_scan = True
                    if len(params.years) == 1:
                        dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:{params.years[0]}-"
                    else:
                        warnings.append(
                            "Sélection multi-années/mois étendue : filtrage fin appliqué côté serveur."
                        )
            else:
                if len(params.months) == 1:
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:-{params.months[0]}-"
                elif len(params.months) <= 6:
                    date_buckets = [f"-{m}-" for m in params.months]
                else:
                    month_set = set(params.months)
                    post_predicates.append(
                        lambda r, ms=month_set: str(r.get("DATE_REELLE_AUTORISATION") or "")[5:7]
                        in ms
                    )
                    needs_bounded_scan = True
        elif params.date_from or params.date_to:
            df = params.date_from
            dt_val = params.date_to
            if df and dt_val:
                if df[:4] == dt_val[:4] and df.endswith("-01-01") and dt_val.endswith("-12-31"):
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:{df[:4]}-"
                elif (
                    df[:7] == dt_val[:7]
                    and df.endswith("-01")
                    and dt_val[8:10] in ("28", "29", "30", "31")
                ):
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"contains:{df[:7]}-"
                else:
                    dido_filters["DATE_REELLE_AUTORISATION"] = f"gte:{df}"
                    post_predicates.append(_make_upper_predicate("DATE_REELLE_AUTORISATION", dt_val, True))
                    needs_bounded_scan = True
                    scan_order_by = "DATE_REELLE_AUTORISATION"
                    warnings.append(
                        f"L'API DiDo n'acceptant qu'une borne par colonne, la borne haute ({dt_val}) est filtrée côté serveur (fenêtre bornée à {MAX_DUAL_RANGE_SCAN_PAGES * 100} lignes triées depuis {df})."
                    )
            elif df:
                dido_filters["DATE_REELLE_AUTORISATION"] = f"gte:{df}"
            elif dt_val:
                dido_filters["DATE_REELLE_AUTORISATION"] = f"lte:{dt_val}"

    # 5. Critères numériques (logements, surface créée, superficie terrain)
    def _apply_numeric_range(
        col_name: str,
        min_v: int | float | None,
        max_v: int | float | None,
        label: str,
    ) -> None:
        nonlocal needs_bounded_scan, scan_order_by
        if min_v is None and max_v is None:
            return
        if col_name not in ds_cols:
            return
        col_meta = ds_cols[col_name]
        can_range_in_dido = "gte" in col_meta.filters and col_name not in dido_filters

        if can_range_in_dido:
            if min_v is not None and max_v is not None:
                dido_filters[col_name] = f"gte:{min_v}"
                post_predicates.append(_make_upper_predicate(col_name, float(max_v), False))
                needs_bounded_scan = True
                if not scan_order_by:
                    scan_order_by = col_name
                warnings.append(
                    f"Plage {label} [{min_v} ; {max_v}] : borne basse interrogée sur DiDo et borne haute filtrée côté serveur (fenêtre {MAX_DUAL_RANGE_SCAN_PAGES * 100} lignes)."
                )
            elif min_v is not None:
                dido_filters[col_name] = f"gte:{min_v}"
            elif max_v is not None:
                dido_filters[col_name] = f"lte:{max_v}"
        else:
            extra_proj_cols.add(col_name)
            if min_v is not None:
                post_predicates.append(_make_lower_predicate(col_name, float(min_v), False))
            if max_v is not None:
                post_predicates.append(_make_upper_predicate(col_name, float(max_v), False))
            needs_bounded_scan = True
            warnings.append(
                f"Dans '{cfg.short_label}', la colonne {col_name} est typée texte par l'API SDES : filtrage numérique appliqué côté serveur."
            )

    if dataset == "logements":
        _apply_numeric_range("NB_LGT_TOT_CREES", params.min_logements, params.max_logements, "logements créés")
    if cfg.surface_col:
        _apply_numeric_range(cfg.surface_col, params.min_surface, params.max_surface, "surface")
    _apply_numeric_range("SUPERFICIE_TERRAIN", params.min_terrain, params.max_terrain, "superficie terrain")

    # 6. Filtres avancés génériques (issus du tiroir 10 catégories)
    for col_name, flt in params.adv.items():
        if col_name not in ds_cols:
            continue
        col_meta = ds_cols[col_name]
        extra_proj_cols.add(col_name)
        op = flt.op
        if col_meta.is_boolean:
            op = "in" if op in ("eq", "in") else "nin"
            val_str = "true" if str(flt.value).lower() in ("true", "1", "oui") else "false"
            if col_name not in dido_filters:
                dido_filters[col_name] = f"{op}:{val_str}"
            continue

        if flt.min is not None or flt.max is not None:
            if _compile_adv_range(col_name, col_meta, flt, dido_filters, post_predicates, warnings):
                needs_bounded_scan = True
            continue

        if flt.value is not None and flt.value != "" and col_name not in dido_filters:
            if op in col_meta.filters:
                dido_filters[col_name] = f"{op}:{flt.value}"

    return {
        "dido_filters": dido_filters,
        "date_buckets": date_buckets,
        "post_predicates": post_predicates,
        "needs_bounded_scan": needs_bounded_scan,
        "scan_order_by": scan_order_by,
        "warnings": warnings,
        "extra_proj_cols": extra_proj_cols,
    }


def map_order_by(
    registry: DictionaryRegistry, dataset: str, sort_by: str
) -> str | None:
    """Traduit une clé de tri API interne en paramètre `orderBy` officiel DiDo."""
    cfg = DATASETS[dataset]
    ds_cols = registry.columns_by_dataset[dataset]
    surf_col = (
        cfg.surface_col
        if cfg.surface_col and cfg.surface_col in ds_cols
        else "SUPERFICIE_TERRAIN"
    )
    lgt_col = (
        "NB_LGT_TOT_CREES"
        if "NB_LGT_TOT_CREES" in ds_cols
        else "DATE_REELLE_AUTORISATION"
    )
    mapping: dict[str, str | None] = {
        "-auth_date": "-DATE_REELLE_AUTORISATION",
        "auth_date": "DATE_REELLE_AUTORISATION",
        "-surface": f"-{surf_col}",
        "surface": surf_col,
        "-logements": f"-{lgt_col}",
        "logements": lgt_col,
        "-terrain": "-SUPERFICIE_TERRAIN",
        "commune": "ADR_LOCALITE_TER",
        "-commune": "-ADR_LOCALITE_TER",
        "permit_id": cfg.id_col,
        "-permit_id": f"-{cfg.id_col}",
        "etat": cfg.etat_col,
        "-etat": f"-{cfg.etat_col}",
    }
    return mapping.get(sort_by, "-DATE_REELLE_AUTORISATION")
