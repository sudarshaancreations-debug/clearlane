"""Offline tests for /chat chatbot, capability tiers, same-power recommender, and OFM wire rules."""

from __future__ import annotations

import json

import httpx
import respx
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


def _make_chat_client(
    tmp_path,
    monkeypatch,
    ofm_key: str = "ofm_secret_chat_key_789",
) -> TestClient:
    monkeypatch.setenv("OFM_API_KEY", ofm_key)
    cfg = Settings(
        host="127.0.0.1",
        port=18900,
        db_path=tmp_path / "chat_test.db",
        ofm_base_url="http://127.0.0.1:18902/v1",
        ofm_api_key=ofm_key,
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=cfg, enable_background_services=False)
    return TestClient(app)


def _seed_synced_ofm_models(client: TestClient) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://127.0.0.1:18902/v1/models").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "deepseek-v4.1-flash"},
                        {"id": "kimi-k3.1-pro"},
                        {"id": "glm-5.3"},
                    ]
                },
            )
        )
        res = client.post("/api/lanes/ofm-free/sync-models")
        assert res.status_code == 200
        assert res.json()["ok"] is True


def test_chat_models_and_same_power_recommender(tmp_path, monkeypatch) -> None:
    with _make_chat_client(tmp_path, monkeypatch) as client:
        _seed_synced_ofm_models(client)

        models_res = client.get("/api/chat/models")
        assert models_res.status_code == 200
        items = models_res.json()
        by_id = {m["model_id"]: m for m in items}
        assert by_id["deepseek-v4.1-flash"]["tier"] == 1
        assert by_id["deepseek-v4.1-flash"]["is_public_free_pool"] is True
        assert by_id["llama3.2:latest"]["tier"] == 3
        assert by_id["llama3.2:latest"]["is_public_free_pool"] is False

        # Tier 1 limit -> recommends Tier 1 kimi-k3.1-pro first with ~Same Power
        rec_res = client.post(
            "/api/chat/recommend-alternatives",
            json={
                "current_model": "deepseek-v4.1-flash",
                "current_lane": "ofm-free",
                "reason": "rate_limit",
                "privacy_mode": False,
            },
        )
        assert rec_res.status_code == 200
        recs = rec_res.json()
        assert len(recs) >= 2
        assert recs[0]["model_id"] == "kimi-k3.1-pro"
        assert recs[0]["match_label"] == "~Same Power"

        # Privacy mode excludes all is_public_free_pool models
        priv_res = client.post(
            "/api/chat/recommend-alternatives",
            json={
                "current_model": "deepseek-v4.1-flash",
                "current_lane": "ofm-free",
                "reason": "rate_limit",
                "privacy_mode": True,
            },
        )
        assert priv_res.status_code == 200
        priv_recs = priv_res.json()
        assert all(not r["is_public_free_pool"] for r in priv_recs)
        assert any(r["model_id"] == "llama3.2:latest" for r in priv_recs)


def test_ofm_wire_normalization_and_session_header(tmp_path, monkeypatch) -> None:
    with _make_chat_client(tmp_path, monkeypatch) as client:
        captured_headers: list[dict[str, str]] = []
        captured_bodies: list[dict] = []

        with respx.mock(assert_all_called=False) as mock:

            def handler(request: httpx.Request) -> httpx.Response:
                captured_headers.append(dict(request.headers))
                captured_bodies.append(json.loads(request.content))
                return httpx.Response(
                    200,
                    json={
                        "id": "cmpl-wire",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "ok"}}
                        ],
                    },
                )

            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(side_effect=handler)

            res = client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "session_id": "sess-abc-123",
                    "max_completion_tokens": 512,
                    "messages": [
                        {"role": "developer", "content": "Be concise"},
                        {"role": "user", "content": "Hi"},
                    ],
                },
            )
            assert res.status_code == 200
            assert captured_headers[0]["x-session-id"] == "sess-abc-123"
            assert captured_bodies[0]["messages"][0]["role"] == "system"
            assert captured_bodies[0]["max_tokens"] == 512
            assert "max_completion_tokens" not in captured_bodies[0]


def test_chat_strict_limit_events_compact_and_mascot_persistence(tmp_path, monkeypatch) -> None:
    with _make_chat_client(tmp_path, monkeypatch) as client:
        _seed_synced_ofm_models(client)

        # Unknown mascot rejected
        bad_sess = client.post("/api/chat/sessions", json={"mascot_id": "robo-9000"})
        assert bad_sess.status_code == 400

        # Valid session defaults to Orin (owl) and persists mascot updates
        sess = client.post(
            "/api/chat/sessions",
            json={
                "title": "Tier 1 Chat",
                "selected_model": "deepseek-v4.1-flash",
                "selected_lane": "ofm-free",
            },
        ).json()
        assert sess["mascot_id"] == "orin"
        sid = sess["id"]

        patched = client.patch(f"/api/chat/sessions/{sid}", json={"mascot_id": "pip"}).json()
        assert patched["mascot_id"] == "pip"

        # 1. HTTP 429 -> structured limit_reached event (no silent downgrade)
        with respx.mock(assert_all_called=False) as mock:
            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(
                return_value=httpx.Response(429, json={"error": "rate limit"})
            )
            r_429 = client.post(
                f"/api/chat/sessions/{sid}/send",
                json={"content": "Hello", "action": "normal"},
            )
            assert r_429.status_code == 200
            assert "limit_reached" in r_429.text
            assert "rate_limit" in r_429.text
            assert "kimi-k3.1-pro" in r_429.text
            assert "ofm_secret_chat_key_789" not in r_429.text

        # Reset breaker, test context_overflow + compact_and_send
        client.post("/api/lanes/ofm-free/reset-breaker")
        with respx.mock(assert_all_called=False) as mock:
            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(
                return_value=httpx.Response(
                    400,
                    json={"error": {"message": "context_length_exceeded: prompt too long"}},
                )
            )
            r_ctx = client.post(
                f"/api/chat/sessions/{sid}/send",
                json={"content": "Too long", "action": "normal"},
            )
            assert "context_overflow" in r_ctx.text

        # Test finish_reason == "length" -> output_length limit_reached
        with respx.mock(assert_all_called=False) as mock:
            sse_len = (
                b'data: {"choices":[{"delta":{"content":"partial output"},'
                b'"finish_reason":null}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
                b"data: [DONE]\n\n"
            )
            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(
                return_value=httpx.Response(
                    200,
                    content=sse_len,
                    headers={"Content-Type": "text/event-stream"},
                )
            )
            r_len = client.post(
                f"/api/chat/sessions/{sid}/send",
                json={"content": "Long answer", "action": "normal"},
            )
            assert "output_length" in r_len.text

        # Switch to kimi-k3.1-pro and test compact_and_send
        sw = client.post(
            f"/api/chat/sessions/{sid}/switch-model",
            json={"model_id": "kimi-k3.1-pro", "lane_id": "ofm-free"},
        )
        assert sw.status_code == 200
        assert sw.json()["selected_model"] == "kimi-k3.1-pro"

        captured_compact: list[dict] = []
        with respx.mock(assert_all_called=False) as mock:

            def ok_handler(request: httpx.Request) -> httpx.Response:
                captured_compact.append(json.loads(request.content))
                return httpx.Response(
                    200,
                    content=(
                        b'data: {"choices":[{"delta":{"content":"Compacted OK"},'
                        b'"finish_reason":"stop"}]}\n\n'
                        b"data: [DONE]\n\n"
                    ),
                    headers={"Content-Type": "text/event-stream"},
                )

            mock.post("http://127.0.0.1:18902/v1/chat/completions").mock(side_effect=ok_handler)
            r_cmp = client.post(
                f"/api/chat/sessions/{sid}/send",
                json={"content": "", "action": "compact_and_send"},
            )
            assert r_cmp.status_code == 200
            assert "Compacted OK" in r_cmp.text
            assert len(captured_compact[0]["messages"]) <= 5
