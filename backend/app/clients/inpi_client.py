"""Client HTTP asynchrone dédié aux dirigeants & structures RNE / INPI (via API officielle Recherche d'Entreprises)."""

import asyncio
from contextlib import asynccontextmanager
import time
from typing import Any, AsyncIterator

import httpx

from app.clients.inpi_parser import (  # noqa: F401
    build_company_links,
    build_parent_company_payload,
    build_person_links,
    clean_siren,
    parse_dirigeants,
)
from app.core.cache import DiskCache, TTLCache
from app.core.config import (
    CACHE_DIR,
    MAX_CONCURRENT_RNE_REQUESTS,
    MIN_RNE_REQUEST_INTERVAL_SECONDS,
    RNE_API_BASE,
    RNE_CACHE_TTL_SECONDS,
)


class _TransientRNEError(Exception):
    """Erreur réseau / HTTP transitoire à ne pas mettre en cache durablement."""


class INPICompanyClient:
    """Client asynchrone RNE / INPI (sans compte requis) avec cache TTL disque et résolution SCCV niveau 2."""

    SOURCE_LABEL = (
        "Registre National des Entreprises (INPI / RNE) via API Recherche d'Entreprises (data.gouv.fr)"
    )

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_RNE_REQUESTS)
        self._rate_lock = asyncio.Lock()
        self._last_request_ts: float = 0.0
        self._mem_cache = TTLCache(max_size=2048)
        self._disk_cache = DiskCache(CACHE_DIR)
        self._disk_lock = asyncio.Lock()
        self._defer_flush_depth = 0
        self._disk_dirty = False
        self._disk_map: dict[str, dict[str, Any]] = self._disk_cache.read_json("rne_companies")

    async def startup(self) -> None:
        """Initialise le pool HTTP persistant."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
                headers={"User-Agent": "Sitadel-Explorer-SDES/1.0 (exploration urbanisme)"},
            )

    async def shutdown(self) -> None:
        """Flush éventuel du cache disque puis fermeture propre du client HTTP."""
        await self._flush_disk_cache()
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _read_fresh_disk_entry(self, siren: str) -> dict[str, Any] | None:
        """Lit une entrée RNE disque (format TTL `{cached_at, data}` ou format historique brut)."""
        entry = self._disk_map.get(siren)
        if not isinstance(entry, dict):
            return None
        if "cached_at" in entry and "data" in entry:
            try:
                cached_at = float(entry["cached_at"])
            except (TypeError, ValueError):
                return None
            if (time.time() - cached_at) > RNE_CACHE_TTL_SECONDS:
                return None
            data = entry.get("data")
            return data if isinstance(data, dict) and data.get("siren") == siren else None
        # Compatibilité avec l'ancien format non enveloppé déjà présent dans backend/.cache
        if entry.get("siren") == siren:
            return entry
        return None

    async def _flush_disk_cache(self) -> None:
        async with self._disk_lock:
            if not self._disk_dirty:
                return
            snapshot = dict(self._disk_map)
            self._disk_dirty = False
        await self._disk_cache.write_json("rne_companies", snapshot)

    @asynccontextmanager
    async def _batched_disk_writes(self) -> AsyncIterator[None]:
        self._defer_flush_depth += 1
        try:
            yield
        finally:
            self._defer_flush_depth = max(0, self._defer_flush_depth - 1)
            if self._defer_flush_depth == 0:
                await self._flush_disk_cache()

    async def _fetch_raw_by_siren(self, siren: str) -> dict[str, Any] | None:
        """Interroge l'API RNE / Sirène pour un SIREN exact (dédupliqué + cache TTL mémoire/disque)."""
        clean = clean_siren(siren)
        if not clean:
            return None

        async def _load() -> dict[str, Any] | None:
            async with self._disk_lock:
                disk_hit = self._read_fresh_disk_entry(clean)
            if disk_hit is not None:
                return disk_hit

            if self._client is None:
                await self.startup()
            assert self._client is not None

            url = f"{RNE_API_BASE}/search"
            params = {"q": clean, "per_page": 1}

            for attempt in range(3):
                try:
                    async with self._semaphore:
                        async with self._rate_lock:
                            now = time.monotonic()
                            wait_for = MIN_RNE_REQUEST_INTERVAL_SECONDS - (
                                now - self._last_request_ts
                            )
                            if wait_for > 0:
                                await asyncio.sleep(wait_for)
                            self._last_request_ts = time.monotonic()
                        response = await self._client.get(url, params=params)
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    if attempt < 2:
                        await asyncio.sleep(0.35 * (attempt + 1))
                        continue
                    raise _TransientRNEError() from exc

                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise _TransientRNEError() from exc
                    results = payload.get("results") or []
                    match = next(
                        (r for r in results if isinstance(r, dict) and r.get("siren") == clean),
                        None,
                    )
                    if match is None:
                        return None
                    async with self._disk_lock:
                        self._disk_map[clean] = {"cached_at": time.time(), "data": match}
                        self._disk_dirty = True
                    if self._defer_flush_depth == 0:
                        await self._flush_disk_cache()
                    return match

                if response.status_code == 429 and attempt < 2:
                    retry_raw = response.headers.get("retry-after")
                    try:
                        wait_s = float(retry_raw) if retry_raw else 1.2 * (attempt + 1)
                    except ValueError:
                        wait_s = 1.2 * (attempt + 1)
                    await asyncio.sleep(min(wait_s, 4.0))
                    continue

                if response.status_code >= 500 and attempt < 2:
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue

                if response.status_code == 429 or response.status_code >= 500:
                    raise _TransientRNEError()
                return None

            raise _TransientRNEError()

        try:
            return await self._mem_cache.get_or_set(clean, RNE_CACHE_TTL_SECONDS, _load)
        except _TransientRNEError:
            return None

    async def fetch_company_governance(
        self,
        siren: str,
        *,
        resolve_parents: bool = True,
        max_parents: int = 5,
    ) -> dict[str, Any]:
        """Retourne l'état civil RNE/INPI d'une structure, tous ses dirigeants et les sociétés mères (niveau 2)."""
        clean = clean_siren(siren)
        if not clean:
            return {
                "found": False,
                "siren": siren,
                "source_label": self.SOURCE_LABEL,
                "dirigeants_physiques": [],
                "dirigeants_moraux": [],
                "total_dirigeants": 0,
                "resolved_parent_leaders_count": 0,
            }

        async with self._batched_disk_writes():
            raw = await self._fetch_raw_by_siren(clean)
            if not raw:
                return {
                    "found": False,
                    "siren": clean,
                    "links": build_company_links("", clean),
                    "source_label": self.SOURCE_LABEL,
                    "dirigeants_physiques": [],
                    "dirigeants_moraux": [],
                    "total_dirigeants": 0,
                    "resolved_parent_leaders_count": 0,
                }

            nom_complet = str(
                raw.get("nom_complet") or raw.get("nom_raison_sociale") or clean
            ).strip()
            nj = str(raw.get("nature_juridique") or "").strip() or None
            is_sccv = (nj == "6541") or ("SCCV" in nom_complet.upper())
            siege = raw.get("siege") or {}
            siege_commune = siege.get("libelle_commune")

            phys, moraux = parse_dirigeants(raw.get("dirigeants") or [], nom_complet)

            if resolve_parents and moraux:
                parent_targets: list[tuple[dict[str, Any], str]] = []
                seen_parents: set[str] = {clean}
                for m in moraux:
                    ps = m.get("siren")
                    if ps and ps not in seen_parents:
                        seen_parents.add(ps)
                        parent_targets.append((m, ps))
                    if len(parent_targets) >= max_parents:
                        break

                if parent_targets:
                    parent_raws = await asyncio.gather(
                        *(self._fetch_raw_by_siren(ps) for _m, ps in parent_targets),
                        return_exceptions=True,
                    )
                    for (m, ps), p_raw in zip(parent_targets, parent_raws):
                        if isinstance(p_raw, dict):
                            m["parent_company"] = build_parent_company_payload(
                                ps, p_raw, m["denomination"]
                            )

        resolved_parent_leaders_count = sum(
            len((m.get("parent_company") or {}).get("dirigeants_physiques") or [])
            for m in moraux
        )

        return {
            "found": True,
            "siren": clean,
            "nom_complet": nom_complet,
            "nature_juridique": nj,
            "is_sccv": is_sccv,
            "etat_administratif": raw.get("etat_administratif"),
            "date_creation": raw.get("date_creation"),
            "date_mise_a_jour_rne": raw.get("date_mise_a_jour_rne"),
            "siege_adresse": siege.get("adresse"),
            "siege_postal_code": siege.get("code_postal"),
            "siege_commune": siege_commune,
            "links": build_company_links(nom_complet, clean, siege_commune),
            "source_label": self.SOURCE_LABEL,
            "dirigeants_physiques": phys,
            "dirigeants_moraux": moraux,
            "total_dirigeants": len(phys) + len(moraux),
            "resolved_parent_leaders_count": resolved_parent_leaders_count,
        }

    async def fetch_batch_summary(self, sirens: list[str]) -> dict[str, dict[str, Any]]:
        """Enrichit jusqu'à 20 SIREN en parallèle (niveau 1 rapide pour vignettes & lignes)."""
        unique: list[str] = []
        seen: set[str] = set()
        for raw_s in sirens:
            cs = clean_siren(raw_s)
            if cs and cs not in seen:
                seen.add(cs)
                unique.append(cs)
            if len(unique) >= 20:
                break

        if not unique:
            return {}

        async with self._batched_disk_writes():
            results = await asyncio.gather(
                *(self.fetch_company_governance(s, resolve_parents=False) for s in unique),
                return_exceptions=True,
            )

        out: dict[str, dict[str, Any]] = {}
        for s, res in zip(unique, results):
            if isinstance(res, dict):
                out[s] = res
        return out
