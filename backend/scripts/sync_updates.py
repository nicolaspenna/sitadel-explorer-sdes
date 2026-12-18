"""Script CLI de capture et archivage différentiel du dernier millésime Sitadel (DiDo -> SQLite)."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.clients.sdes_client import SDESClient
from app.core.config import UPDATES_DB_PATH
from app.dictionaries.loader import DictionaryRegistry
from app.services.updates_service import UpdatesService
from app.services.updates_store import UpdatesStore


async def _main(millesime: str | None, prev_millesime: str | None) -> None:
    registry = DictionaryRegistry()
    client = SDESClient()
    store = UpdatesStore(UPDATES_DB_PATH)
    service = UpdatesService(client=client, registry=registry, store=store)
    await client.startup()
    try:
        run = await service.sync_millesime_blocking(
            millesime=millesime, prev_millesime=prev_millesime
        )
        print(json.dumps(run, ensure_ascii=False, indent=2))
    finally:
        await client.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Archive les projets nouveaux et actualisés d'un millésime Sitadel dans sitadel_updates.db."
    )
    parser.add_argument("--millesime", default=None, help="Millésime cible (défaut : le plus récent sur DiDo)")
    parser.add_argument("--prev", default=None, help="Millésime précédent de comparaison")
    args = parser.parse_args()
    asyncio.run(_main(args.millesime, args.prev))
