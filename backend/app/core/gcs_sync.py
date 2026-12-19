"""Synchronisation optionnelle des snapshots SQLite/JSON vers Google Cloud Storage (Cloud Run).

100 % inactif en local lorsque la variable d'environnement `SITADEL_GCS_BUCKET` est absente.
Utilise le serveur de métadonnées GCE/Cloud Run pour obtenir le jeton OAuth sans dépendance SDK externe.
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import quote
import uuid
import zlib

import httpx

from app.core.config import ACTIVE_MILLESIME, CACHE_DIR, MAP_DB_PATH, UPDATES_DB_PATH

logger = logging.getLogger(__name__)

METADATA_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)
GCS_API_BASE = "https://storage.googleapis.com"
_CHUNK_SIZE = 1024 * 1024


def get_gcs_bucket() -> str:
    """Retourne le nom du bucket GCS configuré ou une chaîne vide."""
    return os.environ.get("SITADEL_GCS_BUCKET", "").strip()


async def fetch_metadata_access_token(client: httpx.AsyncClient) -> str | None:
    """Récupère un jeton d'accès OAuth2 depuis le serveur de métadonnées Cloud Run."""
    try:
        resp = await client.get(
            METADATA_TOKEN_URL,
            headers={"Metadata-Flavor": "Google"},
            timeout=5.0,
        )
        if resp.status_code != 200:
            logger.warning("GCS metadata token HTTP %s", resp.status_code)
            return None
        token = str((resp.json() or {}).get("access_token") or "").strip()
        return token or None
    except Exception as exc:
        logger.warning("GCS metadata token unavailable: %s", exc)
        return None


def _snapshot_and_gzip_sqlite_sync(db_path: Path, out_gz_path: Path) -> None:
    """Crée une copie cohérente (compatible WAL) de `db_path` puis la compresse en gzip."""
    tmp_db_fd, tmp_db_name = tempfile.mkstemp(prefix="gcs_snap_", suffix=".db", dir=str(db_path.parent))
    os.close(tmp_db_fd)
    tmp_db_path = Path(tmp_db_name)
    try:
        src = sqlite3.connect(str(db_path), timeout=30.0)
        dst = sqlite3.connect(str(tmp_db_path), timeout=30.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        with tmp_db_path.open("rb") as f_in, gzip.open(out_gz_path, "wb", compresslevel=6) as f_out:
            while True:
                chunk = f_in.read(_CHUNK_SIZE)
                if not chunk:
                    break
                f_out.write(chunk)
    finally:
        try:
            if tmp_db_path.exists():
                tmp_db_path.unlink()
        except OSError:
            pass


async def restore_file_from_gcs(
    object_name: str,
    local_path: Path,
    *,
    gunzip: bool = True,
    bucket: str | None = None,
    client: httpx.AsyncClient | None = None,
    token: str | None = None,
) -> bool:
    """Télécharge un objet GCS en streaming (avec décompression gzip) vers `local_path`.

    - Sans effet (retourne `False`) si aucun bucket n'est configuré.
    - Ne réécrase jamais un fichier local existant non vide.
    - Remplacement atomique via fichier temporaire dans le même répertoire.
    """
    target_bucket = (bucket if bucket is not None else get_gcs_bucket()).strip()
    if not target_bucket:
        return False

    try:
        if local_path.exists() and local_path.stat().st_size > 0:
            return False
    except OSError:
        pass

    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = local_path.parent / f".{local_path.name}.{uuid.uuid4().hex}.tmp"
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))

    try:
        access_token = token or await fetch_metadata_access_token(http)
        if not access_token:
            return False

        encoded_name = quote(object_name, safe="")
        url = f"{GCS_API_BASE}/storage/v1/b/{quote(target_bucket, safe='')}/o/{encoded_name}?alt=media"
        headers = {"Authorization": f"Bearer {access_token}"}

        async with http.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 404:
                logger.info("GCS object not found (skipping): gs://%s/%s", target_bucket, object_name)
                return False
            if resp.status_code != 200:
                logger.warning(
                    "GCS restore HTTP %s for gs://%s/%s",
                    resp.status_code,
                    target_bucket,
                    object_name,
                )
                return False

            decomp = zlib.decompressobj(wbits=31) if gunzip else None
            with tmp_path.open("wb") as f_out:
                async for chunk in resp.aiter_bytes(chunk_size=262144):
                    if not chunk:
                        continue
                    if decomp is not None:
                        data = decomp.decompress(chunk)
                        if data:
                            f_out.write(data)
                    else:
                        f_out.write(chunk)
                if decomp is not None:
                    tail = decomp.flush()
                    if tail:
                        f_out.write(tail)

        os.replace(tmp_path, local_path)
        size_mb = local_path.stat().st_size / 1048576.0
        logger.info(
            "GCS restored gs://%s/%s -> %s (%.2f MB)",
            target_bucket,
            object_name,
            local_path,
            size_mb,
        )
        return True
    except Exception as exc:
        logger.warning("GCS restore failed for gs://%s/%s: %s", target_bucket, object_name, exc)
        return False
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        if owns_client:
            await http.aclose()


async def backup_sqlite_to_gcs(
    db_path: Path,
    object_name: str,
    *,
    bucket: str | None = None,
    client: httpx.AsyncClient | None = None,
    token: str | None = None,
) -> bool:
    """Sauvegarde une base SQLite (compatible WAL via `backup()`) en gzip vers GCS."""
    target_bucket = (bucket if bucket is not None else get_gcs_bucket()).strip()
    if not target_bucket or not db_path.exists():
        return False

    tmp_gz_fd, tmp_gz_name = tempfile.mkstemp(
        prefix="gcs_up_",
        suffix=".gz",
        dir=str(db_path.parent),
    )
    os.close(tmp_gz_fd)
    tmp_gz_path = Path(tmp_gz_name)
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0))

    try:
        access_token = token or await fetch_metadata_access_token(http)
        if not access_token:
            return False

        await asyncio.to_thread(_snapshot_and_gzip_sqlite_sync, db_path, tmp_gz_path)
        payload = await asyncio.to_thread(tmp_gz_path.read_bytes)

        encoded_name = quote(object_name, safe="")
        url = (
            f"{GCS_API_BASE}/upload/storage/v1/b/{quote(target_bucket, safe='')}/o"
            f"?uploadType=media&name={encoded_name}"
        )
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/gzip",
        }
        resp = await http.post(url, content=payload, headers=headers)
        if resp.status_code not in (200, 201):
            logger.warning(
                "GCS backup HTTP %s for gs://%s/%s",
                resp.status_code,
                target_bucket,
                object_name,
            )
            return False

        logger.info(
            "GCS backed up %s -> gs://%s/%s (%.2f MB gz)",
            db_path,
            target_bucket,
            object_name,
            len(payload) / 1048576.0,
        )
        return True
    except Exception as exc:
        logger.warning("GCS backup failed for gs://%s/%s: %s", target_bucket, object_name, exc)
        return False
    finally:
        try:
            if tmp_gz_path.exists():
                tmp_gz_path.unlink()
        except OSError:
            pass
        if owns_client:
            await http.aclose()


async def restore_startup_assets() -> dict[str, bool]:
    """Restaure en parallèle depuis GCS les bases SQLite et caches JSON préchauffés au démarrage."""
    bucket = get_gcs_bucket()
    if not bucket:
        return {}

    assets: list[tuple[str, Path]] = [
        ("sitadel_updates.db.gz", UPDATES_DB_PATH),
        ("sitadel_map.db.gz", MAP_DB_PATH),
        (
            f"global_facets_{ACTIVE_MILLESIME}.json.gz",
            CACHE_DIR / f"global_facets_{ACTIVE_MILLESIME}.json",
        ),
        (
            "geo_communes_centroids.json.gz",
            CACHE_DIR / "geo_communes_centroids.json",
        ),
    ]

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        token = await fetch_metadata_access_token(client)
        if not token:
            logger.warning("GCS startup restore skipped: no access token.")
            return {name: False for name, _ in assets}

        results = await asyncio.gather(
            *(
                restore_file_from_gcs(
                    obj_name,
                    local_path,
                    gunzip=True,
                    bucket=bucket,
                    client=client,
                    token=token,
                )
                for obj_name, local_path in assets
            )
        )
        return {name: ok for (name, _), ok in zip(assets, results)}
