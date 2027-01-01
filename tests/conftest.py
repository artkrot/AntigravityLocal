"""Shared test fixtures for Antigravity Local."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _default_trusted_testclient(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Default TestClient calls to trusted localhost + app bearer token.

    Tests that explicitly pass ``base_url`` or ``headers`` bypass injection so
    security tests can exercise untrusted hosts, origins, and missing tokens.
    """
    orig_init = TestClient.__init__

    def wrapped_init(self: TestClient, app: Any, *args: Any, **kwargs: Any) -> None:
        if "base_url" not in kwargs:
            kwargs["base_url"] = "http://127.0.0.1:8765"
        if "headers" not in kwargs:
            token = getattr(getattr(app, "state", None), "api_token", None)
            if token:
                kwargs["headers"] = {"Authorization": f"Bearer {token}"}
        orig_init(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", wrapped_init)
    yield
