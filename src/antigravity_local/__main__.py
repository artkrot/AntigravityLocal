"""CLI entrypoint for Antigravity Local."""

from __future__ import annotations

import argparse
import os
import secrets
import threading
import webbrowser

import uvicorn

from antigravity_local.config import is_loopback_host, load_settings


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
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the Web UI in the default browser on startup",
    )
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="Explicitly allow binding to a non-loopback host (e.g. 0.0.0.0)",
    )
    args = parser.parse_args()

    if not is_loopback_host(args.host) and not args.allow_non_loopback:
        parser.error(
            f"Refusing to bind to non-loopback host '{args.host}'. "
            "Pass --allow-non-loopback to explicitly opt in."
        )

    if not os.environ.get("ANTIGRAVITY_LOCAL_API_TOKEN"):
        os.environ["ANTIGRAVITY_LOCAL_API_TOKEN"] = secrets.token_urlsafe(32)

    if args.allow_non_loopback and not is_loopback_host(args.host):
        cleaned_host = args.host.strip().strip("[]")
        if cleaned_host in {"0.0.0.0", "::"}:
            os.environ["ANTIGRAVITY_LOCAL_ALLOWED_HOSTS"] = "*"
        else:
            os.environ["ANTIGRAVITY_LOCAL_ALLOWED_HOSTS"] = (
                f"localhost,127.0.0.1,[::1],{args.host.strip()}"
            )

    if args.open:
        cleaned_host = args.host.strip().strip("[]")
        open_host = "127.0.0.1" if cleaned_host in {"0.0.0.0", "::"} else args.host
        url = f"http://{open_host}:{args.port}"
        timer = threading.Timer(1.5, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()

    uvicorn.run(
        "antigravity_local.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
