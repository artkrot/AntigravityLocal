"""FastAPI application factory."""

from __future__ import annotations

import hashlib
import hmac
import html
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from antigravity_local import __version__
from antigravity_local.api import chat, models, sessions, settings, workspace
from antigravity_local.services.agent_manager import agent_manager

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_DEFAULT_ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
_SESSION_EXPORT_PATH_RE = re.compile(r"^/api/sessions/[^/]+/export$")
_AUTH_COOKIE_NAME = "agl_api_token"


def _resolve_allowed_hosts(allowed_hosts: list[str] | None) -> list[str]:
    if allowed_hosts is not None:
        return list(allowed_hosts)
    env_hosts = os.environ.get("ANTIGRAVITY_LOCAL_ALLOWED_HOSTS", "").strip()
    if env_hosts:
        parsed = [h.strip() for h in env_hosts.split(",") if h.strip()]
        if parsed:
            return parsed
    return list(_DEFAULT_ALLOWED_HOSTS)


def _is_query_token_route(method: str, path: str) -> bool:
    if method != "GET":
        return False
    return path == "/api/workspace/media" or bool(_SESSION_EXPORT_PATH_RE.match(path))


@asynccontextmanager
async def _lifespan(_: FastAPI):
    try:
        yield
    finally:
        await agent_manager.close_all()


def create_app(
    auth_token: str | None = None,
    allowed_hosts: list[str] | None = None,
) -> FastAPI:
    """Create and configure the Antigravity Local FastAPI app."""
    app = FastAPI(
        title="Antigravity Local",
        version=__version__,
        description="Local-first Web UI and backend built on the google-antigravity SDK",
        lifespan=_lifespan,
    )

    token = (
        auth_token
        or os.environ.get("ANTIGRAVITY_LOCAL_API_TOKEN", "").strip()
        or secrets.token_urlsafe(32)
    )
    app.state.api_token = token
    hosts = _resolve_allowed_hosts(allowed_hosts)

    app.include_router(models.router)
    app.include_router(settings.router)
    app.include_router(chat.router)
    app.include_router(workspace.router)
    app.include_router(sessions.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    def _serve_index() -> HTMLResponse:
        index_path = _STATIC_DIR / "index.html"
        content = index_path.read_text(encoding="utf-8")
        launch_tag = hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]
        content = content.replace(
            'src="/js/app.js"',
            f'src="/js/app.js?v={launch_tag}"',
            1,
        )
        meta_tag = f'  <meta name="api-token" content="{html.escape(token, quote=True)}" />\n'
        if "</head>" in content:
            content = content.replace("</head>", f"{meta_tag}</head>", 1)
        else:
            content = f"{meta_tag}{content}"
        resp = HTMLResponse(
            content=content,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
        resp.set_cookie(
            key=_AUTH_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return resp

    @app.get("/", include_in_schema=False)
    async def index_root() -> HTMLResponse:
        return _serve_index()

    @app.get("/index.html", include_in_schema=False)
    async def index_html() -> HTMLResponse:
        return _serve_index()

    @app.middleware("http")
    async def _security_and_cache_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(
                    {"detail": "Cross-site request blocked."},
                    status_code=403,
                )

            origin = request.headers.get("origin")
            if origin is not None:
                parsed = urlparse(origin.strip())
                req_host = request.headers.get("host", "").strip().lower()
                if (
                    parsed.scheme not in {"http", "https"}
                    or not parsed.netloc
                    or parsed.netloc.lower() != req_host
                ):
                    return JSONResponse(
                        {"detail": "Cross-origin request blocked."},
                        status_code=403,
                    )

            authorized = False
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                candidate = auth_header[7:].strip()
                if candidate and hmac.compare_digest(candidate, token):
                    authorized = True

            if not authorized:
                cookie_token = request.cookies.get(_AUTH_COOKIE_NAME, "").strip()
                if cookie_token and hmac.compare_digest(cookie_token, token):
                    authorized = True

            if not authorized and _is_query_token_route(request.method, path):
                q_token = request.query_params.get("token", "").strip()
                if q_token and hmac.compare_digest(q_token, token):
                    authorized = True

            if not authorized:
                return JSONResponse(
                    {"detail": "Missing or invalid API bearer token."},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )

        response = await call_next(request)
        if path == "/styles.css" or path.startswith("/js/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # Registered last so TrustedHostMiddleware is outermost and runs first.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    # Mounted last so API/health/index routes win; static assets served at "/".
    if _STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")

    return app
