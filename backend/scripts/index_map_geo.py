"""Script CLI pour pré-indexer et géocoder les permis Sitadel dans `backend/data/sitadel_map.db`."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.clients.geo_client import GeoClient
from app.clients.sdes_client import SDESClient
from app.core.config import DATASET_ORDER, MAP_DB_PATH, UPDATES_DB_PATH
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.filters import parse_search_params_from_query
from app.services.map_geo_store import MapGeoStore
from app.services.map_service import MapService


async def _main(args: argparse.Namespace) -> None:
    registry = DictionaryRegistry()
    sdes_client = SDESClient()
    geo_client = GeoClient()
    await sdes_client.startup()
    await geo_client.startup()
    try:
        store = MapGeoStore(MAP_DB_PATH)
        service = MapService(
            client=sdes_client,
            registry=registry,
            geo_client=geo_client,
            store=store,
        )
        results: dict[str, object] = {}

        if args.from_updates:
            results["updates_index"] = await service.index_from_updates_db(
                UPDATES_DB_PATH,
                millesime=args.millesime,
                use_cadastre_communes=args.with_cadastre,
            )

        if args.years or args.dep or args.comm:
            params = parse_search_params_from_query(
                datasets=args.datasets or "all",
                dep_codes=args.dep,
                comm_codes=args.comm,
                years=args.years,
            )
            results["dido_hydrate"] = await service.hydrate_filter_from_dido(
                params,
                max_rows=args.limit,
            )

        if args.cadastre_commune:
            results["cadastre_upgrade"] = await service.upgrade_commune_cadastre(
                args.cadastre_commune
            )

        if not results:
            results["status"] = await service.get_status()

        print(json.dumps(results, indent=2, ensure_ascii=False))
    finally:
        await geo_client.shutdown()
        await sdes_client.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Indexation géospatiale et géocodage des permis Sitadel pour l'onglet Carte."
    )
    parser.add_argument(
        "--from-updates",
        action="store_true",
        help="Indexe les dossiers archivés dans backend/data/sitadel_updates.db",
    )
    parser.add_argument("--millesime", default=None, help="Millésime cible pour --from-updates")
    parser.add_argument(
        "--with-cadastre",
        action="store_true",
        help="Télécharge les parcelles Etalab pendant l'indexation (lent sur toute la France)",
    )
    parser.add_argument("--years", default=None, help="Années DiDo à hydrater (ex: 2026)")
    parser.add_argument("--dep", default=None, help="Départements à hydrater (ex: 75,69)")
    parser.add_argument("--comm", default=None, help="Communes INSEE à hydrater (ex: 69382)")
    parser.add_argument(
        "--datasets",
        default=",".join(DATASET_ORDER),
        help="Jeux Sitadel (par défaut: logements,locaux,amenager,demolir)",
    )
    parser.add_argument("--limit", type=int, default=4000, help="Plafond de lignes par filtre DiDo")
    parser.add_argument("--cadastre-commune", default=None, help="Code commune INSEE à enrichir")

    parsed_args = parser.parse_args()
    asyncio.run(_main(parsed_args))
