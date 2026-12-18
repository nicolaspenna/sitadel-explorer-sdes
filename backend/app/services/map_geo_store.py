"""Stockage spatial SQLite WAL + R-Tree pour la cartographie Sitadel."""

import asyncio
from contextlib import contextmanager
import datetime as dt
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator

from app.core.config import DATASET_ORDER, MAP_DB_PATH
from app.core.utils import to_float, to_int
from app.schemas.filters import ProjectSearchParams
from app.services.mvt_encoder import tile_xyz_to_bbox

_PERMIT_ID_RE = re.compile(r"^\d{5,6}[A-Za-z0-9]{2,8}$")
_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SEP_CADASTRE_RE = re.compile(r"^([A-Za-z0-9]{1,3})[\s\-_/]+([A-Za-z0-9]{1,5})$")
_CONCAT_CADASTRE_RE = re.compile(r"^0*([A-Za-z]{1,2})(\d{1,4})$")

_MAX_MERCATOR_LAT = 85.05112878
_PRECISION_RANK: dict[str, int] = {"parcel": 3, "address": 2, "commune": 1}

_CHOROPLETH_COL_MAP: dict[str, str] = {
    "departement": "dep_code",
    "commune": "comm_code",
}

_STATS_SCOPE_COL_MAP: dict[str, str] = {
    "region": "reg_code",
    "reg": "reg_code",
    "departement": "dep_code",
    "dep": "dep_code",
    "commune": "comm_code",
    "comm": "comm_code",
    "parcel": "parcel_id",
    "parcelle": "parcel_id",
}

_INSPECT_COLOCATED_RADIUS_M = 10.0
_INSPECT_LIMIT = 100
_LOW_ZOOM_LIMIT = 2000
_HIGH_ZOOM_LIMIT = 8000
_SQLITE_CHUNK_SIZE = 400


class _RevStr:
    """Comparateur inverse sûr pour le tri texte descendant."""

    __slots__ = ("val",)

    def __init__(self, val: str) -> None:
        self.val = val

    def __lt__(self, other: "_RevStr") -> bool:
        return self.val > other.val

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _RevStr) and self.val == other.val


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _safe_finite_float(val: Any) -> float | None:
    f = to_float(val)
    if f is None or not math.isfinite(f):
        return None
    return f


def _norm_rec_archi(val: Any) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return 1 if int(val) != 0 else 0
    low = str(val).strip().lower()
    if low in ("true", "1", "oui", "t", "y", "yes"):
        return 1
    if low in ("false", "0", "non", "f", "n", "no"):
        return 0
    return None


def _norm_auth_year(raw_year: Any, auth_date: str | None) -> int | None:
    yr = to_int(raw_year)
    if yr is not None:
        return yr
    if auth_date and len(auth_date) >= 4 and auth_date[:4].isdigit():
        return int(auth_date[:4])
    return None


def _norm_auth_month(raw_month: Any, auth_date: str | None) -> str | None:
    if raw_month is not None and str(raw_month).strip() != "":
        txt = str(raw_month).strip()
        if len(txt) >= 7 and "-" in txt:
            tail = txt.split("-")[-1][:2]
            if tail.isdigit():
                return tail.zfill(2)
        if txt.isdigit():
            m_int = int(txt)
            if 1 <= m_int <= 12:
                return f"{m_int:02d}"
    if auth_date and len(auth_date) >= 7 and auth_date[5:7].isdigit():
        return auth_date[5:7]
    return None


def _canon_sec(sec: str | None) -> str:
    if not sec:
        return ""
    s = str(sec).strip().upper()
    if not s:
        return ""
    return s.lstrip("0") or "0"


def _canon_num(num: str | None) -> str:
    if not num:
        return ""
    n = str(num).strip().upper()
    if not n:
        return ""
    return n.lstrip("0") or "0"


def _parse_sec_num_token(raw: str | None) -> tuple[str, str] | None:
    if not raw:
        return None
    txt = str(raw).strip().upper()
    if not txt:
        return None

    # Format 14 caractères Etalab : comm(5) + prefix(3) + sec(2) + num(4)
    if len(txt) == 14 and txt[:8].isdigit() and txt[10:14].isdigit():
        return _canon_sec(txt[8:10]), _canon_num(txt[10:14])

    # Format 9 caractères : prefix(3) + sec(2) + num(4)
    if len(txt) == 9 and txt[:3].isdigit() and txt[5:9].isdigit():
        return _canon_sec(txt[3:5]), _canon_num(txt[5:9])

    m_sep = _SEP_CADASTRE_RE.match(txt)
    if m_sep:
        return _canon_sec(m_sep.group(1)), _canon_num(m_sep.group(2))

    compact = re.sub(r"[\s\-_/]+", "", txt)
    m_cat = _CONCAT_CADASTRE_RE.match(compact)
    if m_cat:
        return _canon_sec(m_cat.group(1)), _canon_num(m_cat.group(2))

    return None


def _extract_sec_num_candidates(
    parcel_id: str | None,
    section_id: str | None,
    summary_json: str | None,
) -> list[tuple[str, str]]:
    """Extrait les couples canoniques `(sec, num)` depuis un dossier `map_permits`."""
    candidates: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(sec_raw: str | None, num_raw: str | None) -> None:
        s_c = _canon_sec(sec_raw)
        n_c = _canon_num(num_raw)
        if s_c and n_c and (s_c, n_c) not in seen:
            seen.add((s_c, n_c))
            candidates.append((s_c, n_c))

    parsed_pid = _parse_sec_num_token(parcel_id)
    if parsed_pid:
        _add(*parsed_pid)

    if section_id and parcel_id and str(parcel_id).strip().isdigit():
        _add(section_id, parcel_id)

    if section_id:
        parsed_sec = _parse_sec_num_token(section_id)
        if parsed_sec:
            _add(*parsed_sec)

    if summary_json:
        try:
            summary = json.loads(summary_json)
        except (TypeError, ValueError):
            summary = None
        if isinstance(summary, dict):
            sec1 = summary.get("SEC_CADASTRE1")
            num1 = summary.get("NUM_CADASTRE1")
            if sec1 and num1:
                _add(str(sec1), str(num1))
            cad1 = summary.get("cadastre_parcel_1")
            parsed_cad1 = _parse_sec_num_token(str(cad1) if cad1 else None)
            if parsed_cad1:
                _add(*parsed_cad1)

    return candidates


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Distance géodésique en mètres entre deux points WGS84."""
    r_earth = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi * 0.5) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(dlmb * 0.5) ** 2)
    )
    return 2.0 * r_earth * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _add_in_clause(
    clauses: list[str],
    params: list[Any],
    col_sql: str,
    values: list[Any],
) -> None:
    if not values:
        return
    if len(values) == 1:
        clauses.append(f"{col_sql} = ?")
        params.append(values[0])
    else:
        ph = ",".join("?" for _ in values)
        clauses.append(f"{col_sql} IN ({ph})")
        params.extend(values)


_PLM_ARRONDISSEMENT_MAP: dict[str, tuple[str, ...]] = {
    "75056": ("75056", *(f"751{i:02d}" for i in range(1, 21))),
    "69123": ("69123", *(f"6938{i}" for i in range(1, 10))),
    "13055": ("13055", *(f"132{i:02d}" for i in range(1, 17))),
}


def _expand_plm_comm_codes(codes: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in codes:
        c = str(raw).strip().upper()
        if not c:
            continue
        for item in _PLM_ARRONDISSEMENT_MAP.get(c, (c,)):
            if item not in seen:
                seen.add(item)
                out.append(item)
    return out


def _build_filter_where(
    filters: ProjectSearchParams,
    *,
    companies_only: bool = False,
    extra_clauses: list[str] | None = None,
    extra_params: list[Any] | None = None,
    table_alias: str = "m",
) -> tuple[str, list[Any]]:
    """Compile 100 % des filtres `ProjectSearchParams` en clause SQL paramétrée sûre."""
    if table_alias:
        if not _ALIAS_RE.fullmatch(table_alias):
            raise ValueError(f"Alias SQL invalide : {table_alias!r}")
        p = f"{table_alias}."
    else:
        p = ""

    clauses: list[str] = []
    params: list[Any] = []

    # 1. Datasets
    ds_list = list(dict.fromkeys(filters.datasets))
    if ds_list and set(ds_list) != set(DATASET_ORDER):
        _add_in_clause(clauses, params, f"{p}dataset", ds_list)

    # 2. Recherche libre (SIREN/SIRET 9/14 -> permit_id -> code postal -> texte)
    if filters.q and filters.q.strip():
        q_val = filters.q.strip()
        compact = re.sub(r"\s+", "", q_val)
        mode = filters.q_mode
        if mode == "auto":
            if compact.isdigit() and len(compact) in (9, 14):
                mode = "siren"
            elif _PERMIT_ID_RE.match(q_val):
                mode = "permit_id"
            elif q_val.isdigit() and len(q_val) == 5 and not filters.postal_code:
                like = f"%{q_val.lower()}%"
                clauses.append(
                    f"({p}postal_code = ? "
                    f"OR LOWER(COALESCE({p}applicant_name, '')) LIKE ? "
                    f"OR LOWER({p}permit_id) LIKE ? "
                    f"OR LOWER(COALESCE({p}localite, '')) LIKE ? "
                    f"OR LOWER(COALESCE({p}address_line, '')) LIKE ?)"
                )
                params.extend([q_val, like, like, like, like])
                mode = "done"  # type: ignore[assignment]
            else:
                mode = "mixed"  # type: ignore[assignment]

        if mode == "permit_id":
            upper_q = q_val.upper()
            if len(upper_q) == 13:
                clauses.append(f"{p}permit_id = ?")
                params.append(upper_q)
            else:
                clauses.append(f"{p}permit_id LIKE ?")
                params.append(f"{upper_q}%")
        elif mode == "siren":
            if len(compact) == 14 and compact.isdigit():
                clauses.append(f"{p}applicant_siret = ?")
                params.append(compact)
            elif len(compact) == 9 and compact.isdigit():
                clauses.append(f"{p}applicant_siren = ?")
                params.append(compact)
            else:
                clauses.append(f"{p}applicant_siren LIKE ?")
                params.append(f"{compact}%")
        elif mode == "address":
            clauses.append(f"LOWER(COALESCE({p}address_line, '')) LIKE ?")
            params.append(f"%{q_val.lower()}%")
        elif mode == "applicant":
            clauses.append(f"LOWER(COALESCE({p}applicant_name, '')) LIKE ?")
            params.append(f"%{q_val.lower()}%")
        elif mode == "mixed":
            like = f"%{q_val.lower()}%"
            clauses.append(
                f"(LOWER(COALESCE({p}applicant_name, '')) LIKE ? "
                f"OR LOWER({p}permit_id) LIKE ? "
                f"OR LOWER(COALESCE({p}localite, '')) LIKE ? "
                f"OR LOWER(COALESCE({p}address_line, '')) LIKE ?)"
            )
            params.extend([like, like, like, like])

    # 3. Territoire
    _add_in_clause(clauses, params, f"{p}reg_code", filters.reg_codes)
    _add_in_clause(clauses, params, f"{p}dep_code", filters.dep_codes)
    _add_in_clause(clauses, params, f"{p}comm_code", _expand_plm_comm_codes(filters.comm_codes))
    if filters.postal_code and filters.postal_code.strip():
        pc = filters.postal_code.strip()
        if len(pc) == 5 and pc.isdigit():
            clauses.append(f"{p}postal_code = ?")
            params.append(pc)
        else:
            clauses.append(f"{p}postal_code LIKE ?")
            params.append(f"{pc}%")

    # 4. Critères temporels
    _add_in_clause(clauses, params, f"{p}auth_year", filters.years)
    _add_in_clause(clauses, params, f"{p}auth_month", filters.months)
    if filters.date_from:
        clauses.append(f"{p}auth_date >= ?")
        params.append(filters.date_from)
    if filters.date_to:
        clauses.append(f"{p}auth_date <= ?")
        params.append(filters.date_to)

    # 5. Facettes métier
    _add_in_clause(clauses, params, f"{p}etat_code", filters.etats)
    if filters.type_dau:
        _add_in_clause(
            clauses, params, f"{p}permit_type", [t.upper() for t in filters.type_dau]
        )
    _add_in_clause(clauses, params, f"{p}nature_code", filters.nature_projet)
    _add_in_clause(
        clauses, params, f"{p}destination_code", filters.destination_principale
    )
    _add_in_clause(clauses, params, f"{p}zone_op_code", filters.zone_op)
    if filters.rec_archi is not None:
        clauses.append(f"{p}rec_archi = ?")
        params.append(1 if filters.rec_archi else 0)
    if filters.agrivoltaique is not None:
        clauses.append(f"{p}agrivoltaique = ?")
        params.append(int(filters.agrivoltaique))

    # 6. Seuils numériques & entreprises
    if filters.min_logements is not None:
        clauses.append(f"{p}nb_logements >= ?")
        params.append(int(filters.min_logements))
    if filters.max_logements is not None:
        clauses.append(f"{p}nb_logements <= ?")
        params.append(int(filters.max_logements))
    if filters.min_surface is not None:
        clauses.append(f"{p}surface_principale >= ?")
        params.append(float(filters.min_surface))
    if filters.max_surface is not None:
        clauses.append(f"{p}surface_principale <= ?")
        params.append(float(filters.max_surface))
    if filters.min_terrain is not None:
        clauses.append(f"{p}superficie_terrain >= ?")
        params.append(float(filters.min_terrain))
    if filters.max_terrain is not None:
        clauses.append(f"{p}superficie_terrain <= ?")
        params.append(float(filters.max_terrain))

    if companies_only:
        clauses.append(f"{p}is_company = 1")

    if extra_clauses:
        clauses.extend(extra_clauses)
    if extra_params:
        params.extend(extra_params)

    return (" AND ".join(clauses) if clauses else "1=1"), params


def _build_summary_json(rec: dict[str, Any]) -> str:
    raw_json = rec.get("summary_json")
    if isinstance(raw_json, str) and raw_json.strip():
        return raw_json
    summary_obj = rec.get("summary")
    if summary_obj is not None:
        if hasattr(summary_obj, "model_dump_json"):
            return str(summary_obj.model_dump_json())
        if isinstance(summary_obj, dict):
            return json.dumps(summary_obj, ensure_ascii=False)
    fallback = {
        "dataset": rec.get("dataset"),
        "permit_id": rec.get("permit_id"),
        "permit_type": rec.get("permit_type"),
        "etat_code": rec.get("etat_code"),
        "etat_label": rec.get("etat_label") or "",
        "auth_date": rec.get("auth_date"),
        "doc_date": rec.get("doc_date"),
        "daact_date": rec.get("daact_date"),
        "depot_date": rec.get("depot_date"),
        "reg_code": rec.get("reg_code"),
        "dep_code": rec.get("dep_code"),
        "comm_code": rec.get("comm_code"),
        "postal_code": rec.get("postal_code"),
        "localite": rec.get("localite"),
        "address_line": rec.get("address_line"),
        "applicant_name": rec.get("applicant_name"),
        "applicant_siren": rec.get("applicant_siren"),
        "applicant_siret": rec.get("applicant_siret"),
        "nb_logements": rec.get("nb_logements"),
        "surface_principale": rec.get("surface_principale"),
        "superficie_terrain": rec.get("superficie_terrain"),
        "nature_code": rec.get("nature_code"),
        "destination_code": rec.get("destination_code"),
        "zone_op_code": rec.get("zone_op_code"),
    }
    return json.dumps(fallback, ensure_ascii=False)


def _format_tile_point(row: sqlite3.Row, cnt: int) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "lon": float(row["lon"]),
        "lat": float(row["lat"]),
        "props": {
            "dataset": row["dataset"],
            "permit_id": row["permit_id"],
            "parcel_id": row["parcel_id"] or "",
            "etat_code": row["etat_code"] if row["etat_code"] is not None else 0,
            "nature_code": row["nature_code"] if row["nature_code"] is not None else 0,
            "is_company": int(row["is_company"] or 0),
            "geo_precision": row["geo_precision"],
            "dep_code": row["dep_code"] or "",
            "comm_code": row["comm_code"] or "",
            "cnt": int(cnt),
        },
    }


def _row_to_inspect_item(
    row: sqlite3.Row, *, distance_m: float | None = None
) -> dict[str, Any]:
    raw_summary = row["summary_json"]
    try:
        summary = json.loads(raw_summary) if raw_summary else {}
    except (TypeError, ValueError):
        summary = {}
    if not isinstance(summary, dict):
        summary = {}

    item: dict[str, Any] = {
        **summary,
        "dataset": summary.get("dataset") or row["dataset"],
        "permit_id": summary.get("permit_id") or row["permit_id"],
        "lon": float(row["lon"]),
        "lat": float(row["lat"]),
        "parcel_id": row["parcel_id"],
        "geo_precision": row["geo_precision"],
        "geo_confidence": float(row["geo_confidence"]),
        "address_line": (
            row["address_line"]
            if row["address_line"] is not None
            else summary.get("address_line")
        ),
    }
    if distance_m is not None:
        item["distance_m"] = round(distance_m, 1)
    return item


class MapGeoStore:
    """Persistance SQLite WAL + R-Tree des dossiers géolocalisés et du cadastre."""

    _build_filter_where = staticmethod(_build_filter_where)

    def __init__(self, db_path: Path = MAP_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema_sync()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            yield conn
        finally:
            conn.close()

    def _init_schema_sync(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS map_permits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dataset TEXT NOT NULL,
                    permit_id TEXT NOT NULL,
                    lon REAL NOT NULL,
                    lat REAL NOT NULL,
                    geo_precision TEXT NOT NULL,
                    geo_confidence REAL NOT NULL,
                    parcel_id TEXT,
                    section_id TEXT,
                    reg_code TEXT,
                    dep_code TEXT,
                    comm_code TEXT,
                    postal_code TEXT,
                    localite TEXT,
                    permit_type TEXT,
                    etat_code INTEGER,
                    etat_label TEXT,
                    auth_date TEXT,
                    auth_year INTEGER,
                    auth_month TEXT,
                    doc_date TEXT,
                    daact_date TEXT,
                    depot_date TEXT,
                    nature_code INTEGER,
                    destination_code INTEGER,
                    zone_op_code INTEGER,
                    rec_archi INTEGER,
                    agrivoltaique INTEGER,
                    applicant_name TEXT,
                    applicant_siren TEXT,
                    applicant_siret TEXT,
                    is_company INTEGER NOT NULL DEFAULT 0,
                    nb_logements INTEGER,
                    surface_principale REAL,
                    superficie_terrain REAL,
                    address_line TEXT,
                    summary_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(dataset, permit_id)
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS map_permits_rtree USING rtree(
                    id,
                    min_lon, max_lon,
                    min_lat, max_lat
                );

                CREATE TABLE IF NOT EXISTS commune_cadastre_cache (
                    comm_code TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    parcel_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cadastre_parcels (
                    parcel_id TEXT PRIMARY KEY,
                    comm_code TEXT NOT NULL,
                    sec_norm TEXT NOT NULL,
                    num_norm TEXT NOT NULL,
                    lon REAL NOT NULL,
                    lat REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_cadastre_parcels_lookup
                    ON cadastre_parcels(comm_code, sec_norm, num_norm);

                CREATE TABLE IF NOT EXISTS map_index_meta (
                    scope_key TEXT PRIMARY KEY,
                    scope_label TEXT NOT NULL,
                    row_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_map_permits_ds_pid
                    ON map_permits(dataset, permit_id);
                CREATE INDEX IF NOT EXISTS idx_map_permits_dep_etat
                    ON map_permits(dep_code, etat_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_comm
                    ON map_permits(comm_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_reg
                    ON map_permits(reg_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_postal
                    ON map_permits(postal_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_auth_date
                    ON map_permits(auth_date);
                CREATE INDEX IF NOT EXISTS idx_map_permits_auth_ym
                    ON map_permits(auth_year, auth_month);
                CREATE INDEX IF NOT EXISTS idx_map_permits_nature
                    ON map_permits(nature_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_dest
                    ON map_permits(destination_code);
                CREATE INDEX IF NOT EXISTS idx_map_permits_company
                    ON map_permits(is_company);
                CREATE INDEX IF NOT EXISTS idx_map_permits_siren
                    ON map_permits(applicant_siren);
                CREATE INDEX IF NOT EXISTS idx_map_permits_parcel
                    ON map_permits(parcel_id);
                CREATE INDEX IF NOT EXISTS idx_map_permits_precision
                    ON map_permits(geo_precision);
                """
            )
            conn.commit()

    def _upsert_permits_sync(
        self,
        records: list[dict[str, Any]],
        *,
        scope_key: str | None = None,
        scope_label: str | None = None,
    ) -> int:
        now = _now_iso()
        upsert_sql = """
            INSERT INTO map_permits (
                dataset, permit_id, lon, lat, geo_precision, geo_confidence,
                parcel_id, section_id, reg_code, dep_code, comm_code, postal_code, localite,
                permit_type, etat_code, etat_label, auth_date, auth_year, auth_month,
                doc_date, daact_date, depot_date, nature_code, destination_code, zone_op_code,
                rec_archi, agrivoltaique, applicant_name, applicant_siren, applicant_siret,
                is_company, nb_logements, surface_principale, superficie_terrain,
                address_line, summary_json, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?
            )
            ON CONFLICT(dataset, permit_id) DO UPDATE SET
                lon = excluded.lon,
                lat = excluded.lat,
                geo_precision = excluded.geo_precision,
                geo_confidence = excluded.geo_confidence,
                parcel_id = excluded.parcel_id,
                section_id = excluded.section_id,
                reg_code = excluded.reg_code,
                dep_code = excluded.dep_code,
                comm_code = excluded.comm_code,
                postal_code = excluded.postal_code,
                localite = excluded.localite,
                permit_type = excluded.permit_type,
                etat_code = excluded.etat_code,
                etat_label = excluded.etat_label,
                auth_date = excluded.auth_date,
                auth_year = excluded.auth_year,
                auth_month = excluded.auth_month,
                doc_date = excluded.doc_date,
                daact_date = excluded.daact_date,
                depot_date = excluded.depot_date,
                nature_code = excluded.nature_code,
                destination_code = excluded.destination_code,
                zone_op_code = excluded.zone_op_code,
                rec_archi = excluded.rec_archi,
                agrivoltaique = excluded.agrivoltaique,
                applicant_name = excluded.applicant_name,
                applicant_siren = excluded.applicant_siren,
                applicant_siret = excluded.applicant_siret,
                is_company = excluded.is_company,
                nb_logements = excluded.nb_logements,
                surface_principale = excluded.surface_principale,
                superficie_terrain = excluded.superficie_terrain,
                address_line = excluded.address_line,
                summary_json = excluded.summary_json,
                updated_at = excluded.updated_at
        """
        rtree_sql = (
            "INSERT OR REPLACE INTO map_permits_rtree "
            "(id, min_lon, max_lon, min_lat, max_lat) VALUES (?, ?, ?, ?, ?)"
        )

        count = 0
        with self._connect() as conn:
            try:
                for rec in records:
                    dataset = str(rec.get("dataset") or "").strip()
                    permit_id = str(rec.get("permit_id") or "").strip()
                    lon = _safe_finite_float(rec.get("lon"))
                    lat = _safe_finite_float(rec.get("lat"))
                    if not dataset or not permit_id or lon is None or lat is None:
                        continue

                    auth_date = rec.get("auth_date")
                    auth_date_str = str(auth_date).strip() if auth_date else None
                    auth_year = _norm_auth_year(rec.get("auth_year"), auth_date_str)
                    auth_month = _norm_auth_month(rec.get("auth_month"), auth_date_str)

                    geo_precision = str(rec.get("geo_precision") or "commune").strip()
                    geo_conf = _safe_finite_float(rec.get("geo_confidence"))
                    if geo_conf is None:
                        geo_conf = 1.0 if geo_precision == "parcel" else (
                            0.8 if geo_precision == "address" else 0.4
                        )

                    raw_is_company = rec.get("is_company")
                    if raw_is_company is not None:
                        is_company = 1 if bool(int(raw_is_company) if isinstance(raw_is_company, (int, float)) else raw_is_company) else 0
                    else:
                        is_company = (
                            1
                            if (rec.get("applicant_siren") or rec.get("applicant_siret"))
                            else 0
                        )

                    updated_at = str(rec.get("updated_at") or now)
                    summary_json = _build_summary_json(rec)

                    conn.execute(
                        upsert_sql,
                        (
                            dataset,
                            permit_id,
                            lon,
                            lat,
                            geo_precision,
                            geo_conf,
                            rec.get("parcel_id"),
                            rec.get("section_id"),
                            rec.get("reg_code"),
                            rec.get("dep_code"),
                            rec.get("comm_code"),
                            rec.get("postal_code"),
                            rec.get("localite"),
                            rec.get("permit_type"),
                            to_int(rec.get("etat_code")),
                            rec.get("etat_label"),
                            auth_date_str,
                            auth_year,
                            auth_month,
                            rec.get("doc_date"),
                            rec.get("daact_date"),
                            rec.get("depot_date"),
                            to_int(rec.get("nature_code")),
                            to_int(rec.get("destination_code")),
                            to_int(rec.get("zone_op_code")),
                            _norm_rec_archi(rec.get("rec_archi")),
                            to_int(rec.get("agrivoltaique")),
                            rec.get("applicant_name"),
                            rec.get("applicant_siren"),
                            rec.get("applicant_siret"),
                            is_company,
                            to_int(rec.get("nb_logements")),
                            _safe_finite_float(rec.get("surface_principale")),
                            _safe_finite_float(rec.get("superficie_terrain")),
                            rec.get("address_line"),
                            summary_json,
                            updated_at,
                        ),
                    )
                    id_row = conn.execute(
                        "SELECT id FROM map_permits WHERE dataset = ? AND permit_id = ?",
                        (dataset, permit_id),
                    ).fetchone()
                    if id_row is not None:
                        conn.execute(
                            rtree_sql,
                            (int(id_row["id"]), lon, lon, lat, lat),
                        )
                    count += 1

                if scope_key:
                    eff_label = scope_label or scope_key
                    conn.execute(
                        """
                        INSERT INTO map_index_meta (scope_key, scope_label, row_count, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(scope_key) DO UPDATE SET
                            scope_label = excluded.scope_label,
                            row_count = excluded.row_count,
                            updated_at = excluded.updated_at
                        """,
                        (scope_key, eff_label, count, now),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return count

    async def upsert_permits(
        self,
        records: list[dict[str, Any]],
        *,
        scope_key: str | None = None,
        scope_label: str | None = None,
    ) -> int:
        return await asyncio.to_thread(
            self._upsert_permits_sync,
            records,
            scope_key=scope_key,
            scope_label=scope_label,
        )

    def _get_cached_cadastre_communes_sync(self, comm_codes: list[str]) -> set[str]:
        cleaned = list(
            dict.fromkeys(
                str(c).strip() for c in comm_codes if c is not None and str(c).strip()
            )
        )
        if not cleaned:
            return set()
        found: set[str] = set()
        with self._connect() as conn:
            for i in range(0, len(cleaned), _SQLITE_CHUNK_SIZE):
                chunk = cleaned[i : i + _SQLITE_CHUNK_SIZE]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT comm_code FROM commune_cadastre_cache WHERE comm_code IN ({ph})",
                    chunk,
                ).fetchall()
                for row in rows:
                    found.add(str(row["comm_code"]))
        return found

    async def get_cached_cadastre_communes(self, comm_codes: list[str]) -> set[str]:
        return await asyncio.to_thread(
            self._get_cached_cadastre_communes_sync, comm_codes
        )

    def _lookup_cadastre_matches_sync(
        self, keys: list[tuple[str, str, str]]
    ) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
        if not keys:
            return {}
        by_comm: dict[str, dict[tuple[str, str], list[tuple[str, str, str]]]] = {}
        for raw_comm, raw_sec, raw_num in keys:
            comm = str(raw_comm).strip()
            sec = str(raw_sec).strip().upper()
            num = str(raw_num).strip().upper()
            if not comm or not sec or not num:
                continue
            orig_key = (raw_comm, raw_sec, raw_num)
            comm_map = by_comm.setdefault(comm, {})
            bucket = comm_map.setdefault((sec, num), [])
            if orig_key not in bucket:
                bucket.append(orig_key)

        results: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        if not by_comm:
            return results

        with self._connect() as conn:
            for comm, sec_num_map in by_comm.items():
                secs = list(dict.fromkeys(sec for sec, _ in sec_num_map))
                for i in range(0, len(secs), _SQLITE_CHUNK_SIZE):
                    sec_chunk = secs[i : i + _SQLITE_CHUNK_SIZE]
                    ph = ",".join("?" for _ in sec_chunk)
                    rows = conn.execute(
                        f"""
                        SELECT parcel_id, sec_norm, num_norm, lon, lat
                        FROM cadastre_parcels
                        WHERE comm_code = ? AND sec_norm IN ({ph})
                        """,
                        [comm, *sec_chunk],
                    ).fetchall()
                    for row in rows:
                        sn_key = (
                            str(row["sec_norm"]).strip().upper(),
                            str(row["num_norm"]).strip().upper(),
                        )
                        orig_keys = sec_num_map.get(sn_key)
                        if not orig_keys:
                            continue
                        payload = {
                            "parcel_id": row["parcel_id"],
                            "lon": float(row["lon"]),
                            "lat": float(row["lat"]),
                        }
                        for orig_key in orig_keys:
                            results.setdefault(orig_key, []).append(payload)
        return results

    async def lookup_cadastre_matches(
        self, keys: list[tuple[str, str, str]]
    ) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
        return await asyncio.to_thread(self._lookup_cadastre_matches_sync, keys)

    def _save_commune_cadastre_in_conn(
        self,
        conn: sqlite3.Connection,
        comm_code: str,
        parcels: list[dict[str, Any]],
        *,
        status: str = "ok",
    ) -> list[dict[str, Any]]:
        comm = str(comm_code).strip()
        if not comm:
            raise ValueError("comm_code ne peut pas être vide.")

        valid_parcels: list[dict[str, Any]] = []
        for p in parcels:
            pid = str(p.get("parcel_id") or p.get("id") or "").strip()
            raw_sec = p.get("sec_norm") if p.get("sec_norm") is not None else p.get("section")
            raw_num = p.get("num_norm") if p.get("num_norm") is not None else p.get("numero")
            sec_norm = str(raw_sec or "").strip().upper()
            num_norm = str(raw_num or "").strip().upper()
            lon = _safe_finite_float(p.get("lon"))
            lat = _safe_finite_float(p.get("lat"))
            if not pid or lon is None or lat is None:
                continue
            valid_parcels.append(
                {
                    "parcel_id": pid,
                    "comm_code": comm,
                    "sec_norm": sec_norm,
                    "num_norm": num_norm,
                    "lon": lon,
                    "lat": lat,
                }
            )

        conn.execute("DELETE FROM cadastre_parcels WHERE comm_code = ?", (comm,))
        if valid_parcels:
            conn.executemany(
                """
                INSERT OR REPLACE INTO cadastre_parcels (
                    parcel_id, comm_code, sec_norm, num_norm, lon, lat
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        vp["parcel_id"],
                        vp["comm_code"],
                        vp["sec_norm"],
                        vp["num_norm"],
                        vp["lon"],
                        vp["lat"],
                    )
                    for vp in valid_parcels
                ],
            )

        conn.execute(
            """
            INSERT INTO commune_cadastre_cache (comm_code, status, parcel_count, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(comm_code) DO UPDATE SET
                status = excluded.status,
                parcel_count = excluded.parcel_count,
                updated_at = excluded.updated_at
            """,
            (comm, status, len(valid_parcels), _now_iso()),
        )
        return valid_parcels

    def _save_commune_cadastre_sync(
        self,
        comm_code: str,
        parcels: list[dict[str, Any]],
        *,
        status: str = "ok",
    ) -> None:
        with self._connect() as conn:
            try:
                self._save_commune_cadastre_in_conn(
                    conn, comm_code, parcels, status=status
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    async def save_commune_cadastre(
        self,
        comm_code: str,
        parcels: list[dict[str, Any]],
        *,
        status: str = "ok",
    ) -> None:
        await asyncio.to_thread(
            self._save_commune_cadastre_sync, comm_code, parcels, status=status
        )

    def _upgrade_commune_with_cadastre_sync(
        self,
        comm_code: str,
        parcels: list[dict[str, Any]],
        *,
        status: str = "ok",
    ) -> int:
        comm = str(comm_code).strip()
        now = _now_iso()
        upgraded = 0

        with self._connect() as conn:
            try:
                valid_parcels = self._save_commune_cadastre_in_conn(
                    conn, comm, parcels, status=status
                )
                if not valid_parcels:
                    conn.commit()
                    return 0

                by_parcel_id: dict[str, dict[str, Any]] = {}
                by_suffix: dict[str, dict[str, Any]] = {}
                by_sec_num: dict[tuple[str, str], dict[str, Any]] = {}

                for vp in valid_parcels:
                    pid_up = vp["parcel_id"].upper()
                    by_parcel_id[pid_up] = vp
                    if len(pid_up) >= 6:
                        by_suffix.setdefault(pid_up[-6:], vp)
                    if len(pid_up) >= 9:
                        by_suffix.setdefault(pid_up[-9:], vp)

                    sn_key = (_canon_sec(vp["sec_norm"]), _canon_num(vp["num_norm"]))
                    if sn_key[0] and sn_key[1]:
                        by_sec_num.setdefault(sn_key, vp)
                    else:
                        parsed_vp = _parse_sec_num_token(pid_up)
                        if parsed_vp:
                            by_sec_num.setdefault(parsed_vp, vp)

                rows = conn.execute(
                    """
                    SELECT id, parcel_id, section_id, summary_json
                    FROM map_permits
                    WHERE comm_code = ? AND geo_precision != 'parcel'
                    """,
                    (comm,),
                ).fetchall()

                for row in rows:
                    matched: dict[str, Any] | None = None
                    raw_pid = str(row["parcel_id"] or "").strip().upper()
                    if raw_pid:
                        matched = by_parcel_id.get(raw_pid) or by_suffix.get(raw_pid)

                    if matched is None:
                        for sn_cand in _extract_sec_num_candidates(
                            row["parcel_id"], row["section_id"], row["summary_json"]
                        ):
                            matched = by_sec_num.get(sn_cand)
                            if matched is not None:
                                break

                    if matched is None:
                        continue

                    row_id = int(row["id"])
                    new_lon = float(matched["lon"])
                    new_lat = float(matched["lat"])
                    new_sec = matched["sec_norm"] or row["section_id"]
                    conn.execute(
                        """
                        UPDATE map_permits
                        SET lon = ?,
                            lat = ?,
                            geo_precision = 'parcel',
                            geo_confidence = 1.0,
                            parcel_id = ?,
                            section_id = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (new_lon, new_lat, matched["parcel_id"], new_sec, now, row_id),
                    )
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO map_permits_rtree (
                            id, min_lon, max_lon, min_lat, max_lat
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (row_id, new_lon, new_lon, new_lat, new_lat),
                    )
                    upgraded += 1

                conn.commit()
            except Exception:
                conn.rollback()
                raise

        return upgraded

    async def upgrade_commune_with_cadastre(
        self,
        comm_code: str,
        parcels: list[dict[str, Any]],
        *,
        status: str = "ok",
    ) -> int:
        return await asyncio.to_thread(
            self._upgrade_commune_with_cadastre_sync,
            comm_code,
            parcels,
            status=status,
        )

    def _query_tile_points_sync(
        self,
        z: int,
        x: int,
        y: int,
        bbox: tuple[float, float, float, float],
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
    ) -> list[dict[str, Any]]:
        eff_bbox = bbox if bbox else tile_xyz_to_bbox(z, x, y)
        min_lon, min_lat, max_lon, max_lat = eff_bbox

        where_sql, params = _build_filter_where(
            filters,
            companies_only=companies_only,
            extra_clauses=[
                "r.min_lon <= ?",
                "r.max_lon >= ?",
                "r.min_lat <= ?",
                "r.max_lat >= ?",
            ],
            extra_params=[max_lon, min_lon, max_lat, min_lat],
            table_alias="m",
        )

        base_select = """
            SELECT m.id, m.lon, m.lat, m.dataset, m.permit_id, m.parcel_id,
                   m.etat_code, m.nature_code, m.is_company, m.geo_precision,
                   m.dep_code, m.comm_code, m.auth_date
            FROM map_permits m
            JOIN map_permits_rtree r ON r.id = m.id
        """

        if z >= 13:
            sql = f"""
                {base_select}
                WHERE {where_sql}
                ORDER BY
                    CASE m.geo_precision
                        WHEN 'parcel' THEN 0
                        WHEN 'address' THEN 1
                        WHEN 'commune' THEN 2
                        ELSE 3
                    END ASC,
                    (m.auth_date IS NULL) ASC,
                    m.auth_date DESC,
                    m.id ASC
                LIMIT ?
            """
            with self._connect() as conn:
                rows = conn.execute(sql, [*params, _HIGH_ZOOM_LIMIT]).fetchall()
            return [_format_tile_point(row, 1) for row in rows]

        # z <= 12 : échantillonnage spatial déterministe en grille Web Mercator
        grid_size = 32 if z <= 6 else (44 if z <= 9 else 64)
        z_eff = max(0, min(22, int(z)))
        n_tiles = float(1 << z_eff)

        with self._connect() as conn:
            rows = conn.execute(f"{base_select} WHERE {where_sql}", params).fetchall()

        # cell -> [count, best_prec_rank, best_auth_date, best_id, best_row]
        cells: dict[tuple[int, int], list[Any]] = {}
        for row in rows:
            lon = float(row["lon"])
            lat = max(-_MAX_MERCATOR_LAT, min(_MAX_MERCATOR_LAT, float(row["lat"])))
            mx = (lon + 180.0) / 360.0
            lat_rad = math.radians(lat)
            my = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) * 0.5
            cx = math.floor((mx * n_tiles - x) * grid_size)
            cy = math.floor((my * n_tiles - y) * grid_size)
            cell_key = (cx, cy)

            cand_prec = _PRECISION_RANK.get(row["geo_precision"], 0)
            cand_date = row["auth_date"] or ""
            cand_id = int(row["id"])

            entry = cells.get(cell_key)
            if entry is None:
                cells[cell_key] = [1, cand_prec, cand_date, cand_id, row]
            else:
                entry[0] += 1
                best_prec, best_date, best_id = entry[1], entry[2], entry[3]
                if (
                    cand_prec > best_prec
                    or (cand_prec == best_prec and cand_date > best_date)
                    or (
                        cand_prec == best_prec
                        and cand_date == best_date
                        and cand_id < best_id
                    )
                ):
                    entry[1] = cand_prec
                    entry[2] = cand_date
                    entry[3] = cand_id
                    entry[4] = row

        entries = list(cells.values())
        if len(entries) > _LOW_ZOOM_LIMIT:
            entries.sort(
                key=lambda e: (-e[0], -e[1], _RevStr(e[2]), e[3]),
            )
            entries = entries[:_LOW_ZOOM_LIMIT]

        return [_format_tile_point(e[4], e[0]) for e in entries]

    async def query_tile_points(
        self,
        z: int,
        x: int,
        y: int,
        bbox: tuple[float, float, float, float],
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self._query_tile_points_sync,
            z,
            x,
            y,
            bbox,
            filters,
            companies_only=companies_only,
        )

    def _query_choropleth_sync(
        self,
        level: str,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parent_code: str | None = None,
    ) -> dict[str, Any]:
        col = _CHOROPLETH_COL_MAP.get(level)
        if col is None:
            raise ValueError(f"Niveau choroplèthe non supporté : {level!r}")

        extra_clauses = [f"m.{col} IS NOT NULL", f"m.{col} != ''"]
        extra_params: list[Any] = []
        if parent_code and parent_code.strip():
            parent_col = "dep_code" if level == "commune" else "reg_code"
            extra_clauses.append(f"m.{parent_col} = ?")
            extra_params.append(parent_code.strip())

        where_sql, params = _build_filter_where(
            filters,
            companies_only=companies_only,
            extra_clauses=extra_clauses,
            extra_params=extra_params,
            table_alias="m",
        )

        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    m.{col} AS code,
                    COUNT(*) AS count,
                    COALESCE(SUM(COALESCE(m.nb_logements, 0)), 0) AS logements,
                    COALESCE(SUM(COALESCE(m.surface_principale, 0.0)), 0.0) AS surface
                FROM map_permits m
                WHERE {where_sql}
                GROUP BY m.{col}
                """,
                params,
            ).fetchall()

        items: dict[str, dict[str, Any]] = {}
        counts: list[int] = []
        for row in rows:
            cnt = int(row["count"])
            items[str(row["code"])] = {
                "count": cnt,
                "logements": int(row["logements"] or 0),
                "surface": round(float(row["surface"] or 0.0), 1),
            }
            counts.append(cnt)

        if counts:
            counts.sort()
            bounds = {
                "min": counts[0],
                "pivot": counts[len(counts) // 2],
                "max": counts[-1],
            }
        else:
            bounds = {"min": 0, "pivot": 0, "max": 0}

        return {
            "level": level,
            "items": items,
            "bounds": bounds,
        }

    async def query_choropleth(
        self,
        level: str,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parent_code: str | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._query_choropleth_sync,
            level,
            filters,
            companies_only=companies_only,
            parent_code=parent_code,
        )

    def _query_stats_sync(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        level: str = "france",
        code: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        extra_clauses: list[str] = []
        extra_params: list[Any] = []
        join_sql = ""

        if level != "france" and code and code.strip():
            scope_col = _STATS_SCOPE_COL_MAP.get(level)
            if scope_col is None:
                raise ValueError(f"Niveau de périmètre stats invalide : {level!r}")
            clean_code = code.strip()
            if level == "commune":
                _add_in_clause(extra_clauses, extra_params, f"m.{scope_col}", _expand_plm_comm_codes([clean_code]))
            else:
                extra_clauses.append(f"m.{scope_col} = ?")
                extra_params.append(clean_code)

        if bbox is not None:
            min_lon, min_lat, max_lon, max_lat = bbox
            join_sql = "JOIN map_permits_rtree r ON r.id = m.id"
            extra_clauses.extend(
                [
                    "r.min_lon <= ?",
                    "r.max_lon >= ?",
                    "r.min_lat <= ?",
                    "r.max_lat >= ?",
                ]
            )
            extra_params.extend([max_lon, min_lon, max_lat, min_lat])

        where_sql, params = _build_filter_where(
            filters,
            companies_only=companies_only,
            extra_clauses=extra_clauses,
            extra_params=extra_params,
            table_alias="m",
        )

        with self._connect() as conn:
            totals_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN m.is_company = 1 THEN 1 ELSE 0 END), 0) AS companies_count,
                    COALESCE(SUM(COALESCE(m.nb_logements, 0)), 0) AS sum_logements,
                    COALESCE(SUM(COALESCE(m.surface_principale, 0.0)), 0.0) AS sum_surface_m2
                FROM map_permits m
                {join_sql}
                WHERE {where_sql}
                """,
                params,
            ).fetchone()

            ds_rows = conn.execute(
                f"""
                SELECT m.dataset, COUNT(*) AS cnt
                FROM map_permits m
                {join_sql}
                WHERE {where_sql}
                GROUP BY m.dataset
                """,
                params,
            ).fetchall()

            prec_rows = conn.execute(
                f"""
                SELECT m.geo_precision, COUNT(*) AS cnt
                FROM map_permits m
                {join_sql}
                WHERE {where_sql}
                GROUP BY m.geo_precision
                """,
                params,
            ).fetchall()

            timeline_rows = conn.execute(
                f"""
                SELECT
                    CASE
                        WHEN m.auth_date IS NOT NULL AND LENGTH(m.auth_date) >= 7
                            THEN substr(m.auth_date, 1, 7)
                        ELSE printf('%04d-%s', m.auth_year, m.auth_month)
                    END AS ym,
                    COUNT(*) AS cnt,
                    COALESCE(SUM(COALESCE(m.nb_logements, 0)), 0) AS logements,
                    COALESCE(SUM(COALESCE(m.surface_principale, 0.0)), 0.0) AS surface
                FROM map_permits m
                {join_sql}
                WHERE {where_sql}
                  AND (
                      (m.auth_date IS NOT NULL AND LENGTH(m.auth_date) >= 7)
                      OR (m.auth_year IS NOT NULL AND m.auth_month IS NOT NULL)
                  )
                GROUP BY ym
                ORDER BY ym ASC
                """,
                params,
            ).fetchall()

            etat_rows = conn.execute(
                f"""
                SELECT
                    m.etat_code,
                    MAX(m.etat_label) AS etat_label,
                    COUNT(*) AS cnt
                FROM map_permits m
                {join_sql}
                WHERE {where_sql} AND m.etat_code IS NOT NULL
                GROUP BY m.etat_code
                ORDER BY cnt DESC, m.etat_code ASC
                """,
                params,
            ).fetchall()

        by_dataset: dict[str, int] = {ds: 0 for ds in DATASET_ORDER}
        for row in ds_rows:
            by_dataset[str(row["dataset"])] = int(row["cnt"])

        by_precision: dict[str, int] = {"parcel": 0, "address": 0, "commune": 0}
        for row in prec_rows:
            by_precision[str(row["geo_precision"])] = int(row["cnt"])

        timeline_monthly = [
            {
                "month": row["ym"],
                "count": int(row["cnt"]),
                "logements": int(row["logements"] or 0),
                "surface": round(float(row["surface"] or 0.0), 1),
            }
            for row in timeline_rows
            if row["ym"]
        ]

        distribution_etat = [
            {
                "etat_code": int(row["etat_code"]),
                "etat_label": row["etat_label"] or str(row["etat_code"]),
                "count": int(row["cnt"]),
            }
            for row in etat_rows
        ]

        return {
            "total": int(totals_row["total"]) if totals_row else 0,
            "companies_count": int(totals_row["companies_count"] or 0) if totals_row else 0,
            "sum_logements": int(totals_row["sum_logements"] or 0) if totals_row else 0,
            "sum_surface_m2": round(float(totals_row["sum_surface_m2"] or 0.0), 1)
            if totals_row
            else 0.0,
            "by_dataset": by_dataset,
            "by_precision": by_precision,
            "timeline_monthly": timeline_monthly,
            "distribution_etat": distribution_etat,
        }

    async def query_stats(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        level: str = "france",
        code: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._query_stats_sync,
            filters,
            companies_only=companies_only,
            level=level,
            code=code,
            bbox=bbox,
        )

    def _query_inspect_sync(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parcel_id: str | None = None,
        dataset: str | None = None,
        permit_id: str | None = None,
        lon: float | None = None,
        lat: float | None = None,
        radius_m: float = 45.0,
    ) -> list[dict[str, Any]]:
        clean_parcel = parcel_id.strip() if parcel_id and parcel_id.strip() else None
        clean_ds = dataset.strip() if dataset and dataset.strip() else None
        clean_pid = permit_id.strip() if permit_id and permit_id.strip() else None

        with self._connect() as conn:
            # 1. Cible explicite (dataset, permit_id) + co-localisés même parcelle / <= 10m
            if clean_ds and clean_pid:
                extra_clauses = ["m.dataset = ?", "m.permit_id = ?"]
                extra_params: list[Any] = [clean_ds, clean_pid]
                if clean_parcel:
                    extra_clauses.append("m.parcel_id = ?")
                    extra_params.append(clean_parcel)
                target_where, target_params = _build_filter_where(
                    filters,
                    companies_only=companies_only,
                    extra_clauses=extra_clauses,
                    extra_params=extra_params,
                    table_alias="m",
                )
                target = conn.execute(
                    f"SELECT m.* FROM map_permits m WHERE {target_where} LIMIT 1",
                    target_params,
                ).fetchone()
                if target is None:
                    return []

                t_id = int(target["id"])
                t_lon = float(target["lon"])
                t_lat = float(target["lat"])
                t_parcel = clean_parcel or (
                    str(target["parcel_id"]).strip()
                    if target["parcel_id"] and str(target["parcel_id"]).strip()
                    else None
                )

                cos_lat = max(0.05, abs(math.cos(math.radians(t_lat))))
                dlat = _INSPECT_COLOCATED_RADIUS_M / 111320.0
                dlon = _INSPECT_COLOCATED_RADIUS_M / (111320.0 * cos_lat)
                rtree_where, rtree_params = _build_filter_where(
                    filters,
                    companies_only=companies_only,
                    extra_clauses=[
                        "r.min_lon <= ?",
                        "r.max_lon >= ?",
                        "r.min_lat <= ?",
                        "r.max_lat >= ?",
                    ],
                    extra_params=[
                        t_lon + dlon,
                        t_lon - dlon,
                        t_lat + dlat,
                        t_lat - dlat,
                    ],
                    table_alias="m",
                )
                near_rows = conn.execute(
                    f"""
                    SELECT m.*
                    FROM map_permits m
                    JOIN map_permits_rtree r ON r.id = m.id
                    WHERE {rtree_where}
                    """,
                    rtree_params,
                ).fetchall()

                seen_by_id: dict[int, sqlite3.Row] = {t_id: target}
                for row in near_rows:
                    rid = int(row["id"])
                    if rid in seen_by_id:
                        continue
                    if (
                        _haversine_m(t_lon, t_lat, float(row["lon"]), float(row["lat"]))
                        <= _INSPECT_COLOCATED_RADIUS_M
                    ):
                        seen_by_id[rid] = row

                if t_parcel:
                    p_where, p_params = _build_filter_where(
                        filters,
                        companies_only=companies_only,
                        extra_clauses=["m.parcel_id = ?"],
                        extra_params=[t_parcel],
                        table_alias="m",
                    )
                    parcel_rows = conn.execute(
                        f"SELECT m.* FROM map_permits m WHERE {p_where}",
                        p_params,
                    ).fetchall()
                    for row in parcel_rows:
                        seen_by_id.setdefault(int(row["id"]), row)

                ordered_rows = sorted(
                    seen_by_id.values(),
                    key=lambda r: (
                        0 if int(r["id"]) == t_id else 1,
                        0 if r["auth_date"] else 1,
                        _RevStr(r["auth_date"] or ""),
                        int(r["id"]),
                    ),
                )[:_INSPECT_LIMIT]
                return [_row_to_inspect_item(r) for r in ordered_rows]

            # 2. Cible par parcel_id
            if clean_parcel:
                where_sql, params = _build_filter_where(
                    filters,
                    companies_only=companies_only,
                    extra_clauses=["m.parcel_id = ?"],
                    extra_params=[clean_parcel],
                    table_alias="m",
                )
                rows = conn.execute(
                    f"""
                    SELECT m.*
                    FROM map_permits m
                    WHERE {where_sql}
                    ORDER BY (m.auth_date IS NULL) ASC, m.auth_date DESC, m.id ASC
                    LIMIT ?
                    """,
                    [*params, _INSPECT_LIMIT],
                ).fetchall()
                return [_row_to_inspect_item(r) for r in rows]

            # 3. Cible par coordonnées (lon, lat) + rayon R-Tree + Haversine
            if lon is not None and lat is not None:
                r_m = max(1.0, float(radius_m))
                cos_lat = max(0.05, abs(math.cos(math.radians(lat))))
                dlat = r_m / 111320.0
                dlon = r_m / (111320.0 * cos_lat)
                where_sql, params = _build_filter_where(
                    filters,
                    companies_only=companies_only,
                    extra_clauses=[
                        "r.min_lon <= ?",
                        "r.max_lon >= ?",
                        "r.min_lat <= ?",
                        "r.max_lat >= ?",
                    ],
                    extra_params=[lon + dlon, lon - dlon, lat + dlat, lat - dlat],
                    table_alias="m",
                )
                rows = conn.execute(
                    f"""
                    SELECT m.*
                    FROM map_permits m
                    JOIN map_permits_rtree r ON r.id = m.id
                    WHERE {where_sql}
                    """,
                    params,
                ).fetchall()

                within_radius: list[tuple[float, sqlite3.Row]] = []
                for row in rows:
                    dist = _haversine_m(lon, lat, float(row["lon"]), float(row["lat"]))
                    if dist <= r_m:
                        within_radius.append((dist, row))

                within_radius.sort(
                    key=lambda pair: (
                        round(pair[0], 3),
                        0 if pair[1]["auth_date"] else 1,
                        _RevStr(pair[1]["auth_date"] or ""),
                        int(pair[1]["id"]),
                    )
                )
                return [
                    _row_to_inspect_item(row, distance_m=dist)
                    for dist, row in within_radius[:_INSPECT_LIMIT]
                ]

            # 4. Repli : dossiers correspondant au filtre actif
            where_sql, params = _build_filter_where(
                filters, companies_only=companies_only, table_alias="m"
            )
            rows = conn.execute(
                f"""
                SELECT m.*
                FROM map_permits m
                WHERE {where_sql}
                ORDER BY (m.auth_date IS NULL) ASC, m.auth_date DESC, m.id ASC
                LIMIT ?
                """,
                [*params, _INSPECT_LIMIT],
            ).fetchall()
            return [_row_to_inspect_item(r) for r in rows]

    async def query_inspect(
        self,
        filters: ProjectSearchParams,
        *,
        companies_only: bool = False,
        parcel_id: str | None = None,
        dataset: str | None = None,
        permit_id: str | None = None,
        lon: float | None = None,
        lat: float | None = None,
        radius_m: float = 45.0,
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self._query_inspect_sync,
            filters,
            companies_only=companies_only,
            parcel_id=parcel_id,
            dataset=dataset,
            permit_id=permit_id,
            lon=lon,
            lat=lat,
            radius_m=radius_m,
        )

    def _get_status_sync(self) -> dict[str, Any]:
        with self._connect() as conn:
            agg_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    MIN(CASE WHEN auth_date IS NOT NULL AND auth_date != '' THEN auth_date END) AS min_auth_date,
                    MAX(CASE WHEN auth_date IS NOT NULL AND auth_date != '' THEN auth_date END) AS max_auth_date
                FROM map_permits
                """
            ).fetchone()

            ds_rows = conn.execute(
                "SELECT dataset, COUNT(*) AS cnt FROM map_permits GROUP BY dataset"
            ).fetchall()

            prec_rows = conn.execute(
                "SELECT geo_precision, COUNT(*) AS cnt FROM map_permits GROUP BY geo_precision"
            ).fetchall()

            cad_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM commune_cadastre_cache"
            ).fetchone()

            scope_rows = conn.execute(
                """
                SELECT scope_key, scope_label, row_count, updated_at
                FROM map_index_meta
                ORDER BY updated_at DESC, scope_key ASC
                """
            ).fetchall()

        by_dataset: dict[str, int] = {ds: 0 for ds in DATASET_ORDER}
        for row in ds_rows:
            by_dataset[str(row["dataset"])] = int(row["cnt"])

        by_precision: dict[str, int] = {"parcel": 0, "address": 0, "commune": 0}
        for row in prec_rows:
            by_precision[str(row["geo_precision"])] = int(row["cnt"])

        return {
            "total": int(agg_row["total"]) if agg_row else 0,
            "by_dataset": by_dataset,
            "by_precision": by_precision,
            "cadastre_communes_cached": int(cad_row["cnt"]) if cad_row else 0,
            "min_auth_date": agg_row["min_auth_date"] if agg_row else None,
            "max_auth_date": agg_row["max_auth_date"] if agg_row else None,
            "scopes": [
                {
                    "scope_key": row["scope_key"],
                    "scope_label": row["scope_label"],
                    "row_count": int(row["row_count"] or 0),
                    "updated_at": row["updated_at"],
                }
                for row in scope_rows
            ],
        }

    async def get_status(self) -> dict[str, Any]:
        return await asyncio.to_thread(self._get_status_sync)
