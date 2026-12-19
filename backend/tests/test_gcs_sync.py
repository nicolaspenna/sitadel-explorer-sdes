"""Tests unitaires pour la synchronisation optionnelle des snapshots vers GCS."""

from __future__ import annotations

import gzip
from pathlib import Path
import sqlite3

import httpx
import pytest

from app.core.gcs_sync import backup_sqlite_to_gcs, restore_file_from_gcs


@pytest.mark.asyncio
async def test_gcs_sync_noop_without_bucket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SITADEL_GCS_BUCKET", raising=False)
    target = tmp_path / "absent.db"
    assert await restore_file_from_gcs("sitadel_updates.db.gz", target) is False
    assert not target.exists()

    target.write_bytes(b"sqlite-data")
    assert await backup_sqlite_to_gcs(target, "sitadel_updates.db.gz") is False


@pytest.mark.asyncio
async def test_restore_file_from_gcs_gunzip_atomic_404_and_skip_existing(tmp_path: Path) -> None:
    raw = b"SQLite format 3\x00" + (b"sitadel-row-" * 200)
    gz_payload = gzip.compress(raw)

    def handler(request: httpx.Request) -> httpx.Response:
        if "missing.db.gz" in str(request.url):
            return httpx.Response(404, text="Not Found")
        assert request.headers.get("Authorization") == "Bearer test-token"
        return httpx.Response(200, content=gz_payload)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        out = tmp_path / "restored.db"
        ok = await restore_file_from_gcs(
            "sitadel_updates.db.gz",
            out,
            gunzip=True,
            bucket="test-bucket",
            client=client,
            token="test-token",
        )
        assert ok is True
        assert out.read_bytes() == raw

        # Ne réécrase jamais un fichier local existant non vide
        skipped = await restore_file_from_gcs(
            "sitadel_updates.db.gz",
            out,
            gunzip=True,
            bucket="test-bucket",
            client=client,
            token="test-token",
        )
        assert skipped is False

        # 404 géré proprement sans exception ni fichier résiduel
        missing = tmp_path / "missing.db"
        assert (
            await restore_file_from_gcs(
                "missing.db.gz",
                missing,
                gunzip=True,
                bucket="test-bucket",
                client=client,
                token="test-token",
            )
            is False
        )
        assert not missing.exists()


@pytest.mark.asyncio
async def test_backup_sqlite_to_gcs_wal_snapshot_and_valid_gzip(tmp_path: Path) -> None:
    db_path = tmp_path / "wal_test.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
    conn.execute("INSERT INTO items (id, label) VALUES (1, 'Permis Lyon')")
    conn.commit()
    conn.close()

    captured: dict[str, bytes | str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert "uploadType=media" in str(request.url)
        assert "name=sitadel_updates.db.gz" in str(request.url)
        assert request.headers.get("Content-Type") == "application/gzip"
        assert request.headers.get("Authorization") == "Bearer test-token"
        captured["body"] = request.content
        return httpx.Response(200, json={"name": "sitadel_updates.db.gz"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        ok = await backup_sqlite_to_gcs(
            db_path,
            "sitadel_updates.db.gz",
            bucket="test-bucket",
            client=client,
            token="test-token",
        )
        assert ok is True

    restored_path = tmp_path / "verified.db"
    restored_path.write_bytes(gzip.decompress(captured["body"]))  # type: ignore[arg-type]
    check = sqlite3.connect(str(restored_path))
    try:
        rows = check.execute("SELECT id, label FROM items").fetchall()
        assert rows == [(1, "Permis Lyon")]
    finally:
        check.close()
