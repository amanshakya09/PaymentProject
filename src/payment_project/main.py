"""API Entrypoint (Composition Root + SRP): Creates FastAPI app and manages lifespan."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from payment_project.api.routes import evaluate, radar, webhooks
from payment_project.config import Settings
from payment_project.dependencies import AppContainer, build_app_container
from payment_project.version import __version__


def create_app(
    settings: Settings | None = None,
    *,
    container_override: AppContainer | None = None,
) -> FastAPI:
    """Construct configured FastAPI application cleanly without global import-time I/O."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_override or build_app_container(settings)
        app.state.container = container
        try:
            yield
        finally:
            if container_override is None:
                container.close()

    fastapi_app = FastAPI(
        title="PaymentProject Risk & Routing Control Plane",
        version=__version__,
        lifespan=lifespan,
    )
    if container_override is not None:
        fastapi_app.state.container = container_override
    fastapi_app.include_router(evaluate.router)
    fastapi_app.include_router(webhooks.router)
    fastapi_app.include_router(radar.router)
    return fastapi_app


app = create_app()
