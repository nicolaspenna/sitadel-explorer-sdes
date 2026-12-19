"""Client HTTP asynchrone pour les services géographiques publics (geo.api.gouv.fr, Géoplateforme IGN, Cadastre Etalab)."""

import asyncio
import csv
import gzip
import io
import json
import logging
import math
from pathlib import Path
import time
from typing import Any

import httpx

from app.core.cache import DiskCache
from app.core.config import (
    CACHE_DIR,
    ETALAB_CADASTRE_BASE,
    GEO_API_GOUV_BASE,
    GEOPF_GEOCODE_BASE,
)
from app.core.utils import to_float

logger = logging.getLogger(__name__)

_COMMUNES_CACHE_NAMESPACE = "geo_communes_centroids"
_PLM_ARRONDISSEMENTS_CACHE_NAMESPACE = "geo_plm_arrondissements"
_COMMUNES_CACHE_TTL_SECONDS = 30 * 86400
_PLM_CITY_CODES = frozenset({"75056", "69123", "13055"})


def _ring_centroid(ring: Any) -> tuple[float, float, float] | None:
    """Calcule `(cx, cy, abs_area)` d'un anneau GeoJSON par formule de lacet (repli moyenne des sommets)."""
    if not isinstance(ring, list) or not ring:
        return None

    pts: list[tuple[float, float]] = []
    for raw_pt in ring:
        if not isinstance(raw_pt, (list, tuple)) or len(raw_pt) < 2:
            continue
        try:
            x = float(raw_pt[0])
            y = float(raw_pt[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            pts.append((x, y))

    if not pts:
        return None
    if len(pts) <= 2:
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        return (mx, my, 0.0)

    x0, y0 = pts[0]
    twice_area = 0.0
    sum_cx = 0.0
    sum_cy = 0.0
    n = len(pts)
    for i in range(n):
        xi, yi = pts[i][0] - x0, pts[i][1] - y0
        xj, yj = pts[(i + 1) % n][0] - x0, pts[(i + 1) % n][1] - y0
        cross = xi * yj - xj * yi
        twice_area += cross
        sum_cx += (xi + xj) * cross
        sum_cy += (yi + yj) * cross

    if abs(twice_area) > 1e-15:
        cx = x0 + sum_cx / (3.0 * twice_area)
        cy = y0 + sum_cy / (3.0 * twice_area)
        return (cx, cy, abs(twice_area) * 0.5)

    unique_pts = pts[:-1] if len(pts) > 1 and pts[0] == pts[-1] else pts
    mx = sum(p[0] for p in unique_pts) / len(unique_pts)
    my = sum(p[1] for p in unique_pts) / len(unique_pts)
    return (mx, my, 0.0)


def _geometry_centroid(geom: Any) -> tuple[float, float] | None:
    """Calcule le centroïde exact `(lon, lat)` d'une géométrie Polygon ou MultiPolygon."""
    if not isinstance(geom, dict):
        return None
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "Polygon":
        if not isinstance(coords, list) or not coords:
            return None
        res = _ring_centroid(coords[0])
        return (res[0], res[1]) if res is not None else None

    if gtype == "MultiPolygon":
        if not isinstance(coords, list) or not coords:
            return None
        parts: list[tuple[float, float, float]] = []
        for poly in coords:
            if not isinstance(poly, list) or not poly:
                continue
            res = _ring_centroid(poly[0])
            if res is not None:
                parts.append(res)
        if not parts:
            return None
        total_area = sum(p[2] for p in parts)
        if total_area > 1e-15:
            cx = sum(p[0] * p[2] for p in parts) / total_area
            cy = sum(p[1] * p[2] for p in parts) / total_area
            return (cx, cy)
        cx = sum(p[0] for p in parts) / len(parts)
        cy = sum(p[1] for p in parts) / len(parts)
        return (cx, cy)

    return None


def _parse_commune_centroids(raw_bytes: bytes) -> dict[str, dict[str, Any]]:
    """Parse la réponse JSON de geo.api.gouv.fr/communes en index par code INSEE."""
    payload = json.loads(raw_bytes)
    if not isinstance(payload, list):
        return {}

    result: dict[str, dict[str, Any]] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().upper()
        centre = item.get("centre")
        coords = centre.get("coordinates") if isinstance(centre, dict) else None
        if not code or not isinstance(coords, (list, tuple)) or len(coords) < 2:
            continue
        lon = to_float(coords[0])
        lat = to_float(coords[1])
        if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        result[code] = {
            "lon": lon,
            "lat": lat,
            "nom": str(item.get("nom") or "").strip(),
            "dep": str(item.get("codeDepartement") or "").strip(),
            "reg": str(item.get("codeRegion") or "").strip(),
        }
    return result


def _parse_cadastre_geojson(raw_bytes: bytes, comm_code: str) -> list[dict[str, Any]]:
    """Décompresse un GeoJSON Etalab `parcelles.json.gz` et calcule le centroïde de chaque parcelle."""
    data_bytes = raw_bytes
    if data_bytes[:2] == b"\x1f\x8b":
        data_bytes = gzip.decompress(data_bytes)
    payload = json.loads(data_bytes)
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        return []

    parcels: list[dict[str, Any]] = []
    for feat in features:
        if not isinstance(feat, dict):
            continue
        centroid = _geometry_centroid(feat.get("geometry"))
        if centroid is None:
            continue
        lon, lat = centroid
        props = feat.get("properties") or {}
        parcel_comm = str(props.get("commune") or comm_code).strip().upper()
        id14 = str(props.get("id") or "").strip().upper()

        if len(id14) == 14:
            sec2 = id14[8:10]
            num4 = id14[10:14]
        else:
            sec_raw = str(props.get("section") or "").strip().upper()
            if not sec_raw or len(parcel_comm) != 5:
                continue
            sec2 = sec_raw.zfill(2)[-2:]
            prefix = str(props.get("prefixe") or "000").strip().zfill(3)[:3]
            num_digits = "".join(ch for ch in str(props.get("numero") or "") if ch.isdigit())
            if not num_digits:
                continue
            num4 = num_digits.zfill(4)[-4:]
            id14 = f"{parcel_comm}{prefix}{sec2}{num4}"

        sec_norm = sec2.lstrip("0") or "0"
        if num4 == "0000":
            continue

        parcels.append(
            {
                "parcel_id": id14,
                "comm_code": parcel_comm,
                "sec_norm": sec_norm,
                "num_norm": num4,
                "lon": lon,
                "lat": lat,
            }
        )
    return parcels


def _build_ban_csv_bytes(chunk: list[dict[str, str]]) -> bytes:
    """Sérialise un lot d'adresses au format CSV attendu par Géoplateforme `/search/csv`."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter=",", lineterminator="\n")
    writer.writerow(["id", "addr", "citycode", "postcode"])
    for item in chunk:
        writer.writerow(
            [
                item["key"],
                item["addr"],
                item["citycode"],
                item["postcode"],
            ]
        )
    return buf.getvalue().encode("utf-8")


def _parse_ban_csv_bytes(raw_bytes: bytes) -> dict[str, dict[str, Any]]:
    """Parse le CSV enrichi renvoyé par Géoplateforme `/search/csv`."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    if not text.strip():
        return {}

    first_line = text.splitlines()[0]
    delimiter = ";" if ("," not in first_line and ";" in first_line) else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)

    results: dict[str, dict[str, Any]] = {}
    for row in reader:
        key = (row.get("id") or "").strip()
        if not key:
            continue
        status = (row.get("result_status") or "").strip().lower()
        if status in ("not-found", "error"):
            continue
        lon = to_float(row.get("longitude"))
        lat = to_float(row.get("latitude"))
        if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        score = to_float(row.get("result_score"))
        results[key] = {
            "lon": lon,
            "lat": lat,
            "score": score if score is not None else 0.0,
            "result_type": (row.get("result_type") or "").strip(),
            "label": (row.get("result_label") or "").strip(),
        }
    return results


class GeoClient:
    """Client HTTP asynchrone résilient pour geo.api.gouv.fr, Géoplateforme BAN/PCI et Cadastre Etalab."""

    def __init__(self, cache_dir: Path = CACHE_DIR) -> None:
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(4)
        self._batch_semaphore = asyncio.Semaphore(2)
        self._disk_cache = DiskCache(cache_dir)
        self._communes_lock = asyncio.Lock()
        self._commune_centroids: dict[str, dict[str, Any]] | None = None
        self._commune_centroids_ts: float = 0.0
        self._plm_lock = asyncio.Lock()
        self._plm_centroids: dict[str, dict[str, Any]] | None = None
        self._plm_centroids_ts: float = 0.0

    async def startup(self) -> None:
        """Initialise le client HTTP persistant."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=25.0,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
                headers={"User-Agent": "Sitadel-Explorer-SDES/1.0 (geomatique)"},
            )

    async def shutdown(self) -> None:
        """Ferme proprement le client HTTP."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            await self.startup()
        assert self._client is not None
        return self._client

    async def _request_with_retries(
        self,
        method: str,
        url: str,
        *,
        semaphore: asyncio.Semaphore,
        max_retries: int = 3,
        allow_404: bool = False,
        **kwargs: Any,
    ) -> httpx.Response | None:
        """Exécute une requête HTTP avec contrôle de concurrence et retries sur 429/5xx/réseau."""
        client = await self._ensure_client()
        for attempt in range(max_retries + 1):
            try:
                async with semaphore:
                    response = await client.request(method, url, **kwargs)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                if attempt < max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                logger.warning("Échec requête géo %s %s : %s", method, url, exc)
                return None

            if allow_404 and response.status_code == 404:
                return None

            if response.status_code == 429 or response.status_code >= 500:
                if attempt < max_retries:
                    retry_after = response.headers.get("Retry-After")
                    delay = 0.6 * (2**attempt)
                    if retry_after and retry_after.isdigit():
                        delay = max(delay, min(float(retry_after), 10.0))
                    await asyncio.sleep(delay)
                    continue
                logger.warning(
                    "Réponse HTTP %s persistante sur %s %s",
                    response.status_code,
                    method,
                    url,
                )
                return None

            if response.status_code >= 400:
                logger.warning(
                    "Erreur HTTP %s sur %s %s",
                    response.status_code,
                    method,
                    url,
                )
                return None

            return response
        return None

    async def fetch_commune_centroids(
        self, force_refresh: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Charge les centroïdes de toutes les communes françaises (cache disque 30 jours)."""
        now = time.time()
        if (
            not force_refresh
            and self._commune_centroids is not None
            and (now - self._commune_centroids_ts) <= _COMMUNES_CACHE_TTL_SECONDS
        ):
            return self._commune_centroids

        async with self._communes_lock:
            now = time.time()
            if (
                not force_refresh
                and self._commune_centroids is not None
                and (now - self._commune_centroids_ts) <= _COMMUNES_CACHE_TTL_SECONDS
            ):
                return self._commune_centroids

            if not force_refresh:
                disk_payload = await asyncio.to_thread(
                    self._disk_cache.read_json, _COMMUNES_CACHE_NAMESPACE
                )
                cached_at = to_float(disk_payload.get("cached_at")) if isinstance(disk_payload, dict) else None
                communes = disk_payload.get("communes") if isinstance(disk_payload, dict) else None
                if (
                    cached_at is not None
                    and (now - cached_at) <= _COMMUNES_CACHE_TTL_SECONDS
                    and isinstance(communes, dict)
                    and communes
                ):
                    self._commune_centroids = communes
                    self._commune_centroids_ts = cached_at
                    return communes

            url = f"{GEO_API_GOUV_BASE}/communes?fields=code,nom,centre,codeDepartement,codeRegion"
            response = await self._request_with_retries(
                "GET", url, semaphore=self._semaphore
            )
            if response is None:
                return self._commune_centroids or {}

            try:
                centroids = await asyncio.to_thread(_parse_commune_centroids, response.content)
            except Exception as exc:
                logger.warning("Échec parsing centroïdes communes : %s", exc)
                return self._commune_centroids or {}

            if centroids:
                self._commune_centroids = centroids
                self._commune_centroids_ts = time.time()
                await self._disk_cache.write_json(
                    _COMMUNES_CACHE_NAMESPACE,
                    {"cached_at": self._commune_centroids_ts, "communes": centroids},
                )
            return centroids

    async def fetch_plm_arrondissement_centroids(
        self, force_refresh: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Charge les centroïdes des 45 arrondissements municipaux PLM (Paris, Lyon, Marseille)."""
        now = time.time()
        if (
            not force_refresh
            and self._plm_centroids is not None
            and (now - self._plm_centroids_ts) <= _COMMUNES_CACHE_TTL_SECONDS
        ):
            return self._plm_centroids

        async with self._plm_lock:
            now = time.time()
            if (
                not force_refresh
                and self._plm_centroids is not None
                and (now - self._plm_centroids_ts) <= _COMMUNES_CACHE_TTL_SECONDS
            ):
                return self._plm_centroids

            if not force_refresh:
                disk_payload = await asyncio.to_thread(
                    self._disk_cache.read_json, _PLM_ARRONDISSEMENTS_CACHE_NAMESPACE
                )
                cached_at = (
                    to_float(disk_payload.get("cached_at"))
                    if isinstance(disk_payload, dict)
                    else None
                )
                arrs = (
                    disk_payload.get("communes")
                    if isinstance(disk_payload, dict)
                    else None
                )
                if (
                    cached_at is not None
                    and (now - cached_at) <= _COMMUNES_CACHE_TTL_SECONDS
                    and isinstance(arrs, dict)
                    and arrs
                ):
                    self._plm_centroids = arrs
                    self._plm_centroids_ts = cached_at
                    return arrs

            url = (
                f"{GEO_API_GOUV_BASE}/communes"
                "?type=arrondissement-municipal&fields=code,nom,centre,codeDepartement,codeRegion"
            )
            response = await self._request_with_retries(
                "GET", url, semaphore=self._semaphore
            )
            if response is None:
                return self._plm_centroids or {}

            try:
                centroids = await asyncio.to_thread(
                    _parse_commune_centroids, response.content
                )
            except Exception as exc:
                logger.warning("Échec parsing centroïdes arrondissements PLM : %s", exc)
                return self._plm_centroids or {}

            if centroids:
                self._plm_centroids = centroids
                self._plm_centroids_ts = time.time()
                await self._disk_cache.write_json(
                    _PLM_ARRONDISSEMENTS_CACHE_NAMESPACE,
                    {"cached_at": self._plm_centroids_ts, "communes": centroids},
                )
            return centroids

    async def resolve_communes_in_bbox(
        self,
        bbox: tuple[float, float, float, float],
        *,
        pad_ratio: float = 0.12,
        min_pad_deg: float = 0.012,
        max_pad_deg: float = 0.045,
    ) -> list[dict[str, Any]]:
        """Résout les communes et arrondissements PLM dont le centroïde tombe dans la bbox (avec marge)."""
        min_lon, min_lat, max_lon, max_lat = bbox
        span_lon = max(0.0, max_lon - min_lon)
        span_lat = max(0.0, max_lat - min_lat)
        pad_lon = min(max_pad_deg, max(min_pad_deg, span_lon * pad_ratio))
        pad_lat = min(max_pad_deg, max(min_pad_deg, span_lat * pad_ratio))

        lo_lon = min_lon - pad_lon
        hi_lon = max_lon + pad_lon
        lo_lat = min_lat - pad_lat
        hi_lat = max_lat + pad_lat
        center_lon = (min_lon + max_lon) * 0.5
        center_lat = (min_lat + max_lat) * 0.5
        cos_lat = math.cos(math.radians(center_lat)) or 1.0

        communes, plm = await asyncio.gather(
            self.fetch_commune_centroids(),
            self.fetch_plm_arrondissement_centroids(),
        )

        # Sitadel indexe Paris/Lyon/Marseille par arrondissement (751xx / 6938x / 132xx).
        has_plm = bool(plm)
        combined: list[tuple[str, dict[str, Any]]] = []
        for code, meta in communes.items():
            if has_plm and code in _PLM_CITY_CODES:
                continue
            combined.append((code, meta))
        if has_plm:
            for code, meta in plm.items():
                combined.append((code, meta))

        hits: list[tuple[float, dict[str, Any]]] = []
        for code, meta in combined:
            lon = to_float(meta.get("lon"))
            lat = to_float(meta.get("lat"))
            if lon is None or lat is None:
                continue
            if lo_lon <= lon <= hi_lon and lo_lat <= lat <= hi_lat:
                dx = (lon - center_lon) * cos_lat
                dy = lat - center_lat
                dist_sq = dx * dx + dy * dy
                hits.append(
                    (
                        dist_sq,
                        {
                            "code": code,
                            "nom": str(meta.get("nom") or code),
                            "dep": str(meta.get("dep") or (code[:3] if code.startswith(("97", "98")) else code[:2])),
                            "reg": str(meta.get("reg") or ""),
                            "lon": lon,
                            "lat": lat,
                        },
                    )
                )

        hits.sort(key=lambda item: (item[0], item[1]["code"]))
        return [item[1] for item in hits]

    async def batch_geocode_addresses(
        self,
        items: list[dict[str, str]],
        chunk_size: int = 2000,
    ) -> dict[str, dict[str, Any]]:
        """Géocode des adresses par lots via POST `{GEOPF_GEOCODE_BASE}/search/csv`."""
        cleaned_items: list[dict[str, str]] = []
        for item in items:
            key = str(item.get("key") or "").strip()
            addr = " ".join(str(item.get("addr") or "").split())
            if not key or not addr:
                continue
            cleaned_items.append(
                {
                    "key": key,
                    "addr": addr,
                    "citycode": " ".join(str(item.get("citycode") or "").split()),
                    "postcode": " ".join(str(item.get("postcode") or "").split()),
                }
            )

        if not cleaned_items:
            return {}

        step = max(1, int(chunk_size))
        chunks = [cleaned_items[i : i + step] for i in range(0, len(cleaned_items), step)]
        url = f"{GEOPF_GEOCODE_BASE}/search/csv"

        async def _send_chunk(chunk: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
            csv_bytes = await asyncio.to_thread(_build_ban_csv_bytes, chunk)
            response = await self._request_with_retries(
                "POST",
                url,
                semaphore=self._batch_semaphore,
                data={
                    "columns": "addr",
                    "citycode": "citycode",
                    "postcode": "postcode",
                },
                files={"data": ("addresses.csv", csv_bytes, "text/csv; charset=utf-8")},
            )
            if response is None:
                return {}
            try:
                return await asyncio.to_thread(_parse_ban_csv_bytes, response.content)
            except Exception as exc:
                logger.warning("Échec parsing CSV géocodage BAN : %s", exc)
                return {}

        chunk_results = await asyncio.gather(*(_send_chunk(c) for c in chunks))
        merged: dict[str, dict[str, Any]] = {}
        for part in chunk_results:
            merged.update(part)
        return merged

    async def fetch_commune_cadastre_parcels(
        self, comm_code: str
    ) -> list[dict[str, Any]]:
        """Télécharge les parcelles Etalab d'une commune et calcule leurs centroïdes géométriques."""
        comm = str(comm_code or "").strip().upper()
        if len(comm) != 5 or not comm.isalnum():
            return []

        dep = comm[:3] if comm.startswith(("97", "98")) else comm[:2]
        url = f"{ETALAB_CADASTRE_BASE}/{dep}/{comm}/cadastre-{comm}-parcelles.json.gz"
        response = await self._request_with_retries(
            "GET",
            url,
            semaphore=self._semaphore,
            allow_404=True,
        )
        if response is None:
            return []

        try:
            return await asyncio.to_thread(_parse_cadastre_geojson, response.content, comm)
        except Exception as exc:
            logger.warning("Échec parsing cadastre Etalab pour %s : %s", comm, exc)
            return []

    async def lookup_parcel_geopf(self, parcel_id: str) -> dict[str, Any] | None:
        """Recherche ponctuelle d'une parcelle cadastrale via Géoplateforme (`index=parcel`)."""
        pid = str(parcel_id or "").strip().upper()
        if not pid:
            return None

        url = f"{GEOPF_GEOCODE_BASE}/search"
        response = await self._request_with_retries(
            "GET",
            url,
            semaphore=self._semaphore,
            params={"q": pid, "index": "parcel", "limit": 1},
        )
        if response is None:
            return None

        try:
            payload = await asyncio.to_thread(json.loads, response.content)
        except Exception as exc:
            logger.warning("Échec parsing lookup parcelle %s : %s", pid, exc)
            return None

        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list) or not features:
            return None

        feat = features[0]
        if not isinstance(feat, dict):
            return None
        coords = (feat.get("geometry") or {}).get("coordinates")
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            return None
        lon = to_float(coords[0])
        lat = to_float(coords[1])
        if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
            return None

        props = feat.get("properties") or {}
        resolved_id = str(props.get("id") or pid).strip()
        label = str(props.get("label") or "").strip()
        if not label:
            parts = [
                str(props.get("city") or "").strip(),
                str(props.get("section") or "").strip(),
                str(props.get("number") or "").strip(),
            ]
            label = " ".join(p for p in parts if p) or resolved_id

        return {
            "lon": lon,
            "lat": lat,
            "parcel_id": resolved_id,
            "label": label,
        }

    async def search_address_ban(
        self, query: str, limit: int = 8
    ) -> list[dict[str, Any]]:
        """Recherche textuelle d'adresses via Géoplateforme BAN."""
        q = str(query or "").strip()
        if not q:
            return []

        url = f"{GEOPF_GEOCODE_BASE}/search"
        response = await self._request_with_retries(
            "GET",
            url,
            semaphore=self._semaphore,
            params={"q": q, "limit": max(1, int(limit))},
        )
        if response is None:
            return []

        try:
            payload = await asyncio.to_thread(json.loads, response.content)
        except Exception as exc:
            logger.warning("Échec parsing recherche BAN '%s' : %s", q, exc)
            return []

        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            return []

        results: list[dict[str, Any]] = []
        for feat in features:
            if not isinstance(feat, dict):
                continue
            coords = (feat.get("geometry") or {}).get("coordinates")
            if not isinstance(coords, (list, tuple)) or len(coords) < 2:
                continue
            lon = to_float(coords[0])
            lat = to_float(coords[1])
            if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
                continue
            props = feat.get("properties") or {}
            results.append(
                {
                    "lon": lon,
                    "lat": lat,
                    "label": str(props.get("label") or "").strip(),
                    "score": to_float(props.get("score")) or 0.0,
                    "type": str(props.get("type") or "").strip(),
                    "postcode": str(props.get("postcode") or "").strip(),
                    "citycode": str(props.get("citycode") or "").strip(),
                    "city": str(props.get("city") or "").strip(),
                    "context": str(props.get("context") or "").strip(),
                }
            )
        return results
