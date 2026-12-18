"""Validation stricte des critères de recherche et des filtres avancés Sitadel."""

import datetime as dt
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.config import DATASET_ORDER, YEAR_MAX, YEAR_MIN
from app.core.exceptions import SDESValidationError

DatasetKey = Literal["logements", "locaux", "amenager", "demolir"]
SortKey = Literal[
    "-auth_date",
    "auth_date",
    "-surface",
    "surface",
    "-logements",
    "logements",
    "-terrain",
    "commune",
    "-commune",
    "permit_id",
    "-permit_id",
    "etat",
    "-etat",
]

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^(0[1-9]|1[0-2])$")


class AdvancedColumnFilter(BaseModel):
    """Filtre avancé sur une colonne quelconque du schéma officiel."""

    op: str = "eq"
    value: str | int | float | bool | None = None
    min: str | int | float | None = None
    max: str | int | float | None = None


class ProjectSearchParams(BaseModel):
    """Paramètres normalisés et validés d'une recherche Sitadel."""

    datasets: list[DatasetKey] = Field(default_factory=lambda: ["logements"])
    q: str | None = None
    q_mode: Literal["auto", "permit_id", "applicant", "address", "siren"] = "auto"

    reg_codes: list[str] = Field(default_factory=list)
    dep_codes: list[str] = Field(default_factory=list)
    comm_codes: list[str] = Field(default_factory=list)
    postal_code: str | None = None

    years: list[int] = Field(default_factory=list)
    months: list[str] = Field(default_factory=list)
    date_from: str | None = None
    date_to: str | None = None

    etats: list[int] = Field(default_factory=list)
    type_dau: list[str] = Field(default_factory=list)
    nature_projet: list[int] = Field(default_factory=list)
    destination_principale: list[int] = Field(default_factory=list)
    zone_op: list[int] = Field(default_factory=list)
    rec_archi: bool | None = None
    agrivoltaique: int | None = None

    min_logements: int | None = Field(default=None, ge=0)
    max_logements: int | None = Field(default=None, ge=0)
    min_surface: float | None = Field(default=None, ge=0)
    max_surface: float | None = Field(default=None, ge=0)
    min_terrain: float | None = Field(default=None, ge=0)
    max_terrain: float | None = Field(default=None, ge=0)

    adv: dict[str, AdvancedColumnFilter] = Field(default_factory=dict)

    sort_by: SortKey = "-auth_date"
    page: int = Field(default=1, ge=1, le=5000)
    page_size: Literal[10, 20, 50, 100] = 20

    @field_validator("years")
    @classmethod
    def _validate_years(cls, v: list[int]) -> list[int]:
        return sorted({y for y in v if YEAR_MIN <= y <= YEAR_MAX})

    @field_validator("months")
    @classmethod
    def _validate_months(cls, v: list[str]) -> list[str]:
        return sorted({m.zfill(2) for m in v if _MONTH_RE.match(m.zfill(2))})

    @field_validator("date_from", "date_to")
    @classmethod
    def _validate_iso_date(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not _ISO_DATE_RE.match(v):
            raise ValueError(f"Format de date attendu AAAA-MM-JJ (reçu : {v})")
        try:
            dt.date.fromisoformat(v)
        except ValueError as exc:
            raise ValueError(f"Date calendaire invalide : {v}") from exc
        return v

    @field_validator("datasets")
    @classmethod
    def _validate_datasets(cls, v: list[DatasetKey]) -> list[DatasetKey]:
        if not v:
            return ["logements"]
        seen: list[DatasetKey] = []
        for ds in v:
            if ds not in seen:
                seen.append(ds)
        return seen

    @model_validator(mode="after")
    def _validate_bounds_order(self) -> "ProjectSearchParams":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError(
                f"La date de début ({self.date_from}) est postérieure à la date de fin ({self.date_to})."
            )
        if (
            self.min_logements is not None
            and self.max_logements is not None
            and self.min_logements > self.max_logements
        ):
            raise ValueError("min_logements ne peut pas dépasser max_logements.")
        if (
            self.min_surface is not None
            and self.max_surface is not None
            and self.min_surface > self.max_surface
        ):
            raise ValueError("min_surface ne peut pas dépasser max_surface.")
        if (
            self.min_terrain is not None
            and self.max_terrain is not None
            and self.min_terrain > self.max_terrain
        ):
            raise ValueError("min_terrain ne peut pas dépasser max_terrain.")
        return self


def _split_csv_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def parse_search_params_from_query(
    datasets: str | None = "logements",
    q: str | None = None,
    q_mode: str = "auto",
    reg_codes: str | None = None,
    dep_codes: str | None = None,
    comm_codes: str | None = None,
    postal_code: str | None = None,
    years: str | None = None,
    months: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    etats: str | None = None,
    type_dau: str | None = None,
    nature_projet: str | None = None,
    destination_principale: str | None = None,
    zone_op: str | None = None,
    rec_archi: bool | None = None,
    agrivoltaique: int | None = None,
    min_logements: int | None = None,
    max_logements: int | None = None,
    min_surface: float | None = None,
    max_surface: float | None = None,
    min_terrain: float | None = None,
    max_terrain: float | None = None,
    adv: str | None = None,
    sort_by: str = "-auth_date",
    page: int = 1,
    page_size: int = 20,
) -> ProjectSearchParams:
    """Parse et valide les paramètres query HTTP en `ProjectSearchParams`."""
    raw_ds = _split_csv_list(datasets)
    if "all" in raw_ds:
        ds_list = list(DATASET_ORDER)
    else:
        ds_list = [d for d in raw_ds if d in DATASET_ORDER] or ["logements"]

    def _int_list(raw: str | None) -> list[int]:
        out: list[int] = []
        for tok in _split_csv_list(raw):
            try:
                out.append(int(tok))
            except ValueError as exc:
                raise SDESValidationError(f"Valeur entière attendue, reçu '{tok}'.") from exc
        return out

    adv_parsed: dict[str, Any] = {}
    if adv:
        try:
            loaded = json.loads(adv)
        except json.JSONDecodeError as exc:
            raise SDESValidationError("Paramètre JSON 'adv' invalide.") from exc
        if not isinstance(loaded, dict):
            raise SDESValidationError("Le paramètre JSON 'adv' doit être un objet clé/valeur.")
        adv_parsed = loaded

    try:
        return ProjectSearchParams(
            datasets=ds_list,  # type: ignore[arg-type]
            q=q.strip() if q and q.strip() else None,
            q_mode=q_mode,  # type: ignore[arg-type]
            reg_codes=_split_csv_list(reg_codes),
            dep_codes=_split_csv_list(dep_codes),
            comm_codes=_split_csv_list(comm_codes),
            postal_code=postal_code.strip() if postal_code and postal_code.strip() else None,
            years=_int_list(years),
            months=_split_csv_list(months),
            date_from=date_from,
            date_to=date_to,
            etats=_int_list(etats),
            type_dau=[t.upper() for t in _split_csv_list(type_dau)],
            nature_projet=_int_list(nature_projet),
            destination_principale=_int_list(destination_principale),
            zone_op=_int_list(zone_op),
            rec_archi=rec_archi,
            agrivoltaique=agrivoltaique,
            min_logements=min_logements,
            max_logements=max_logements,
            min_surface=min_surface,
            max_surface=max_surface,
            min_terrain=min_terrain,
            max_terrain=max_terrain,
            adv=adv_parsed,
            sort_by=sort_by,  # type: ignore[arg-type]
            page=page,
            page_size=page_size,  # type: ignore[arg-type]
        )
    except Exception as exc:
        if isinstance(exc, SDESValidationError):
            raise
        raise SDESValidationError(f"Critères de recherche invalides : {exc}") from exc
