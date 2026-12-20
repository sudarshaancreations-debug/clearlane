"""Offline tests for multi-lane routing, failover, circuit breaker, SSE, and reasoning effort."""

from __future__ import annotations

import json

import httpx
import respx

from backend.reasoning import adapt_payload_for_lane


def _configure_two_lanes(client) -> None:
    # Disable default lanes, add two deterministic test lanes
    lanes = client.get("/api/lanes").json()
    for lane in lanes:
        client.delete(f"/api/lanes/{lane['id']}")

    client.post(
        "/api/lanes",
        json={
            "id": "primary-ollama",
            "name": "Primary Ollama",
            "priority": 1,
            "enabled": True,
            "provider_type": "ollama_think",
            "base_url": "http://127.0.0.1:11434/v1",
            "model_id": "llama3.2:latest",
            "timeout_seconds": 5.0,
            "cooldown_seconds": 30,
        },
    )
    client.post(
        "/api/lanes",
        json={
            "id": "secondary-openai",
            "name": "Secondary OpenAI",
            "priority": 2,
            "enabled": True,
            "provider_type": "openai_reasoning",
            "base_url": "http://127.0.0.1:19999/v1",
            "model_id": "o4-mini",
            "supports_reasoning_effort": True,
            "timeout_seconds": 5.0,
            "cooldown_seconds": 30,
        },
    )


def test_primary_lane_success_and_reasoning_headers(make_test_app) -> None:
    captured_payloads: list[dict] = []

    with respx.mock(assert_all_called=False) as mock:
        def handler(request: httpx.Request) -> httpx.Response:
            captured_payloads.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                },
            )

        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(side_effect=handler)

        client = make_test_app()
        _configure_two_lanes(client)

        resp = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            headers={"X-Reasoning-Effort": "high"},
        )
        assert resp.status_code == 200
        assert resp.headers["X-AnythingRouter-Lane"] == "primary-ollama"
        assert resp.headers["X-AnythingRouter-Effort"] == "high"
        assert resp.headers["X-AnythingRouter-Effort-Status"] == "applied"
        assert captured_payloads[0]["think"] is True
        assert "reasoning_effort" not in captured_payloads[0]


def test_failover_on_429_and_circuit_breaker_cooldown_and_reset(make_test_app) -> None:
    with respx.mock(assert_all_called=False) as mock:
        primary_route = mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(429, json={"error": "rate_limited"})
        )
        secondary_payloads: list[dict] = []

        def secondary_handler(request: httpx.Request) -> httpx.Response:
            secondary_payloads.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-2",
                    "object": "chat.completion",
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "from-secondary"}}
                    ],
                },
            )

        mock.post("http://127.0.0.1:19999/v1/chat/completions").mock(side_effect=secondary_handler)

        client = make_test_app(circuit_failure_threshold=2, default_circuit_cooldown_seconds=60)
        _configure_two_lanes(client)

        # Request 1: primary returns 429 (failure 1), fails over to secondary
        r1 = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "reasoning_effort": "low",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        assert r1.status_code == 200
        assert r1.headers["X-AnythingRouter-Lane"] == "secondary-openai"
        assert secondary_payloads[0]["reasoning_effort"] == "low"

        # Request 2: primary returns 429 (failure 2 -> trips circuit breaker open)
        r2 = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hello again"}]},
        )
        assert r2.status_code == 200
        assert r2.headers["X-AnythingRouter-Lane"] == "secondary-openai"
        assert primary_route.call_count == 2

        # Request 3: primary circuit is OPEN, so primary must be skipped (call_count stays 2)
        r3 = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "skip primary"}]},
        )
        assert r3.status_code == 200
        assert primary_route.call_count == 2

        lanes = {lane["id"]: lane for lane in client.get("/api/lanes").json()}
        assert lanes["primary-ollama"]["circuit_state"] == "open"

        # Reset breaker and verify state returns to closed
        reset_resp = client.post("/api/lanes/primary-ollama/reset-breaker")
        assert reset_resp.status_code == 200
        assert reset_resp.json()["circuit_state"] == "closed"
        assert reset_resp.json()["failure_count"] == 0


def test_sse_streaming_failover_before_first_byte(make_test_app) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(503, json={"error": "unavailable"})
        )
        sse_body = (
            b'data: {"id":"1","choices":[{"delta":{"content":"hello "}}]}\n\n'
            b'data: {"id":"1","choices":[{"delta":{"content":"world"}}]}\n\n'
            b"data: [DONE]\n\n"
        )
        mock.post("http://127.0.0.1:19999/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                content=sse_body,
                headers={"Content-Type": "text/event-stream"},
            )
        )

        client = make_test_app()
        _configure_two_lanes(client)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "stream": True,
                "messages": [{"role": "user", "content": "stream please"}],
            },
        )
        assert resp.status_code == 200
        assert resp.headers["X-AnythingRouter-Lane"] == "secondary-openai"
        assert b"hello " in resp.content
        assert b"[DONE]" in resp.content


def test_mid_stream_error_fails_cleanly_without_stitching(make_test_app) -> None:
    class _MidStreamDropStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"id":"1","choices":[{"delta":{"content":"partial "}}]}\n\n'
            raise httpx.ReadTimeout("upstream mid-stream timeout")

    with respx.mock(assert_all_called=False) as mock:
        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                stream=_MidStreamDropStream(),
                headers={"Content-Type": "text/event-stream"},
            )
        )
        secondary_route = mock.post("http://127.0.0.1:19999/v1/chat/completions").mock(
            return_value=httpx.Response(200, content=b"data: should_not_stitch\n\n")
        )

        client = make_test_app()
        _configure_two_lanes(client)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "stream": True,
                "messages": [{"role": "user", "content": "drop mid-stream"}],
            },
        )
        assert resp.status_code == 200
        assert resp.headers["X-AnythingRouter-Lane"] == "primary-ollama"
        assert b"partial " in resp.content
        assert b"stream_interrupted" in resp.content
        assert b"should_not_stitch" not in resp.content
        assert secondary_route.call_count == 0


def test_reasoning_effort_provider_mapping_and_statuses() -> None:
    base_payload = {"model": "auto", "reasoning_effort": "high", "messages": []}

    openai_lane = {"model_id": "o4-mini", "provider_type": "openai_reasoning"}
    adapted_openai, st_openai = adapt_payload_for_lane(base_payload, openai_lane, "high")
    assert adapted_openai["reasoning_effort"] == "high"
    assert st_openai == "applied"

    ollama_lane = {"model_id": "llama3.2", "provider_type": "ollama_think"}
    adapted_ollama_low, st_ollama = adapt_payload_for_lane(base_payload, ollama_lane, "low")
    assert adapted_ollama_low["think"] is False
    assert "reasoning_effort" not in adapted_ollama_low
    assert st_ollama == "applied"

    generic_no_opt = {
        "model_id": "mixtral",
        "provider_type": "generic_openai",
        "supports_reasoning_effort": 0,
    }
    adapted_stripped, st_stripped = adapt_payload_for_lane(
        base_payload, generic_no_opt, "medium", explicit_request=True
    )
    assert "reasoning_effort" not in adapted_stripped
    assert st_stripped == "stripped"

    implicit_payload = {"model": "auto", "messages": []}
    adapted_unsupp, st_unsupp = adapt_payload_for_lane(
        implicit_payload, generic_no_opt, "medium", explicit_request=False
    )
    assert "reasoning_effort" not in adapted_unsupp
    assert st_unsupp == "unsupported"

    generic_opt_in = {
        "model_id": "deepseek-r1",
        "provider_type": "generic_openai",
        "supports_reasoning_effort": 1,
    }
    adapted_opt_in, st_opt_in = adapt_payload_for_lane(base_payload, generic_opt_in, "medium")
    assert adapted_opt_in["reasoning_effort"] == "medium"
    assert st_opt_in == "applied"
