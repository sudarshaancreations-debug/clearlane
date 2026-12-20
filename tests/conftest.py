"""Shared offline pytest fixtures for AnythingRouter."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


@pytest.fixture()
def temp_watch_dir(tmp_path: Path) -> Path:
    watch_dir = tmp_path / "watch_root"
    watch_dir.mkdir(parents=True, exist_ok=True)
    return watch_dir


@pytest.fixture()
def make_test_app(tmp_path: Path):
    """Factory fixture that creates an isolated FastAPI app with a temp SQLite DB."""
    created_clients: list[TestClient] = []

    def _factory(
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        gateway_auth_token: str | None = None,
        webhook_signing_secret: str | None = "whsec_test_secret_12345",
        anythingllm_api_key: str | None = "allm_test_key_99999",
        circuit_failure_threshold: int = 2,
        default_circuit_cooldown_seconds: int = 30,
    ) -> TestClient:
        db_file = tmp_path / f"router_{len(created_clients)}.db"
        cfg = Settings(
            host="127.0.0.1",
            port=18900,
            db_path=db_file,
            gateway_auth_token=gateway_auth_token,
            webhook_signing_secret=webhook_signing_secret,
            anythingllm_api_key=anythingllm_api_key,
            circuit_failure_threshold=circuit_failure_threshold,
            default_circuit_cooldown_seconds=default_circuit_cooldown_seconds,
            frontend_dist_dir=tmp_path / "nonexistent_dist",
        )
        async_client = httpx.AsyncClient(transport=transport) if transport else None
        app = create_app(
            settings=cfg,
            http_client=async_client,
            enable_background_services=False,
        )
        client = TestClient(app)
        client.__enter__()
        created_clients.append(client)
        return client

    yield _factory

    for c in created_clients:
        c.__exit__(None, None, None)


@pytest.fixture()
def test_client(make_test_app) -> Iterator[TestClient]:
    yield make_test_app()
