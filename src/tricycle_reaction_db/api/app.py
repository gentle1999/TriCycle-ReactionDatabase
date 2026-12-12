import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from tricycle_reaction_db import __version__
from tricycle_reaction_db.api.apps import voyager_subapp
from tricycle_reaction_db.api.authentication import (
    AuthenticationMiddleware,
    get_authenticated_principal,
    get_optional_principal,
)
from tricycle_reaction_db.api.core import router as core_router
from tricycle_reaction_db.api.mcp import mcp_http_app
from tricycle_reaction_db.api.nexusx import (
    playground_config,
    playground_schema,
)
from tricycle_reaction_db.api.nexusx import (
    router as nexusx_router,
)
from tricycle_reaction_db.api.proxy import ForwardedPrefixMiddleware
from tricycle_reaction_db.api.query_guards import install_query_guards
from tricycle_reaction_db.api.routes import (
    auth_router,
    depiction_router,
    graphql_router,
    health_router,
    metrics_router,
    organization_router,
    project_router,
    upload_batch_router,
    upload_router,
    user_router,
)
from tricycle_reaction_db.api.routes.graphql import DIRECT_PLAYGROUND_QUERY, create_graphql_router
from tricycle_reaction_db.api.routes.workspace import router as workspace_router
from tricycle_reaction_db.application.rate_limits import close_rate_limit_clients
from tricycle_reaction_db.application.services.artifact_uploads import (
    close_molop_process_pool,
    warm_storage_process_pool,
)
from tricycle_reaction_db.application.services.frame_search import frame_search_index
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.session import dispose_engine, session_factory

logger = logging.getLogger(__name__)


async def _sync_frame_index() -> None:
    try:
        await frame_search_index.synchronize(session_factory)
    except Exception:
        logger.exception("Frame text index synchronization failed, will retry")


async def _refresh_frame_index() -> None:
    while True:
        await asyncio.sleep(5)
        await _sync_frame_index()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    try:
        try:
            warmed_storage_workers = await warm_storage_process_pool()
            logger.info(
                "warmed shared RustFS storage process pool workers=%d configured=%d",
                warmed_storage_workers,
                get_settings().ingestion.upload_max_concurrency,
            )
        except Exception:
            # API startup should remain available during a transient RustFS
            # outage; the persistent pool will retry lazily on the first stage.
            logger.exception("failed to warm shared RustFS storage process pool")
        await _sync_frame_index()
        refresh = asyncio.create_task(_refresh_frame_index())
        try:
            async with mcp_http_app.lifespan(mcp_http_app):
                yield
        finally:
            refresh.cancel()
            with suppress(asyncio.CancelledError):
                await refresh
    finally:
        await close_molop_process_pool()
        await close_rate_limit_clients()
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.runtime.app_name,
        version=__version__,
        debug=settings.runtime.debug,
        lifespan=lifespan,
    )
    install_query_guards(application)
    application.add_middleware(ForwardedPrefixMiddleware)
    application.add_middleware(AuthenticationMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.identity.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", settings.identity.csrf_header_name],
        allow_credentials=True,
    )
    application.include_router(health_router)
    application.include_router(metrics_router)
    application.include_router(auth_router)
    application.include_router(project_router)
    application.include_router(organization_router)
    application.include_router(user_router)
    application.include_router(core_router)
    application.include_router(workspace_router)
    application.include_router(upload_router)
    application.include_router(upload_batch_router)
    authenticated = [Depends(get_authenticated_principal)]
    optional_principal = [Depends(get_optional_principal)]
    # AuthenticationMiddleware requires credentials outside the explicit
    # catalogue allowlist, including for every NexusX mutation.
    application.include_router(nexusx_router, dependencies=optional_principal)
    application.include_router(
        create_graphql_router(
            playground_config,
            playground_schema,
            prefix="/graphql-playground",
            graphiql_prefix="/graphql",
            graphiql_title=f"Direct-list GraphQL - {settings.runtime.brand_name}",
            default_query=DIRECT_PLAYGROUND_QUERY,
        ),
        dependencies=authenticated,
    )
    application.include_router(graphql_router, dependencies=authenticated)
    application.include_router(depiction_router, dependencies=optional_principal)
    application.mount("/mcp", mcp_http_app, name="mcp")
    application.mount("/voyager", voyager_subapp, name="voyager")
    return application


app = create_app()
