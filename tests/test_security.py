"""Tests for localhost security hardening: host, origin, bearer token, CLI, and secrets."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antigravity_local import __main__ as cli_main
from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, load_settings


def test_trusted_host_middleware_blocks_dns_rebinding(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    app = create_app(auth_token="test-token")

    evil_client = TestClient(
        app,
        base_url="http://evil.com:8765",
        headers={"Authorization": "Bearer test-token"},
    )
    assert evil_client.get("/api/settings").status_code == 400

    testserver_client = TestClient(
        app,
        base_url="http://testserver",
        headers={"Authorization": "Bearer test-token"},
    )
    assert testserver_client.get("/api/settings").status_code == 400

    for base in ("http://127.0.0.1:8765", "http://localhost:8765", "http://[::1]:8765"):
        ok_client = TestClient(
            app,
            base_url=base,
            headers={"Authorization": "Bearer test-token"},
        )
        assert ok_client.get("/api/settings").status_code == 200


def test_origin_and_sec_fetch_site_blocking(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    app = create_app(auth_token="test-token")

    raw_client = TestClient(app, base_url="http://127.0.0.1:8765", headers={})
    auth_headers = {"Authorization": "Bearer test-token"}

    r_evil_origin = raw_client.get(
        "/api/settings",
        headers={**auth_headers, "Origin": "https://evil.com"},
    )
    assert r_evil_origin.status_code == 403

    r_other_port = raw_client.get(
        "/api/settings",
        headers={**auth_headers, "Origin": "http://localhost:3000"},
    )
    assert r_other_port.status_code == 403

    r_cross_site = raw_client.get(
        "/api/settings",
        headers={**auth_headers, "Sec-Fetch-Site": "cross-site"},
    )
    assert r_cross_site.status_code == 403

    r_same_origin = raw_client.get(
        "/api/settings",
        headers={
            **auth_headers,
            "Origin": "http://127.0.0.1:8765",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert r_same_origin.status_code == 200


def test_bearer_token_enforcement_and_query_token_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    app = create_app(auth_token="secret-tok-123")
    raw_client = TestClient(app, base_url="http://127.0.0.1:8765", headers={})

    # /health stays unauthenticated
    assert raw_client.get("/health").status_code == 200

    # API routes reject missing or wrong token
    assert raw_client.get("/api/settings").status_code == 401
    assert (
        raw_client.get(
            "/api/settings",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )

    # Query token is rejected on general API routes
    assert raw_client.get("/api/settings?token=secret-tok-123").status_code == 401

    # Valid Bearer token succeeds
    assert (
        raw_client.get(
            "/api/settings",
            headers={"Authorization": "Bearer secret-tok-123"},
        ).status_code
        == 200
    )

    # Query token is allowed on GET /api/workspace/media and GET /api/sessions/{id}/export
    media_file = tmp_path / "sample.png"
    media_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    raw_client.put(
        "/api/settings",
        headers={"Authorization": "Bearer secret-tok-123"},
        json={"media_output_dirs": [str(tmp_path)]},
    )
    media_resp = raw_client.get(
        f"/api/workspace/media?path={media_file}&token=secret-tok-123"
    )
    assert media_resp.status_code == 200

    created = raw_client.post(
        "/api/sessions",
        headers={"Authorization": "Bearer secret-tok-123"},
        json={"title": "Export Test"},
    ).json()
    export_resp = raw_client.get(
        f"/api/sessions/{created['id']}/export?format=md&token=secret-tok-123"
    )
    assert export_resp.status_code == 200


def test_index_injects_api_token_meta_tag_and_no_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    app = create_app()
    raw_client = TestClient(app, base_url="http://127.0.0.1:8765", headers={})

    resp = raw_client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.headers.get("x-content-type-options") == "nosniff"
    match = re.search(
        r'<meta\s+name="api-token"\s+content="([^"]+)"\s*/?>',
        resp.text,
    )
    assert match is not None
    assert match.group(1) == app.state.api_token


def test_cli_refuses_non_loopback_without_opt_in(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTIGRAVITY_LOCAL_API_TOKEN", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_LOCAL_ALLOWED_HOSTS", raising=False)

    called: list[dict[str, object]] = []
    monkeypatch.setattr(
        cli_main.uvicorn,
        "run",
        lambda *args, **kwargs: called.append({"args": args, "kwargs": kwargs}),
    )

    monkeypatch.setattr(sys, "argv", ["antigravity-local", "--host", "0.0.0.0"])
    with pytest.raises(SystemExit) as exc:
        cli_main.main()
    assert exc.value.code == 2
    assert called == []

    monkeypatch.setattr(
        sys,
        "argv",
        ["antigravity-local", "--host", "0.0.0.0", "--allow-non-loopback"],
    )
    cli_main.main()
    assert len(called) == 1
    assert os.environ.get("ANTIGRAVITY_LOCAL_ALLOWED_HOSTS") == "*"
    assert bool(os.environ.get("ANTIGRAVITY_LOCAL_API_TOKEN"))


def test_secrets_are_stored_outside_settings_json_and_never_returned(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app(auth_token="tok"))

    put_resp = client.put(
        "/api/settings",
        json={
            "gemini_api_key": "AIza-super-secret",
            "custom_endpoints": [
                {
                    "id": "ep1",
                    "name": "LAN vLLM",
                    "base_url": "http://localhost:8000/v1",
                    "api_key": "sk-custom-secret",
                    "enabled": True,
                }
            ],
        },
    )
    assert put_resp.status_code == 200
    body = put_resp.json()
    assert "gemini_api_key" not in body
    assert body["has_gemini_api_key"] is True
    assert "api_key" not in body["custom_endpoints"][0]
    assert body["custom_endpoints"][0]["has_api_key"] is True
    assert "AIza-super-secret" not in put_resp.text
    assert "sk-custom-secret" not in put_resp.text

    # settings.json must not contain plaintext secrets
    raw_settings = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert raw_settings.get("gemini_api_key") is None
    assert raw_settings["custom_endpoints"][0].get("api_key") is None

    # Hydrated in-memory settings still have the keys for backend use
    loaded = load_settings()
    assert loaded.gemini_api_key == "AIza-super-secret"
    assert loaded.custom_endpoints[0].api_key == "sk-custom-secret"

    # Updating unrelated setting without resending keys preserves them
    put_again = client.put(
        "/api/settings",
        json={
            "port": 9100,
            "custom_endpoints": [
                {
                    "id": "ep1",
                    "name": "LAN vLLM",
                    "base_url": "http://localhost:8000/v1",
                    "enabled": True,
                }
            ],
        },
    )
    assert put_again.status_code == 200
    assert put_again.json()["has_gemini_api_key"] is True
    assert put_again.json()["custom_endpoints"][0]["has_api_key"] is True

    # Clearing removes the secrets
    cleared = client.put(
        "/api/settings",
        json={
            "clear_gemini_api_key": True,
            "custom_endpoints": [
                {
                    "id": "ep1",
                    "name": "LAN vLLM",
                    "base_url": "http://localhost:8000/v1",
                    "clear_api_key": True,
                    "enabled": True,
                }
            ],
        },
    )
    assert cleared.status_code == 200
    assert cleared.json()["has_gemini_api_key"] is False
    assert cleared.json()["custom_endpoints"][0]["has_api_key"] is False
    reloaded = load_settings()
    assert reloaded.gemini_api_key is None
    assert reloaded.custom_endpoints[0].api_key is None


def test_tool_approval_enabled_by_default() -> None:
    assert AppSettings().require_tool_approval is True


def test_portable_build_script_blocks_user_data_and_secrets() -> None:
    script = Path("scripts/build_portable_package.ps1").read_text(encoding="utf-8")
    assert ".portable" in script
    assert "secrets.json" in script
    assert "settings.json" in script
    assert "ForbiddenHits" in script


def test_index_cookie_auth_and_cross_site_still_blocked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    app = create_app(auth_token="cookie-tok-456")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={})

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "/js/app.js?v=" in index_resp.text
    set_cookie = index_resp.headers.get("set-cookie", "").lower()
    assert "agl_api_token=cookie-tok-456" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie

    # Same-origin request authenticated via HttpOnly cookie succeeds without Authorization header
    ok_resp = client.get("/api/models/lmstudio/status")
    assert ok_resp.status_code == 200

    # Cross-origin and cross-site requests with valid cookie are still blocked (403)
    assert (
        client.get(
            "/api/models/lmstudio/status",
            headers={"Origin": "https://evil.com"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/models/lmstudio/status",
            headers={"Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )

    # Wrong cookie is rejected (401)
    bad_client = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        headers={"Cookie": "agl_api_token=wrong"},
    )
    assert bad_client.get("/api/models/lmstudio/status").status_code == 401
