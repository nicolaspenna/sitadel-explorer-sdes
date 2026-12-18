"""Utilitaires purs partagés dans le backend Sitadel (conversion, nettoyage texte, SIREN, formatage)."""

import hashlib
import json
import re
import unicodedata
from typing import Any

_SIREN_RE = re.compile(r"^\d{9}$")


def to_float(val: Any) -> float | None:
    """Convertit prudemment une valeur quelconque en float (retourne None si vide ou invalide)."""
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def to_int(val: Any) -> int | None:
    """Convertit prudemment une valeur numérique ou texte en int (retourne None si invalide)."""
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def strip_accents_lower(text: str) -> str:
    """Normalise un texte en minuscules ASCII sans accents pour la recherche COG et RNE."""
    normalized = unicodedata.normalize("NFD", text)
    without_marks = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return without_marks.lower().strip()


def repair_display_text(value: Any) -> Any:
    """Corrige prudemment les artefacts de double-encodage UTF-8/Latin1 sans altérer les données brutes."""
    if not isinstance(value, str):
        return value
    if "Ã" in value or "Â" in value:
        try:
            repaired = value.encode("latin-1").decode("utf-8")
            if "Ã" not in repaired:
                return repaired
        except Exception:
            pass
    return value


def clean_siren(value: Any) -> str | None:
    """Normalise un SIREN (9 chiffres) ou retourne None s'il est invalide."""
    if value is None:
        return None
    compact = re.sub(r"\s+", "", str(value))
    return compact if _SIREN_RE.fullmatch(compact) else None


def fmt_number_fr(val: float | int | None, unit: str = "") -> str:
    """Formate un nombre selon les conventions françaises (espace insécable/normale des milliers)."""
    if val is None:
        return "Non renseigné"
    if isinstance(val, float):
        txt = f"{int(val):,}".replace(",", " ") if val.is_integer() else f"{val:,.2f}".replace(",", " ")
    else:
        txt = f"{val:,}".replace(",", " ")
    return f"{txt} {unit}".strip()


def fmt_date_fr(iso_date: str | None) -> str:
    """Convertit une date ISO AAAA-MM-JJ en JJ/MM/AAAA pour affichage."""
    if not iso_date:
        return "Non renseignée"
    parts = str(iso_date).split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return str(iso_date)


def stable_query_key(prefix: str, params: dict[str, Any]) -> str:
    """Calcule une clé de cache déterministe à partir d'un dictionnaire de paramètres."""
    serialized = json.dumps(params, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}:{digest}"
