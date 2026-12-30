"""CLI entrypoint for Antigravity Local."""

from __future__ import annotations

import argparse

import uvicorn

from antigravity_local.config import load_settings


def main() -> None:
    """Run the Antigravity Local web server."""
    settings = load_settings()

    parser = argparse.ArgumentParser(
        prog="antigravity-local",
        description="Run the Antigravity Local backend server.",
    )
    parser.add_argument("--host", default=settings.host, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=settings.port, help="Bind port (default: 8765)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    uvicorn.run(
        "antigravity_local.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
