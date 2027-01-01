"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from antigravity_local import __version__
from antigravity_local.api import chat, models, sessions, settings, workspace
from antigravity_local.services.agent_manager import agent_manager

_STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def _lifespan(_: FastAPI):
    try:
        yield
    finally:
        await agent_manager.close_all()


def create_app() -> FastAPI:
    """Create and configure the Antigravity Local FastAPI app."""
    app = FastAPI(
        title="Antigravity Local",
        version=__version__,
        description="Local-first Web UI and backend built on the google-antigravity SDK",
        lifespan=_lifespan,
    )

    app.include_router(models.router)
    app.include_router(settings.router)
    app.include_router(chat.router)
    app.include_router(workspace.router)
    app.include_router(sessions.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.middleware("http")
    async def _no_cache_static_assets(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path in {"/", "/index.html", "/styles.css"} or path.startswith("/js/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # Mounted last so API/health routes win; html=True serves index.html at "/".
    if _STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")

    return app
