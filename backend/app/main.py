"""Point d'entrée FastAPI : cycle de vie, middlewares, routes /api et service du frontend statique."""

import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from app.api.routes import (
    company,
    map as map_routes,
    metadata,
    parcels as parcels_routes,
    paris as paris_routes,
    patrimoine as patrimoine_routes,
    project_detail,
    projects,
    updates,
)
from app.clients.geo_client import GeoClient
from app.clients.inpi_client import INPICompanyClient
from app.clients.parcel_owners_client import ParcelOwnersClient
from app.clients.paris_urbanisme_client import ParisUrbanismeClient
from app.clients.sdes_client import SDESClient
from app.core.config import FRONTEND_DIR, MAP_DB_PATH, UPDATES_DB_PATH
from app.core.exceptions import register_exception_handlers
from app.core.gcs_sync import restore_startup_assets
from app.dictionaries.loader import DictionaryRegistry
from app.services.detail_service import DetailService
from app.services.map_geo_store import MapGeoStore
from app.services.map_service import MapService
from app.services.patrimoine_service import PatrimoineService
from app.services.search_service import SearchService
from app.services.updates_service import UpdatesService
from app.services.updates_store import UpdatesStore


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Charge les dictionnaires SDES au démarrage et gère le client HTTP DiDo."""
    registry = DictionaryRegistry()
    client = SDESClient()
    inpi_client = INPICompanyClient()
    geo_client = GeoClient()
    parcel_owners_client = ParcelOwnersClient()
    paris_client = ParisUrbanismeClient()
    await client.startup()
    await inpi_client.startup()
    await geo_client.startup()
    await parcel_owners_client.startup()
    await paris_client.startup()
    await restore_startup_assets()
    search_service = SearchService(client=client, registry=registry)
    detail_service = DetailService(
        client=client,
        registry=registry,
        search_service=search_service,
        inpi_client=inpi_client,
    )
    updates_store = UpdatesStore(UPDATES_DB_PATH)
    updates_service = UpdatesService(
        client=client,
        registry=registry,
        store=updates_store,
        inpi_client=inpi_client,
    )
    map_store = MapGeoStore(MAP_DB_PATH)
    map_service = MapService(
        client=client,
        registry=registry,
        geo_client=geo_client,
        store=map_store,
    )
    patrimoine_service = PatrimoineService(
        parcel_owners_client=parcel_owners_client,
        inpi_client=inpi_client,
        geo_client=geo_client,
        map_store=map_store,
        map_service=map_service,
        paris_client=paris_client,
    )
    await patrimoine_service.startup()

    app.state.registry = registry
    app.state.metadata_cache = registry.get_metadata_payload()
    app.state.sdes_client = client
    app.state.inpi_client = inpi_client
    app.state.geo_client = geo_client
    app.state.parcel_owners_client = parcel_owners_client
    app.state.paris_client = paris_client
    app.state.search_service = search_service
    app.state.detail_service = detail_service
    app.state.updates_store = updates_store
    app.state.updates_service = updates_service
    app.state.map_store = map_store
    app.state.map_service = map_service
    app.state.patrimoine_service = patrimoine_service

    try:
        yield
    finally:
        await patrimoine_service.shutdown()
        await paris_client.shutdown()
        await updates_service.shutdown()
        await parcel_owners_client.shutdown()
        await geo_client.shutdown()
        await inpi_client.shutdown()
        await client.shutdown()


class NoCacheStaticFiles(StaticFiles):
    """StaticFiles avec `Cache-Control: no-cache` (conserve ETag) pour éviter les ?v= en ES Modules."""

    async def get_response(self, path: str, scope: Scope) -> Any:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    """Construit l'instance FastAPI configurée."""
    app = FastAPI(
        title="Sitadel Explorer API",
        description="Interface modulaire d'exploration des autorisations d'urbanisme Sitadel (SDES / DiDo)",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def noindex_middleware(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        if os.environ.get("SITADEL_NOINDEX", "").strip().lower() in {"1", "true", "yes"}:
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response

    register_exception_handlers(app)

    app.include_router(metadata.router, prefix="/api")
    app.include_router(projects.router, prefix="/api")
    app.include_router(project_detail.router, prefix="/api")
    app.include_router(company.router, prefix="/api")
    app.include_router(updates.router, prefix="/api")
    app.include_router(map_routes.router, prefix="/api")
    app.include_router(parcels_routes.router, prefix="/api")
    app.include_router(patrimoine_routes.router, prefix="/api")
    app.include_router(paris_routes.router, prefix="/api")

    @app.get("/health", include_in_schema=False)
    async def health_shortcut() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/robots.txt", include_in_schema=False)
    async def robots_txt() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon_shortcut() -> Response:
        return Response(status_code=204)

    if FRONTEND_DIR.exists():
        app.mount("/css", NoCacheStaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
        app.mount("/js", NoCacheStaticFiles(directory=str(FRONTEND_DIR / "js")), name="js")

        @app.get("/", include_in_schema=False)
        async def serve_index() -> FileResponse:
            return FileResponse(
                str(FRONTEND_DIR / "index.html"),
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/suivi-actualisation", include_in_schema=False)
        async def serve_updates_page() -> FileResponse:
            return FileResponse(
                str(FRONTEND_DIR / "updates.html"),
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/carte", include_in_schema=False)
        async def serve_map_page() -> FileResponse:
            return FileResponse(
                str(FRONTEND_DIR / "carte.html"),
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/patrimoine", include_in_schema=False)
        async def serve_patrimoine_page() -> FileResponse:
            return FileResponse(
                str(FRONTEND_DIR / "patrimoine.html"),
                headers={"Cache-Control": "no-cache"},
            )

    return app


app = create_app()
