"""Client HTTP asynchrone dédié à l'API officielle DiDo (SDES)."""

import asyncio
import csv
import io
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.cache import DiskCache, TTLCache
from app.core.config import (
    ACTIVE_MILLESIME,
    CACHE_DIR,
    COG_CACHE_TTL_SECONDS,
    COG_COMMUNE_MILLESIME,
    COUNT_CACHE_TTL_SECONDS,
    DATASETS,
    DIDO_API_BASE,
    MAX_CONCURRENT_SDES_REQUESTS,
    MAX_RETRIES,
    MIN_REQUEST_INTERVAL_SECONDS,
    PAGE_CACHE_TTL_SECONDS,
    PARENT_DATASET_ID,
    REQUEST_TIMEOUT_SECONDS,
    VALID_DIDO_PAGE_SIZES,
)
from app.core.exceptions import (
    SDESRateLimitError,
    SDESTimeoutError,
    SDESUpstreamError,
    SDESValidationError,
)
from app.core.utils import stable_query_key, strip_accents_lower


class SDESClient:
    """Client asynchrone résilient pour interroger l'API tabulaire DiDo du SDES."""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_SDES_REQUESTS)
        self._rate_lock = asyncio.Lock()
        self._last_request_ts: float = 0.0
        self._count_cache = TTLCache(max_size=4096)
        self._page_cache = TTLCache(max_size=512)
        self._cog_cache = TTLCache(max_size=2048)
        self._dataset_meta_cache = TTLCache(max_size=16)
        self._disk_cache = DiskCache(CACHE_DIR)
        self._commune_disk_lock = asyncio.Lock()
        self._commune_disk_map: dict[str, dict[str, Any]] = self._disk_cache.read_json(
            "cog_communes_resolved"
        )

    async def startup(self) -> None:
        """Initialise le pool de connexions HTTP persistant."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=8),
                headers={"User-Agent": "Sitadel-Explorer-SDES/1.0"},
            )

    async def shutdown(self) -> None:
        """Ferme proprement le client HTTP."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get_json(self, path: str, query_params: dict[str, Any]) -> dict[str, Any]:
        """Exécute un GET JSON vers DiDo avec contrôle de concurrence, retry et traduction d'erreurs."""
        if self._client is None:
            await self.startup()
        assert self._client is not None

        url = f"{DIDO_API_BASE}{path}"
        last_exc: Exception | None = None

        for attempt in range(MAX_RETRIES + 1):
            try:
                async with self._semaphore:
                    async with self._rate_lock:
                        now = time.monotonic()
                        wait_for = MIN_REQUEST_INTERVAL_SECONDS - (now - self._last_request_ts)
                        if wait_for > 0:
                            await asyncio.sleep(wait_for)
                        self._last_request_ts = time.monotonic()
                    response = await self._client.get(url, params=query_params)
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                raise SDESTimeoutError() from exc
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                raise SDESUpstreamError(f"Erreur réseau lors de l'appel SDES : {exc}") from exc

            if response.status_code == 200:
                try:
                    payload = response.json()
                except ValueError as exc:
                    last_exc = exc
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(0.4 * (attempt + 1))
                        continue
                    raise SDESUpstreamError(
                        "Réponse JSON invalide reçue de l'API SDES.",
                        detail=response.text[:400],
                    ) from exc
                if not isinstance(payload, dict):
                    raise SDESUpstreamError(
                        "Format JSON inattendu reçu de l'API SDES.",
                        detail=response.text[:400],
                    )
                return payload

            if response.status_code == 400:
                try:
                    err_body = response.json()
                    msg = (
                        "; ".join(err_body.get("errors") or [])
                        or err_body.get("message")
                        or "Paramètres invalides"
                    )
                except Exception:
                    err_body = response.text
                    msg = "Paramètres de requête refusés par l'API SDES"
                raise SDESValidationError(message=msg, detail=err_body)

            if response.status_code == 429:
                if attempt < MAX_RETRIES:
                    retry_after_raw = response.headers.get("retry-after")
                    try:
                        retry_wait = (
                            float(retry_after_raw) if retry_after_raw else 1.5 * (attempt + 1)
                        )
                    except ValueError:
                        retry_wait = 1.5 * (attempt + 1)
                    await asyncio.sleep(min(retry_wait, 8.0))
                    continue
                raise SDESRateLimitError()

            if response.status_code >= 500:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise SDESUpstreamError(
                    f"Erreur serveur SDES (HTTP {response.status_code}).",
                    detail=response.text[:400],
                )

            raise SDESUpstreamError(
                f"Réponse inattendue SDES (HTTP {response.status_code}).",
                detail=response.text[:400],
            )

        raise SDESUpstreamError(f"Échec après retries SDES : {last_exc}")

    async def fetch_count(
        self,
        dataset: str,
        filters: dict[str, str],
        millesime: str = ACTIVE_MILLESIME,
    ) -> int:
        """Retourne le nombre exact de lignes correspondant aux filtres (avec cache TTL)."""
        cfg = DATASETS[dataset]
        params: dict[str, Any] = {"millesime": millesime, **filters}
        cache_key = stable_query_key(f"count:{dataset}", params)

        async def _load() -> int:
            payload = await self._get_json(f"/datafiles/{cfg.rid}/count", params)
            return int(payload.get("total", 0))

        return await self._count_cache.get_or_set(cache_key, COUNT_CACHE_TTL_SECONDS, _load)

    async def fetch_page(
        self,
        dataset: str,
        filters: dict[str, str],
        page: int = 1,
        page_size: int = 20,
        order_by: str | None = None,
        columns: list[str] | None = None,
        millesime: str = ACTIVE_MILLESIME,
    ) -> list[dict[str, Any]]:
        """Récupère une page de lignes depuis /page (pageSize strictement validé dans {10,20,50,100})."""
        if page_size not in VALID_DIDO_PAGE_SIZES:
            raise SDESValidationError(
                f"pageSize={page_size} non supporté par DiDo ; valeurs autorisées : {VALID_DIDO_PAGE_SIZES}"
            )

        cfg = DATASETS[dataset]
        params: dict[str, Any] = {
            "millesime": millesime,
            "page": page,
            "pageSize": page_size,
            **filters,
        }
        if order_by:
            params["orderBy"] = order_by
        if columns:
            params["columns"] = ",".join(columns)

        cache_key = stable_query_key(f"page:{dataset}", params)

        async def _load() -> list[dict[str, Any]]:
            payload = await self._get_json(f"/datafiles/{cfg.rid}/page", params)
            rows = payload.get("page", [])
            return rows if isinstance(rows, list) else []

        return await self._page_cache.get_or_set(cache_key, PAGE_CACHE_TTL_SECONDS, _load)

    def build_public_api_url(
        self,
        dataset: str,
        filters: dict[str, str],
        page: int = 1,
        page_size: int = 10,
        millesime: str = ACTIVE_MILLESIME,
    ) -> str:
        """Construit l'URL officielle DiDo traçable pour audit / transparence."""
        cfg = DATASETS[dataset]
        params = {"millesime": millesime, "page": page, "pageSize": page_size, **filters}
        return f"{DIDO_API_BASE}/datafiles/{cfg.rid}/page?{urlencode(params)}"

    async def search_cog_communes(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Recherche rapide de communes dans le référentiel COG officiel (millésime 2024)."""
        clean = query.strip()
        if len(clean) < 2:
            return []

        norm = strip_accents_lower(clean)
        cache_key = f"cog_search:{norm}:{limit}"

        async def _load() -> list[dict[str, Any]]:
            params: dict[str, Any] = {
                "LEVEL": "eq:commune",
                "MILLESIME": f"eq:{COG_COMMUNE_MILLESIME}",
                "page": 1,
                "pageSize": 20 if limit <= 20 else 50,
            }
            if clean.isdigit():
                params["CODE_CURRENT"] = f"startsWith:{clean}"
            else:
                params["LOWER_NAME"] = f"contains:{norm}"

            payload = await self._get_json("/referentiels/cog", params)
            rows = payload.get("data", [])
            # Trie d'abord les correspondances qui commencent par la saisie
            rows_sorted = sorted(
                rows,
                key=lambda r: (
                    0
                    if (
                        str(r.get("LOWER_NAME", "")).startswith(norm)
                        or str(r.get("CODE_CURRENT", "")).startswith(clean)
                    )
                    else 1,
                    str(r.get("OFFICIAL_NAME", "")),
                ),
            )
            return [
                {
                    "code": r.get("CODE_CURRENT") or r.get("CODE_MILLESIME"),
                    "name": r.get("OFFICIAL_NAME"),
                    "dep_code": str(r.get("CODE_CURRENT", ""))[:3]
                    if str(r.get("CODE_CURRENT", "")).startswith(("97", "98"))
                    else str(r.get("CODE_CURRENT", ""))[:2],
                    "longitude": r.get("LONGITUDE"),
                    "latitude": r.get("LATITUDE"),
                }
                for r in rows_sorted[:limit]
            ]

        return await self._cog_cache.get_or_set(cache_key, COG_CACHE_TTL_SECONDS, _load)

    async def resolve_commune(self, comm_code: str) -> dict[str, Any] | None:
        """Résout un code commune INSEE (actuel ou historique au dépôt) via le référentiel COG."""
        code = comm_code.strip()
        if not code:
            return None
        if code in self._commune_disk_map:
            return self._commune_disk_map[code]

        cache_key = f"cog_resolve:{code}"

        async def _load() -> dict[str, Any] | None:
            payload = await self._get_json(
                "/referentiels/cog",
                {
                    "LEVEL": "eq:commune",
                    "MILLESIME": f"eq:{COG_COMMUNE_MILLESIME}",
                    "CODE_CURRENT": f"eq:{code}",
                    "page": 1,
                    "pageSize": 10,
                },
            )
            rows = payload.get("data", [])
            if not rows:
                payload = await self._get_json(
                    "/referentiels/cog",
                    {
                        "LEVEL": "eq:commune",
                        "CODE_MILLESIME": f"eq:{code}",
                        "orderBy": "-MILLESIME",
                        "page": 1,
                        "pageSize": 10,
                    },
                )
                rows = payload.get("data", [])
            if not rows:
                return None
            r = rows[0]
            info = {
                "code": code,
                "code_current": r.get("CODE_CURRENT"),
                "name": r.get("OFFICIAL_NAME"),
                "millesime": r.get("MILLESIME"),
                "longitude": r.get("LONGITUDE"),
                "latitude": r.get("LATITUDE"),
            }
            async with self._commune_disk_lock:
                self._commune_disk_map[code] = info
                snapshot = dict(self._commune_disk_map)
            await self._disk_cache.write_json("cog_communes_resolved", snapshot)
            return info

        return await self._cog_cache.get_or_set(cache_key, COG_CACHE_TTL_SECONDS, _load)

    @staticmethod
    def _parse_csv_text(text: str) -> list[dict[str, str]]:
        cleaned = text.lstrip("\ufeff")
        if not cleaned.strip():
            return []
        return list(csv.DictReader(io.StringIO(cleaned), delimiter=";"))

    async def fetch_dataset_millesimes(self, force_refresh: bool = False) -> dict[str, Any]:
        """Découvre les millésimes disponibles sur DiDo pour les 4 fichiers Sitadel."""

        async def _load() -> dict[str, Any]:
            ds = await self._get_json(f"/datasets/{PARENT_DATASET_ID}", {})
            rid_to_key = {cfg.rid: key for key, cfg in DATASETS.items()}
            by_dataset: dict[str, list[dict[str, Any]]] = {k: [] for k in DATASETS}
            common_sets: list[set[str]] = []

            for df in ds.get("datafiles") or []:
                ds_key = rid_to_key.get(str(df.get("rid") or ""))
                if not ds_key:
                    continue
                entries = [
                    {
                        "millesime": str(m.get("millesime") or ""),
                        "rows": m.get("rows"),
                        "date_diffusion": m.get("date_diffusion"),
                    }
                    for m in (df.get("millesimes") or [])
                    if m.get("millesime")
                ]
                entries.sort(key=lambda item: item["millesime"], reverse=True)
                by_dataset[ds_key] = entries
                common_sets.append({item["millesime"] for item in entries})

            if len(common_sets) == len(DATASETS):
                shared = sorted(set.intersection(*common_sets), reverse=True)
            else:
                shared = []

            return {
                "dataset_id": PARENT_DATASET_ID,
                "dataset_last_modified": ds.get("last_modified"),
                "next_update": ds.get("frequency_date"),
                "millesimes": shared,
                "by_dataset": by_dataset,
            }

        if force_refresh:
            res = await _load()
            self._dataset_meta_cache.set("dataset_millesimes", res, 900)
            return res
        return await self._dataset_meta_cache.get_or_set("dataset_millesimes", 900, _load)

    async def fetch_csv_rows(
        self,
        dataset: str,
        filters: dict[str, str],
        millesime: str = ACTIVE_MILLESIME,
        columns: list[str] | None = None,
    ) -> list[dict[str, str]]:
        """Télécharge et parse une extraction CSV filtrée depuis `/datafiles/{rid}/csv`."""
        if self._client is None:
            await self.startup()
        assert self._client is not None

        cfg = DATASETS[dataset]
        params: dict[str, Any] = {
            "millesime": millesime,
            "withColumnName": "true",
            "withColumnDescription": "false",
            "withColumnUnit": "false",
            **filters,
        }
        if columns:
            params["columns"] = ",".join(columns)

        url = f"{DIDO_API_BASE}/datafiles/{cfg.rid}/csv"
        last_exc: Exception | None = None

        for attempt in range(MAX_RETRIES + 1):
            try:
                async with self._semaphore:
                    async with self._rate_lock:
                        now = time.monotonic()
                        wait_for = MIN_REQUEST_INTERVAL_SECONDS - (now - self._last_request_ts)
                        if wait_for > 0:
                            await asyncio.sleep(wait_for)
                        self._last_request_ts = time.monotonic()
                    response = await self._client.get(url, params=params, timeout=90.0)
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise SDESTimeoutError() from exc
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise SDESUpstreamError(f"Erreur réseau lors de l'export CSV SDES : {exc}") from exc

            if response.status_code == 200:
                return await asyncio.to_thread(self._parse_csv_text, response.text)

            if response.status_code == 400:
                try:
                    err_body = response.json()
                    msg = (
                        "; ".join(err_body.get("errors") or [])
                        or err_body.get("message")
                        or "Paramètres CSV invalides"
                    )
                except Exception:
                    err_body = response.text[:400]
                    msg = "Paramètres CSV refusés par l'API SDES"
                raise SDESValidationError(message=msg, detail=err_body)

            if response.status_code == 429:
                if attempt < MAX_RETRIES:
                    retry_after_raw = response.headers.get("retry-after")
                    try:
                        retry_wait = (
                            float(retry_after_raw) if retry_after_raw else 1.5 * (attempt + 1)
                        )
                    except ValueError:
                        retry_wait = 1.5 * (attempt + 1)
                    await asyncio.sleep(min(retry_wait, 8.0))
                    continue
                raise SDESRateLimitError()

            if response.status_code >= 500 and attempt < MAX_RETRIES:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue

            raise SDESUpstreamError(
                f"Erreur export CSV SDES (HTTP {response.status_code}).",
                detail=response.text[:400],
            )

        raise SDESUpstreamError(f"Échec export CSV après retries : {last_exc}")
