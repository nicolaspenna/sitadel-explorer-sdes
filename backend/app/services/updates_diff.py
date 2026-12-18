"""Moteur pur de comparaison entre deux millésimes Sitadel (coercion CSV, énumération DPC, diff champ par champ)."""

import json
import re
from typing import Any

from app.core.config import DATASETS
from app.core.utils import clean_siren, fmt_number_fr, to_float, to_int
from app.dictionaries.loader import DictionaryRegistry
from app.services.row_normalizer import normalize_row

TAG_LABELS: dict[str, str] = {
    "etat": "Changement d'état",
    "doc": "Ouverture chantier (DOC)",
    "daact": "Achèvement (DAACT)",
    "annulation": "Annulation / Retrait",
    "volumes": "Volumes & Surfaces",
    "demandeur": "Demandeur / SIREN",
    "autre": "Autres modifications",
}

_DEMANDEUR_COLS = frozenset(
    {"DENOM_DEM", "SIREN_DEM", "SIRET_DEM", "APE_DEM", "CJ_DEM", "CODPOST_DEM", "LOCALITE_DEM"}
)
_VOLUME_PREFIXES = ("NB_LGT_", "SURF_", "EMPRISE_SOL_")
_VOLUME_EXACT = frozenset(
    {
        "SUPERFICIE_TERRAIN",
        "NB_CHAMBRES",
        "DESTINATION_PRINCIPALE",
        "NATURE_PROJET_DECLAREE",
        "NATURE_PROJET_COMPLETEE",
        "AGRIVOLTAIQUE",
    }
)
_LOW_PRIORITY_COLS = frozenset({"DPC_DERN", "DPC_AUT", "DPC_DOC"})


def coerce_csv_row(
    registry: DictionaryRegistry, dataset: str, raw_csv: dict[str, str]
) -> dict[str, Any]:
    """Convertit une ligne brute CSV DiDo (`str`) vers les types natifs du schéma Table Schema."""
    ds_cols = registry.columns_by_dataset[dataset]
    out: dict[str, Any] = {}
    for col_name, raw_val in raw_csv.items():
        if raw_val is None:
            out[col_name] = None
            continue
        txt = raw_val.strip()
        if txt == "":
            out[col_name] = None
            continue

        col_meta = ds_cols.get(col_name)
        api_type = col_meta.api_type if col_meta else "string"
        if api_type == "boolean":
            low = txt.lower()
            if low in ("true", "1", "oui"):
                out[col_name] = True
            elif low in ("false", "0", "non"):
                out[col_name] = False
            else:
                out[col_name] = txt
        elif api_type == "integer":
            try:
                out[col_name] = int(txt)
            except ValueError:
                f_val = to_float(txt)
                out[col_name] = int(f_val) if f_val is not None and f_val.is_integer() else txt
        elif api_type == "number":
            f_val = to_float(txt)
            if f_val is None:
                out[col_name] = txt
            else:
                out[col_name] = int(f_val) if f_val.is_integer() else f_val
        else:
            out[col_name] = txt
    return out


def _parse_ym(val: str | int | None) -> tuple[int, int] | None:
    if val is None:
        return None
    s = str(val).strip()
    m = re.fullmatch(r"(\d{4})-?(\d{2})", s)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12):
        return None
    return y, mo


def enumerate_dpc_months(
    prev_dpc: str | int | None,
    new_dpc: str | int | None,
    is_integer_dpc: bool,
) -> list[str]:
    """Retourne les mois `DPC_DERN` strictement compris dans `]prev_dpc, new_dpc]` (passage d'année inclus)."""
    end_ym = _parse_ym(new_dpc)
    if end_ym is None:
        return []
    start_ym = _parse_ym(prev_dpc)

    def _fmt(y: int, m: int) -> str:
        return f"{y:04d}{m:02d}" if is_integer_dpc else f"{y:04d}-{m:02d}"

    if start_ym is None or start_ym >= end_ym:
        return [_fmt(*end_ym)]

    months: list[str] = []
    cur_y, cur_m = start_ym
    # Garde-fou max 6 mois pour ne jamais télécharger toute l'historique par erreur
    for _ in range(6):
        cur_m += 1
        if cur_m > 12:
            cur_m = 1
            cur_y += 1
        months.append(_fmt(cur_y, cur_m))
        if (cur_y, cur_m) >= end_ym:
            break
    return months


def _values_equal(old_val: Any, new_val: Any, api_type: str) -> bool:
    o = None if old_val == "" else old_val
    n = None if new_val == "" else new_val
    if o is None and n is None:
        return True
    if o is None or n is None:
        return False
    if api_type == "boolean":
        o_b = o if isinstance(o, bool) else str(o).lower() in ("true", "1")
        n_b = n if isinstance(n, bool) else str(n).lower() in ("true", "1")
        return o_b == n_b
    if api_type in ("integer", "number"):
        o_f = to_float(o)
        n_f = to_float(n)
        if o_f is not None and n_f is not None:
            return abs(o_f - n_f) < 1e-9
    return str(o) == str(n)


def _field_priority(col_name: str, cfg_etat_col: str) -> int:
    if col_name == cfg_etat_col:
        return 0
    if col_name in ("DATE_REELLE_DOC", "DATE_REELLE_DAACT"):
        return 1
    if col_name.startswith(_VOLUME_PREFIXES) or col_name in _VOLUME_EXACT:
        return 2
    if col_name in _DEMANDEUR_COLS:
        return 3
    if col_name in _LOW_PRIORITY_COLS:
        return 5
    return 4


def compute_row_diff(
    registry: DictionaryRegistry,
    dataset: str,
    old_row: dict[str, Any] | None,
    new_row: dict[str, Any],
) -> dict[str, Any]:
    """Compare une ligne du nouveau millésime contre son éventuelle version précédente."""
    cfg = DATASETS[dataset]
    etat_new_code = to_int(new_row.get(cfg.etat_col))

    if old_row is None:
        etat_disp = registry.translate_value(dataset, cfg.etat_col, etat_new_code)["display"]
        bits = ["Nouveau dossier", etat_disp]
        if dataset == "logements":
            lgts = to_int(new_row.get("NB_LGT_TOT_CREES"))
            if lgts is not None:
                bits.append(f"{lgts} lgt{'s' if lgts > 1 else ''}")
        if cfg.surface_col:
            surf = to_float(new_row.get(cfg.surface_col))
            if surf:
                bits.append(fmt_number_fr(int(round(surf)), "m²"))
        return {
            "change_type": "new",
            "update_tags": [],
            "change_summary": " · ".join(bits),
            "changed_count": 0,
            "etat_prev_code": None,
            "changed_fields": [],
        }

    ds_cols = registry.columns_by_dataset[dataset]
    ds_order = registry.column_order_by_dataset[dataset]
    changed_fields: list[dict[str, Any]] = []
    tags_set: set[str] = set()

    for col_name in ds_order:
        col_meta = ds_cols[col_name]
        old_val = old_row.get(col_name)
        new_val = new_row.get(col_name)
        if _values_equal(old_val, new_val, col_meta.api_type):
            continue

        old_tr = registry.translate_value(dataset, col_name, old_val)
        new_tr = registry.translate_value(dataset, col_name, new_val)

        changed_fields.append(
            {
                "col": col_name,
                "label": col_meta.label,
                "category_id": col_meta.category_id,
                "old_raw": old_val,
                "new_raw": new_val,
                "old_display": old_tr["display"],
                "new_display": new_tr["display"],
            }
        )

        if col_name == cfg.etat_col:
            tags_set.add("etat")
            if etat_new_code == 4:
                tags_set.add("annulation")
        elif col_name in ("DATE_REELLE_DOC", "DPC_DOC"):
            tags_set.add("doc")
        elif col_name == "DATE_REELLE_DAACT":
            tags_set.add("daact")
        elif col_name.startswith(_VOLUME_PREFIXES) or col_name in _VOLUME_EXACT:
            tags_set.add("volumes")
        elif col_name in _DEMANDEUR_COLS:
            tags_set.add("demandeur")
        elif col_name != "DPC_DERN":
            tags_set.add("autre")

    if not tags_set:
        tags_set.add("autre")

    changed_fields.sort(key=lambda f: (_field_priority(f["col"], cfg.etat_col), f["col"]))
    ordered_tags = [t for t in TAG_LABELS if t in tags_set]

    meaningful = [f for f in changed_fields if f["col"] not in _LOW_PRIORITY_COLS]
    preview_list = meaningful[:3] if meaningful else changed_fields[:2]
    summary_parts = [
        f"{f['label']} : {f['old_display']} → {f['new_display']}" for f in preview_list
    ]
    if len(meaningful) > 3:
        summary_parts.append(f"+{len(meaningful) - 3} autre(s) champ(s)")

    return {
        "change_type": "updated",
        "update_tags": ordered_tags,
        "change_summary": " · ".join(summary_parts) if summary_parts else "Actualisation Sitadel",
        "changed_count": len(changed_fields),
        "etat_prev_code": to_int(old_row.get(cfg.etat_col)),
        "changed_fields": changed_fields,
    }


def build_update_record(
    registry: DictionaryRegistry,
    *,
    millesime: str,
    prev_millesime: str,
    dataset: str,
    old_row: dict[str, Any] | None,
    new_row: dict[str, Any],
) -> dict[str, Any]:
    """Assemble un enregistrement prêt à insérer dans `project_updates`."""
    summary = normalize_row(registry, dataset, new_row)
    diff = compute_row_diff(registry, dataset, old_row, new_row)
    siren = clean_siren(summary.applicant_siren) or clean_siren(
        summary.applicant_siret[:9] if summary.applicant_siret else None
    )
    if siren and not summary.applicant_siren:
        summary.applicant_siren = siren

    is_company = 1 if (not summary.is_anonymized_applicant and (siren or summary.applicant_name)) else 0

    return {
        "millesime": millesime,
        "prev_millesime": prev_millesime,
        "dataset": dataset,
        "permit_id": summary.permit_id,
        "change_type": diff["change_type"],
        "update_tags": json.dumps(diff["update_tags"], ensure_ascii=False),
        "change_summary": diff["change_summary"],
        "changed_count": diff["changed_count"],
        "dpc_dern": str(new_row.get("DPC_DERN")) if new_row.get("DPC_DERN") is not None else None,
        "dpc_aut": str(new_row.get("DPC_AUT")) if new_row.get("DPC_AUT") is not None else None,
        "etat_code": summary.etat_code,
        "etat_prev_code": diff["etat_prev_code"],
        "etat_label": summary.etat_label,
        "auth_date": summary.auth_date,
        "doc_date": summary.doc_date,
        "daact_date": summary.daact_date,
        "reg_code": summary.reg_code,
        "dep_code": summary.dep_code,
        "comm_code": summary.comm_code,
        "postal_code": summary.postal_code,
        "localite": summary.localite,
        "applicant_name": summary.applicant_name,
        "applicant_siren": siren,
        "is_company": is_company,
        "nb_logements": summary.nb_logements,
        "surface_principale": summary.surface_principale,
        "superficie_terrain": summary.superficie_terrain,
        "changed_fields_json": json.dumps(diff["changed_fields"], ensure_ascii=False),
        "summary_json": summary.model_dump_json(),
        "new_row_json": json.dumps(new_row, ensure_ascii=False),
        "prev_row_json": json.dumps(old_row, ensure_ascii=False) if old_row is not None else None,
    }
