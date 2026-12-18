"""Tests unitaires hors-ligne du cache TTL/disque et de la résilience des clients SDES & INPI."""

import asyncio
import json
from pathlib import Path
import time
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

from app.clients.inpi_client import INPICompanyClient
from app.clients.sdes_client import SDESClient
from app.core.cache import DiskCache, TTLCache
from app.core.config import RNE_CACHE_TTL_SECONDS
from app.core.exceptions import SDESUpstreamError
from app.main import app


async def test_ttl_cache_caches_none_values():
    cache = TTLCache(max_size=16)
    calls = 0

    async def _load_none() -> None:
        nonlocal calls
        calls += 1
        return None

    first = await cache.get_or_set("missing_key", 60, _load_none)
    second = await cache.get_or_set("missing_key", 60, _load_none)
    assert first is None
    assert second is None
    assert calls == 1


async def test_ttl_cache_owner_cancellation_unblocks_waiters_and_cleans_inflight():
    cache = TTLCache(max_size=16)
    started = asyncio.Event()
    gate = asyncio.Event()

    async def _slow_loader() -> str:
        started.set()
        await gate.wait()
        return "ok"

    owner = asyncio.create_task(cache.get_or_set("k_cancel", 60, _slow_loader))
    await started.wait()
    waiter = asyncio.create_task(cache.get_or_set("k_cancel", 60, _slow_loader))
    await asyncio.sleep(0.01)

    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(waiter, timeout=1.0)

    assert "k_cancel" not in cache._inflight

    # Un appel ultérieur doit pouvoir recalculer normalement sans blocage
    gate.set()
    recovered = await cache.get_or_set("k_cancel", 60, _slow_loader)
    assert recovered == "ok"


async def test_ttl_cache_cancelling_one_waiter_does_not_affect_sibling_waiter():
    cache = TTLCache(max_size=16)
    started = asyncio.Event()
    gate = asyncio.Event()

    async def _slow_loader() -> str:
        started.set()
        await gate.wait()
        return "shared_result"

    owner = asyncio.create_task(cache.get_or_set("k_shield", 60, _slow_loader))
    await started.wait()
    waiter1 = asyncio.create_task(cache.get_or_set("k_shield", 60, _slow_loader))
    waiter2 = asyncio.create_task(cache.get_or_set("k_shield", 60, _slow_loader))
    await asyncio.sleep(0.01)

    waiter1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter1

    gate.set()
    res_owner, res_waiter2 = await asyncio.gather(owner, waiter2)
    assert res_owner == "shared_result"
    assert res_waiter2 == "shared_result"


async def test_disk_cache_concurrent_writes_and_os_error_resilience(tmp_path: Path, monkeypatch):
    dc = DiskCache(tmp_path)
    await asyncio.gather(
        *(dc.write_json("concurrent", {"step": i, "items": list(range(20))}) for i in range(10))
    )
    loaded = dc.read_json("concurrent")
    assert loaded.get("items") == list(range(20))
    assert isinstance(loaded.get("step"), int)

    # Vérifie que les retries PermissionError réussissent puis qu'un OSError persistant n'explose pas
    attempts = 0

    def _flaky_replace(self: Path, target: Path) -> Path:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("Windows lock simulation")
        return target

    monkeypatch.setattr(Path, "replace", _flaky_replace)
    await dc.write_json("flaky", {"ok": True})
    assert attempts == 3

    def _always_fail(self: Path, target: Path) -> Path:
        raise PermissionError("Locked permanently")

    monkeypatch.setattr(Path, "replace", _always_fail)
    await dc.write_json("always_locked", {"ok": False})


async def test_sdes_client_handles_non_json_200_cleanly():
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance page</html>")

    client = SDESClient()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        with pytest.raises(SDESUpstreamError):
            await client._get_json("/datafiles/test/count", {"millesime": "2026-11"})
    finally:
        await client.shutdown()


async def test_inpi_client_disk_ttl_expiration_dedup_and_legacy_read(tmp_path: Path):
    http_calls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        siren = request.url.params.get("q", "")
        http_calls.append(siren)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "siren": siren,
                        "nom_complet": f"SOCIETE {siren}",
                        "nature_juridique": "5710",
                        "dirigeants": [],
                    }
                ]
            },
        )

    client = INPICompanyClient()
    client._disk_cache = DiskCache(tmp_path)
    client._disk_map = {
        # Entrée expirée (doit déclencher un rafraîchissement HTTP)
        "111111111": {
            "cached_at": time.time() - (RNE_CACHE_TTL_SECONDS + 120),
            "data": {"siren": "111111111", "nom_complet": "OLD EXPIRED"},
        },
        # Entrée fraîche (ne doit pas déclencher d'appel HTTP)
        "222222222": {
            "cached_at": time.time() - 30,
            "data": {"siren": "222222222", "nom_complet": "FRESH CACHE", "dirigeants": []},
        },
        # Format historique non enveloppé (rétrocompatibilité)
        "333333333": {
            "siren": "333333333",
            "nom_complet": "LEGACY CACHE",
            "dirigeants": [],
        },
    }
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    try:
        # 1. Entrée expirée -> rafraîchie par HTTP et dédupliquée si appelée en parallèle
        r1a, r1b = await asyncio.gather(
            client._fetch_raw_by_siren("111111111"),
            client._fetch_raw_by_siren("111111111"),
        )
        assert r1a and r1a["nom_complet"] == "SOCIETE 111111111"
        assert r1b == r1a
        assert http_calls.count("111111111") == 1

        # 2. Entrée fraîche & entrée legacy -> lues sans HTTP
        r2 = await client._fetch_raw_by_siren("222222222")
        r3 = await client._fetch_raw_by_siren("333333333")
        assert r2 and r2["nom_complet"] == "FRESH CACHE"
        assert r3 and r3["nom_complet"] == "LEGACY CACHE"
        assert http_calls == ["111111111"]

        # 3. Vérifie le nouveau format enveloppé persisté sur disque
        disk_raw = json.loads((tmp_path / "rne_companies.json").read_text(encoding="utf-8"))
        assert "cached_at" in disk_raw["111111111"]
        assert disk_raw["111111111"]["data"]["nom_complet"] == "SOCIETE 111111111"
    finally:
        await client.shutdown()


def test_company_route_rejects_invalid_siren_with_400():
    with TestClient(app) as client:
        res = client.get("/api/companies/not-a-siren")
        assert res.status_code == 400
        assert res.json()["error"] == "validation_error"
