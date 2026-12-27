"""Offline tests for Rule-Based Model Router (ALL/ANY, intent mock, Privacy Mode) & Memories."""

from __future__ import annotations

import httpx
import respx

from backend.memories import build_memory_system_block


def test_router_all_any_conditions_privacy_override_and_intent_mock(test_client) -> None:
    router = test_client.post(
        "/api/routers",
        json={"name": "Smart Router", "sticky_thread": True, "classifier_lane_id": "ollama-local"},
    ).json()
    rid = router["id"]

    # Rule 1: ALL (keyword 'python' AND token_count > 100) -> ollama-local
    test_client.post(
        f"/api/routers/{rid}/rules",
        json={
            "name": "Heavy Python",
            "priority": 1,
            "match_mode": "ALL",
            "conditions": [
                {"type": "keyword", "op": "contains", "value": "python"},
                {"type": "token_count", "op": "gt", "value": 100},
            ],
            "target_lane_id": "ollama-local",
            "target_model_id": "llama3.2:latest",
        },
    )

    # Rule 2: ANY (has_image_attachment OR time_of_day) -> ofm-free (blocked in privacy mode)
    test_client.post(
        f"/api/routers/{rid}/rules",
        json={
            "name": "Vision Free Pool",
            "priority": 2,
            "match_mode": "ANY",
            "conditions": [
                {"type": "has_image_attachment", "value": True},
                {"type": "time_of_day", "value": "09:00-17:00"},
            ],
            "target_lane_id": "ofm-free",
            "target_model_id": "auto",
        },
    )

    sim_hit = test_client.post(
        f"/api/routers/{rid}/simulate",
        json={"prompt": "Write python code", "estimated_tokens": 250, "now_hhmm": "20:00"},
    ).json()
    assert sim_hit["matched"] is True
    assert sim_hit["target_lane_id"] == "ollama-local"

    # Privacy mode skips ofm-free rule
    sim_priv = test_client.post(
        f"/api/routers/{rid}/simulate",
        json={"prompt": "Inspect image", "has_image_attachment": True, "privacy_mode": True},
    ).json()
    assert sim_priv["matched"] is False

    # LLM Intent rule
    test_client.post(
        f"/api/routers/{rid}/rules",
        json={
            "name": "Intent Billing",
            "priority": 3,
            "match_mode": "ALL",
            "conditions": [],
            "intent_prompt": "User is asking about billing or invoices",
            "target_lane_id": "ollama-local",
            "target_model_id": "llama3.2:latest",
        },
    )
    with respx.mock(assert_all_called=False) as mock:
        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={"choices": [{"message": {"content": "YES"}}]},
            )
        )
        sim_intent = test_client.post(
            f"/api/routers/{rid}/simulate",
            json={"prompt": "Where is my invoice?", "now_hhmm": "22:00"},
        ).json()
        assert sim_intent["matched"] is True


def test_memories_global_and_workspace_budget_injection(test_client) -> None:
    test_client.post("/api/memories", json={"content": "Always answer in concise bullets."})
    test_client.post(
        "/api/memories",
        json={"content": "This project uses FastAPI and SQLite.", "workspace_id": "default"},
    )
    db = test_client.app.state.services["db"]
    block = build_memory_system_block(db, workspace_id="default", max_chars=500)
    assert "[Global]" in block
    assert "[Workspace]" in block
