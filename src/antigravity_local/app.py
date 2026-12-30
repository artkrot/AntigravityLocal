"""FastAPI application factory."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from antigravity_local import __version__
from antigravity_local.api import chat, models, settings, workspace

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app() -> FastAPI:
    """Create and configure the Antigravity Local FastAPI app."""
    app = FastAPI(
        title="Antigravity Local",
        version=__version__,
        description="Local-first Web UI and backend built on the google-antigravity SDK",
    )

    app.include_router(models.router)
    app.include_router(settings.router)
    app.include_router(chat.router)
    app.include_router(workspace.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    # Mounted last so API/health routes win; html=True serves index.html at "/".
    if _STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")

    return app
