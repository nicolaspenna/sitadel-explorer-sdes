"""Cache mémoire TTL async-safe avec déduplication des requêtes en cours et persistance disque."""

import asyncio
from collections import OrderedDict
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Awaitable, Callable, TypeVar
import uuid

T = TypeVar("T")

_MISSING = object()
logger = logging.getLogger(__name__)


def _atomic_write_sync(path: Path, serialized: str) -> None:
    """Écrit un fichier temporaire unique puis remplace la cible avec retries Windows."""
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_text(serialized, encoding="utf-8")
        for attempt in range(5):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.04 * (attempt + 1))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


class TTLCache:
    """Cache LRU en mémoire avec expiration TTL et déduplication des appels concurrents."""

    def __init__(self, max_size: int = 2048) -> None:
        self._max_size = max_size
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self._lock = asyncio.Lock()

    def get(self, key: str, default: Any = None) -> Any:
        """Retourne la valeur mise en cache si non expirée, sinon `default`."""
        entry = self._store.get(key)
        if entry is None:
            return default
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return default
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        """Stocke une valeur avec expiration TTL et éviction LRU."""
        expires_at = time.monotonic() + ttl_seconds
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)

    async def get_or_set(
        self,
        key: str,
        ttl_seconds: int,
        loader: Callable[[], Awaitable[T]],
    ) -> T:
        """Retourne depuis le cache (y compris None) ou exécute `loader` une seule fois en parallèle."""
        cached = self.get(key, _MISSING)
        if cached is not _MISSING:
            return cached  # type: ignore[return-value]

        async with self._lock:
            cached = self.get(key, _MISSING)
            if cached is not _MISSING:
                return cached  # type: ignore[return-value]
            fut = self._inflight.get(key)
            is_owner = fut is None
            if is_owner:
                fut = asyncio.get_running_loop().create_future()
                # Évite le warning "Future exception was never retrieved" si personne n'attend `fut`
                fut.add_done_callback(
                    lambda f: f.exception() if not f.cancelled() else None
                )
                self._inflight[key] = fut

        if not is_owner:
            return await asyncio.shield(fut)  # type: ignore[return-value]

        try:
            result = await loader()
            self.set(key, result, ttl_seconds)
            if not fut.done():
                fut.set_result(result)
            return result
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError):
                if not fut.done():
                    fut.cancel()
            elif not fut.done():
                fut.set_exception(exc)
            raise
        finally:
            self._inflight.pop(key, None)


class DiskCache:
    """Stockage JSON persistant sur disque (écriture asynchrone hors boucle événementielle)."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _path_for(self, namespace: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in namespace)
        return self._dir / f"{safe}.json"

    def read_json(self, namespace: str) -> dict[str, Any]:
        """Lit un fichier JSON de cache disque (retourne {} s'il n'existe pas ou est invalide)."""
        path = self._path_for(namespace)
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    async def write_json(self, namespace: str, payload: dict[str, Any]) -> None:
        """Sérialise un snapshot JSON et l'écrit atomiquement via un thread worker."""
        path = self._path_for(namespace)
        async with self._lock:
            try:
                serialized = json.dumps(payload, ensure_ascii=False, indent=2)
                await asyncio.to_thread(_atomic_write_sync, path, serialized)
            except OSError as exc:
                logger.warning("Échec écriture cache disque %s : %s", path.name, exc)
