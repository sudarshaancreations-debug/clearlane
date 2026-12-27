"""Offline tests for RBAC escalation guard, Scoped API keys, Embeds, Backup, Telegram, Arena."""

from __future__ import annotations

import io
import zipfile

import httpx
import respx

from backend.ollama_manager import ram_fit_hint_16gb
from backend.security_auth import create_role_with_escalation_check, verify_scoped_api_key


def test_rbac_privilege_escalation_blocked_and_scoped_api_keys(test_client) -> None:
    db = test_client.app.state.services["db"]
    # Actor with limited permissions cannot create a role with users.manage
    try:
        create_role_with_escalation_check(
            db,
            name="Escalated",
            permissions=["chats.view_all", "users.manage"],
            actor_permissions={"chats.view_all"},
        )
        raise AssertionError("Expected PermissionError")
    except PermissionError:
        pass

    # Scoped API key shown once, stored as SHA-256 hash, enforces scope & workspace
    key_res = test_client.post(
        "/api/api-keys",
        json={
            "name": "Docs Reader",
            "scopes": ["chat"],
            "workspace_allowlist": ["default"],
        },
    )
    assert key_res.status_code == 201
    raw_key = key_res.json()["key"]

    ok_res = test_client.get(
        "/api/scoped-check?required_scope=chat&workspace_slug=default",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert ok_res.status_code == 200

    wrong_scope = test_client.get(
        "/api/scoped-check?required_scope=users",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert wrong_scope.status_code == 403

    wrong_ws = test_client.get(
        "/api/scoped-check?required_scope=chat&workspace_slug=private-ws",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert wrong_ws.status_code == 403
    assert verify_scoped_api_key(db, raw_key, required_scope="chat") is not None


def test_secret_free_backup_and_telegram_allowlist_and_embed_origin(test_client) -> None:
    # Create an API key (must NOT appear in backup zip)
    key_res = test_client.post(
        "/api/api-keys",
        json={"name": "Secret Key", "scopes": ["chat"]},
    ).json()
    raw_key = key_res["key"]

    zip_res = test_client.get("/api/backup/export")
    assert zip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
        data_text = zf.read("clearlane_backup.json").decode("utf-8")
        assert raw_key not in data_text
        assert "api_keys" not in data_text
        assert "users" not in data_text

    # Re-import backup succeeds
    imp_res = test_client.post(
        "/api/backup/import",
        files={"file": ("backup.zip", zip_res.content, "application/zip")},
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["ok"] is True

    # Embed origin check
    em = test_client.post(
        "/api/embeds",
        json={"title": "Widget", "allowed_origins": ["http://127.0.0.1:18900"]},
    ).json()
    bad_origin = test_client.post(
        f"/api/embeds/{em['id']}/chat",
        json={"message": "hi"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403

    # Telegram bridge disabled by default -> ignores unauthorized update
    tg = test_client.post(
        "/api/telegram/webhook",
        json={"message": {"chat": {"id": 999999}, "text": "hello"}},
    )
    assert tg.status_code == 200
    assert tg.json()["ignored"] is True


def test_ollama_ram_fit_and_arena_run_vote(test_client) -> None:
    assert "Comfortably" in ram_fit_hint_16gb(4 * 1024**3)
    assert "Tight" in ram_fit_hint_16gb(8 * 1024**3)
    assert "swaps" in ram_fit_hint_16gb(14 * 1024**3)

    with respx.mock(assert_all_called=False) as mock:
        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Arena reply"}}]},
            )
        )
        arena_res = test_client.post(
            "/api/arena/run",
            json={
                "prompt": "Compare",
                "model_a": "llama3.2:latest",
                "lane_a": "ollama-local",
                "model_b": "llama3.2:latest",
                "lane_b": "ollama-local",
            },
        )
        assert arena_res.status_code == 200
        assert arena_res.json()["a"]["ok"] is True

        vote = test_client.post(
            "/api/arena/vote",
            json={
                "prompt": "Compare",
                "model_a": "llama3.2:latest",
                "lane_a": "ollama-local",
                "model_b": "llama3.2:latest",
                "lane_b": "ollama-local",
                "winner": "a",
            },
        )
        assert vote.status_code == 201
