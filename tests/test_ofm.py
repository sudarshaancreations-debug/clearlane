"""Offline tests for Our Free Model (OFM) external loopback sidecar integration."""

from __future__ import annotations

import json

import httpx
import respx

from backend.config import Settings
from backend.main import create_app


def _make_ofm_client(tmp_path, monkeypatch, ofm_key: str | None = "ofm_secret_forward_key_123"):
    from fastapi.testclient import TestClient

    if ofm_key is not None:
        monkeypatch.setenv("OFM_API_KEY", ofm_key)
    else:
        monkeypatch.delenv("OFM_API_KEY", raising=False)

    cfg = Settings(
        host="127.0.0.1",
        port=18900,
        db_path=tmp_path / "ofm_test.db",
        ofm_base_url="http://127.0.0.1:18902/v1",
        ofm_api_key=ofm_key,
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=cfg, enable_background_services=False)
    return TestClient(app)


def test_ofm_sync_models_success_and_offline_handling(tmp_path, monkeypatch) -> None:
    with _make_ofm_client(tmp_path, monkeypatch) as client:
        with respx.mock(assert_all_called=False) as mock:
            mock.get("http://127.0.0.1:18902/v1/models").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "object": "list",
                        "data": [
                            {"id": "kilo/free-coder-1"},
                            {"id": "kilo/free-reasoner-2"},
                        ],
                    },
                )
            )
            sync_res = client.post("/api/lanes/ofm-free/sync-models")
            assert sync_res.status_code == 200
            body = sync_res.json()
            assert body["ok"] is True
            assert body["count"] == 2
            assert "kilo/free-coder-1" in body["models"]

            catalog = client.get("/v1/models").json()
            ids = {m["id"] for m in catalog["data"]}
            assert "kilo/free-coder-1" in ids

        # Offline OFM returns ok=False cleanly without leaking OFM_API_KEY
        with respx.mock(assert_all_called=False) as mock:
            mock.get("http://127.0.0.1:18902/v1/models").mock(
                side_effect=httpx.ConnectError("connection refused")
            )
            err_res = client.post("/api/lanes/ofm-free/sync-models")
            assert err_res.status_code == 200
            assert err_res.json()["ok"] is False
            assert "ofm_secret_forward_key_123" not in err_res.text


def test_ofm_routing_bearer_header_429_failover_and_privacy_mode(tmp_path, monkeypatch) -> None:
    with _make_ofm_client(tmp_path, monkeypatch) as client:
        captured_headers: list[dict[str, str]] = []
        captured_payloads: list[dict] = []

        # 1. Sync models on ofm-free so model-specific selection can match
        with respx.mock(assert_all_called=False) as mock:
            mock.get("http://127.0.0.1:18902/v1/models").mock(
                return_value=httpx.Response(200, json={"data": [{"id": "kilo-specific-model"}]})
            )
            client.post("/api/lanes/ofm-free/sync-models")

        # 2. Route to ofm-free with Bearer token & verify X-AnythingRouter-Free-Pool: true
        with respx.mock(assert_all_called=False) as mock:
            def ofm_handler(request: httpx.Request) -> httpx.Response:
                captured_headers.append(dict(request.headers))
                captured_payloads.append(json.loads(request.content))
                return httpx.Response(
                    200,
                    json={
                        "id": "cmpl-ofm",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "ok"}}
                        ],
                    },
                )

            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(side_effect=ofm_handler)

            r_ok = client.post(
                "/v1/chat/completions",
                json={
                    "model": "kilo-specific-model",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
            assert r_ok.status_code == 200
            assert r_ok.headers["X-AnythingRouter-Lane"] == "ofm-free"
            assert r_ok.headers["X-AnythingRouter-Free-Pool"] == "true"
            assert captured_headers[0]["authorization"] == "Bearer ofm_secret_forward_key_123"
            assert captured_payloads[0]["model"] == "kilo-specific-model"

        # 3. 429 from ofm-free fails over to ollama-local & returns Free-Pool: false
        with respx.mock(assert_all_called=False) as mock:
            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(
                return_value=httpx.Response(429, json={"error": "rate limit"})
            )
            mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": "cmpl-local",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "local"}}
                        ],
                    },
                )
            )
            r_failover = client.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": "failover"}]},
            )
            assert r_failover.status_code == 200
            assert r_failover.headers["X-AnythingRouter-Lane"] == "ollama-local"
            assert r_failover.headers["X-AnythingRouter-Free-Pool"] == "false"

        # Reset ofm-free breaker, enable Privacy Mode -> must skip ofm-free completely
        client.post("/api/lanes/ofm-free/reset-breaker")
        client.put("/api/privacy-mode", json={"enabled": True})
        with respx.mock(assert_all_called=False) as mock:
            ofm_route = mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(
                return_value=httpx.Response(200, json={"id": "should-not-hit"})
            )
            mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": "cmpl-private",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "private"}}
                        ],
                    },
                )
            )
            r_priv = client.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": "secret"}]},
            )
            assert r_priv.status_code == 200
            assert r_priv.headers["X-AnythingRouter-Lane"] == "ollama-local"
            assert r_priv.headers["X-AnythingRouter-Free-Pool"] == "false"
            assert ofm_route.call_count == 0


def test_ofm_api_key_never_exposed_in_status_or_settings(tmp_path, monkeypatch) -> None:
    secret = "ofm_secret_forward_key_123"
    with _make_ofm_client(tmp_path, monkeypatch, ofm_key=secret) as client:
        with respx.mock(assert_all_called=False) as mock:
            mock.get("http://127.0.0.1:18902/health").mock(
                return_value=httpx.Response(200, json={"ok": True})
            )
            status_resp = client.get("/api/ofm/status")
            assert status_resp.status_code == 200
            assert status_resp.json()["api_key_configured"] is True
            assert status_resp.json()["reachable"] is True
            assert secret not in status_resp.text

        settings_resp = client.get("/api/settings")
        assert settings_resp.status_code == 200
        assert settings_resp.json()["secrets"]["OFM_API_KEY"]["configured"] is True
        assert secret not in settings_resp.text
