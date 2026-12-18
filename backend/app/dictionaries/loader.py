"""Chargement des dictionnaires officiels (.xls), schémas API (2026-11) et référentiels COG/NAF."""

from dataclasses import dataclass
import csv
import json
import re
from typing import Any
import xlrd

from app.core.config import (
    ACTIVE_MILLESIME,
    DATASET_ORDER,
    DATASETS,
    REFERENTIELS_DIR,
    DatasetConfig,
)
from app.core.utils import repair_display_text, strip_accents_lower
from app.dictionaries.category_map import (
    CATEGORIES,
    COLUMN_TO_CATEGORY,
    get_column_unit,
    verify_category_coverage,
)

_CODE_LINE_RE = re.compile(r"^\s*(\d+)\s*=\s*(.+?)\s*$")


@dataclass(frozen=True)
class ColumnMeta:
    """Métadonnées complètes d'une colonne Sitadel fusionnant API 2026-11 et dictionnaire .xls."""

    name: str
    dataset: str
    category_id: str
    api_type: str
    api_description: str
    dict_description: str | None
    label: str
    unit: str | None
    filters: tuple[str, ...]
    available_values: tuple[Any, ...]
    modalites_raw: str | None
    code_labels: dict[str, str]
    observations: str | None
    origine: str | None
    format_doc: str | None
    is_boolean: bool


@dataclass(frozen=True)
class RegionInfo:
    code: str
    name: str
    upper_name: str
    lower_name: str
    longitude: float | None
    latitude: float | None


@dataclass(frozen=True)
class DepartementInfo:
    code: str
    name: str
    upper_name: str
    lower_name: str
    longitude: float | None
    latitude: float | None


@dataclass(frozen=True)
class NafInfo:
    code: str
    label: str
    section_code: str
    section_name: str
    division_code: str
    division_name: str


def _parse_xls_variables(cfg: DatasetConfig) -> dict[str, dict[str, str | None]]:
    """Lit les variables officielles depuis le fichier .xls du SDES."""
    book = xlrd.open_workbook(str(cfg.dict_path))
    sheet = book.sheet_by_index(0)
    parsed: dict[str, dict[str, str | None]] = {}
    for row_idx in range(1, sheet.nrows):
        raw_name = sheet.cell_value(row_idx, 0)
        name = str(raw_name).strip() if raw_name is not None else ""
        if not name or name in parsed:
            # Préserve la première occurrence (cas du doublon SEC_CADASTRE23 / NUM_CADASTRE23 dans Locaux)
            continue

        def _cell(col: int) -> str | None:
            if col >= sheet.ncols:
                return None
            val = sheet.cell_value(row_idx, col)
            if val is None:
                return None
            txt = str(val).strip()
            return txt if txt else None

        parsed[name] = {
            "description": _cell(1),
            "nouveau_mai_2022": _cell(2),
            "modalites": _cell(3),
            "format": _cell(4),
            "observations": _cell(5),
            "origine": _cell(6),
        }
    return parsed


def _parse_modalites_map(
    col_name: str,
    modalites_raw: str | None,
    api_type: str,
) -> dict[str, str]:
    """Extrait la table code -> libellé directement depuis la colonne Modalités du .xls."""
    mapping: dict[str, str] = {}
    if api_type == "boolean":
        return {"true": "Oui", "false": "Non", "1": "Oui", "0": "Non"}

    if col_name == "AGRIVOLTAIQUE":
        return {"1": "Oui", "0": "Non"}

    if col_name == "TYPE_DAU":
        # PC et DP proviennent du .xls ; PA et PD présents dans availableValues API correspondent aux titres officiels du jeu
        return {
            "PC": "Permis de construire",
            "DP": "Déclaration préalable",
            "PA": "Permis d'aménager",
            "PD": "Permis de démolir",
        }

    if modalites_raw:
        for line in modalites_raw.splitlines():
            match = _CODE_LINE_RE.match(line)
            if match:
                code, label = match.group(1), match.group(2).strip()
                if label:
                    label = label[0].upper() + label[1:]
                mapping[code] = label

    return mapping


def _safe_float(val: str | None) -> float | None:
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _load_cog_csv(filename: str) -> list[dict[str, str]]:
    path = REFERENTIELS_DIR / filename
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";", quotechar='"')
        _desc_header = next(reader)
        col_header = next(reader)
        rows = []
        for row in reader:
            if not row:
                continue
            rows.append(dict(zip(col_header, row)))
        return rows


def _load_naf_csv(filename: str = "naf_rev2.csv") -> dict[str, NafInfo]:
    path = REFERENTIELS_DIR / filename
    out: dict[str, NafInfo] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";", quotechar='"')
        _desc_header = next(reader)
        col_header = next(reader)
        for row in reader:
            if not row:
                continue
            rec = dict(zip(col_header, row))
            code = rec.get("CODE_SOUS_CLASSE", "").strip()
            if not code:
                continue
            out[code] = NafInfo(
                code=code,
                label=rec.get("NAME_SOUS_CLASSE", "").strip(),
                section_code=rec.get("CODE_SECTION", "").strip(),
                section_name=rec.get("NAME_SECTION", "").strip(),
                division_code=rec.get("CODE_DIVISION", "").strip(),
                division_name=rec.get("NAME_DIVISION", "").strip(),
            )
    return out


class DictionaryRegistry:
    """Registre centralisé des schémas, nomenclatures et référentiels officiels SDES."""

    def __init__(self) -> None:
        self.datasets_meta: dict[str, dict[str, Any]] = {}
        self.columns_by_dataset: dict[str, dict[str, ColumnMeta]] = {}
        self.column_order_by_dataset: dict[str, list[str]] = {}
        self.regions: dict[str, RegionInfo] = {}
        self.departements: dict[str, DepartementInfo] = {}
        self.naf_codes: dict[str, NafInfo] = {}
        self._load_all()

    def _load_all(self) -> None:
        schemas_for_check: dict[str, list[str]] = {}

        for ds_key in DATASET_ORDER:
            cfg = DATASETS[ds_key]
            meta_json = json.loads(cfg.metadata_path.read_text(encoding="utf-8"))
            dict_vars = _parse_xls_variables(cfg)

            avail_map: dict[str, list[Any]] = {
                item["column"]: item.get("values", [])
                for item in meta_json.get("availableValues", [])
                if "column" in item
            }

            self.datasets_meta[ds_key] = {
                "key": ds_key,
                "rid": cfg.rid,
                "title": meta_json.get("title", cfg.title),
                "short_label": cfg.short_label,
                "millesime": meta_json.get("millesime"),
                "rows": meta_json.get("rows"),
                "temporal_coverage": meta_json.get("temporal_coverage"),
                "date_diffusion": meta_json.get("date_diffusion"),
                "last_modified": meta_json.get("last_modified"),
                "id_col": cfg.id_col,
                "etat_col": cfg.etat_col,
                "has_type_dau": cfg.has_type_dau,
                "has_doc_daact": cfg.has_doc_daact,
                "catalogue_url": cfg.catalogue_url,
                "swagger_url": cfg.swagger_url,
                "accent_color": cfg.accent_color,
            }

            col_map: dict[str, ColumnMeta] = {}
            col_names: list[str] = []
            for raw_col in meta_json.get("columns", []):
                name = raw_col["name"]
                col_names.append(name)
                d_info = dict_vars.get(name, {})
                api_type = raw_col.get("type", "string")
                dict_desc = d_info.get("description")
                api_desc = raw_col.get("description") or name
                modalites_raw = d_info.get("modalites")
                code_labels = _parse_modalites_map(name, modalites_raw, api_type)
                label = dict_desc or api_desc

                col_map[name] = ColumnMeta(
                    name=name,
                    dataset=ds_key,
                    category_id=COLUMN_TO_CATEGORY[name],
                    api_type=api_type,
                    api_description=api_desc,
                    dict_description=dict_desc,
                    label=label,
                    unit=get_column_unit(name),
                    filters=tuple(raw_col.get("filters", [])),
                    available_values=tuple(avail_map.get(name, raw_col.get("availableValues", []))),
                    modalites_raw=modalites_raw,
                    code_labels=code_labels,
                    observations=d_info.get("observations"),
                    origine=d_info.get("origine"),
                    format_doc=d_info.get("format"),
                    is_boolean=(api_type == "boolean"),
                )

            self.columns_by_dataset[ds_key] = col_map
            self.column_order_by_dataset[ds_key] = col_names
            schemas_for_check[ds_key] = col_names

        verify_category_coverage(schemas_for_check)

        # Chargement des référentiels officiels COG Régions & Départements
        for row in _load_cog_csv("cog_regions_2022.csv"):
            code = row.get("CODE_CURRENT", "").strip() or row.get("CODE_MILLESIME", "").strip()
            if not code or code == "XX":
                continue
            self.regions[code] = RegionInfo(
                code=code,
                name=row.get("OFFICIAL_NAME", "").strip(),
                upper_name=row.get("UPPER_NAME", "").strip(),
                lower_name=row.get("LOWER_NAME", "").strip(),
                longitude=_safe_float(row.get("LONGITUDE")),
                latitude=_safe_float(row.get("LATITUDE")),
            )

        for row in _load_cog_csv("cog_departements_2022.csv"):
            code = row.get("CODE_CURRENT", "").strip() or row.get("CODE_MILLESIME", "").strip()
            if not code:
                continue
            self.departements[code] = DepartementInfo(
                code=code,
                name=row.get("OFFICIAL_NAME", "").strip(),
                upper_name=row.get("UPPER_NAME", "").strip(),
                lower_name=row.get("LOWER_NAME", "").strip(),
                longitude=_safe_float(row.get("LONGITUDE")),
                latitude=_safe_float(row.get("LATITUDE")),
            )

        self.naf_codes = _load_naf_csv("naf_rev2.csv")

    def get_column(self, dataset: str, col_name: str) -> ColumnMeta | None:
        return self.columns_by_dataset.get(dataset, {}).get(col_name)

    def translate_value(self, dataset: str, col_name: str, raw_value: Any) -> dict[str, Any]:
        """Traduit une valeur brute selon les nomenclatures officielles vérifiées."""
        col = self.get_column(dataset, col_name)
        is_empty = raw_value is None or raw_value == ""
        if is_empty:
            return {
                "display": "Non renseigné",
                "code_label": None,
                "raw": raw_value,
                "unit": col.unit if col else get_column_unit(col_name),
                "is_empty": True,
                "note": None,
            }

        # Booléens
        if col and col.is_boolean:
            key = "true" if raw_value is True or str(raw_value).lower() in ("true", "1") else "false"
            lbl = col.code_labels.get(key, "Oui" if key == "true" else "Non")
            return {
                "display": lbl,
                "code_label": lbl,
                "raw": raw_value,
                "unit": None,
                "is_empty": False,
                "note": None,
            }

        str_key = str(raw_value).strip()

        # Nomenclature NAF Rév. 2 (APE_DEM)
        if col_name == "APE_DEM":
            naf = self.naf_codes.get(str_key)
            if naf:
                return {
                    "display": f"{naf.label} ({naf.code})",
                    "code_label": naf.label,
                    "raw": raw_value,
                    "unit": None,
                    "is_empty": False,
                    "note": f"Section {naf.section_code} — {naf.section_name}",
                }
            return {
                "display": str_key,
                "code_label": None,
                "raw": raw_value,
                "unit": None,
                "is_empty": False,
                "note": "Code NAF non trouvé dans le référentiel DiDo",
            }

        # Catégorie juridique Sirène (non fournie dans les fichiers SDES)
        if col_name == "CJ_DEM":
            return {
                "display": f"Code {str_key}",
                "code_label": None,
                "raw": raw_value,
                "unit": None,
                "is_empty": False,
                "note": "Code catégorie juridique INSEE/Sirène (table externe non incluse dans les fichiers SDES)",
            }

        # Nomenclatures des dictionnaires .xls
        if col and col.code_labels:
            if str_key in col.code_labels:
                lbl = col.code_labels[str_key]
                return {
                    "display": lbl,
                    "code_label": lbl,
                    "raw": raw_value,
                    "unit": col.unit,
                    "is_empty": False,
                    "note": None,
                }
            if dataset == "logements" and col_name == "TYPE_PRINCIP_LOCAUX_TRANSFORMES" and str_key == "5":
                lbl = "Code 5 (non documenté dans le dictionnaire SDES)"
                return {
                    "display": lbl,
                    "code_label": lbl,
                    "raw": raw_value,
                    "unit": col.unit,
                    "is_empty": False,
                    "note": "Valeur présente dans l'API 2026-11 mais absente du dictionnaire .xls officiel",
                }

        # Formatage numérique ou texte avec unité éventuelle
        unit = col.unit if col else get_column_unit(col_name)
        if isinstance(raw_value, bool):
            display = "Oui" if raw_value else "Non"
        elif isinstance(raw_value, (int, float)):
            if isinstance(raw_value, float) and raw_value.is_integer():
                display = f"{int(raw_value):,}".replace(",", " ")
            elif isinstance(raw_value, float):
                display = f"{raw_value:,.2f}".replace(",", " ")
            else:
                no_sep = col_name in ("AN_DEPOT", "DPC_DERN") or col_name.startswith("NUM_CADASTRE")
                display = str(raw_value) if no_sep else f"{raw_value:,}".replace(",", " ")
        else:
            cleaned = repair_display_text(str_key)
            display = cleaned

        if unit and not is_empty:
            display_with_unit = f"{display} {unit}"
        else:
            display_with_unit = display

        return {
            "display": display_with_unit,
            "code_label": None,
            "raw": raw_value,
            "unit": unit,
            "is_empty": False,
            "note": None,
        }

    def get_metadata_payload(self) -> dict[str, Any]:
        """Construit le payload complet pour GET /api/metadata."""
        categories_payload = [
            {
                "id": cat.id,
                "label": cat.label,
                "description": cat.description,
                "order": cat.order,
                "columns": list(cat.columns),
            }
            for cat in CATEGORIES
        ]

        datasets_payload: dict[str, Any] = {}
        for ds_key in DATASET_ORDER:
            cols_payload = []
            for col_name in self.column_order_by_dataset[ds_key]:
                col = self.columns_by_dataset[ds_key][col_name]
                options = []
                if col.code_labels:
                    # Conserve un ordre stable : clés numériques triées si entiers, sinon ordre du dictionnaire
                    for code, lbl in col.code_labels.items():
                        options.append({"value": code, "label": lbl})
                cols_payload.append(
                    {
                        "name": col.name,
                        "label": col.label,
                        "category_id": col.category_id,
                        "type": col.api_type,
                        "unit": col.unit,
                        "filters": list(col.filters),
                        "options": options,
                        "available_values": [v for v in col.available_values if v is not None],
                        "observations": col.observations,
                        "origine": col.origine,
                    }
                )
            datasets_payload[ds_key] = {
                **self.datasets_meta[ds_key],
                "columns_count": len(cols_payload),
                "columns": cols_payload,
            }

        regions_list = sorted(
            (
                {"code": r.code, "name": r.name}
                for r in self.regions.values()
            ),
            key=lambda x: x["name"],
        )
        departements_list = sorted(
            (
                {"code": d.code, "name": d.name}
                for d in self.departements.values()
            ),
            key=lambda x: x["code"],
        )

        return {
            "active_millesime": ACTIVE_MILLESIME,
            "datasets": datasets_payload,
            "dataset_order": list(DATASET_ORDER),
            "categories": categories_payload,
            "referentiels": {
                "regions": regions_list,
                "departements": departements_list,
                "naf_count": len(self.naf_codes),
            },
        }
