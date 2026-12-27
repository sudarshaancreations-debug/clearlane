"""Workspace management, thread forking, ratings, document pinning, and prompt templates."""

from __future__ import annotations

import re
import uuid
from typing import Any

from backend.db import Database, utc_now_iso


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return slug or f"ws-{uuid.uuid4().hex[:6]}"


def list_workspaces(db: Database) -> list[dict[str, Any]]:
    return db.query_all("SELECT * FROM workspaces ORDER BY created_at ASC")


def create_workspace(
    db: Database,
    *,
    name: str,
    slug: str | None = None,
    system_prompt: str = "",
    chat_mode: str = "chat",
    rag_top_k: int = 4,
    rag_min_score: float = 0.0,
    router_id: str | None = None,
) -> dict[str, Any]:
    ws_id = str(uuid.uuid4())
    ws_slug = _slugify(slug or name)
    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO workspaces (
            id, slug, name, system_prompt, rag_top_k, rag_min_score,
            chat_mode, router_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ws_id,
            ws_slug,
            name.strip() or ws_slug,
            system_prompt,
            rag_top_k,
            rag_min_score,
            chat_mode if chat_mode in ("chat", "query", "agent") else "chat",
            router_id,
            now,
            now,
        ),
    )
    return db.query_one("SELECT * FROM workspaces WHERE id = ?", (ws_id,)) or {}


def fork_thread(
    db: Database,
    *,
    session_id: str,
    up_to_message_id: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Fork a chat_session up to a chosen message, copying prior history into a new thread."""
    src = db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
    if not src:
        raise KeyError(f"Session '{session_id}' not found")

    msgs = db.query_all(
        "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC",
        (session_id,),
    )
    copied: list[dict[str, Any]] = []
    for m in msgs:
        copied.append(m)
        if up_to_message_id and m["id"] == up_to_message_id:
            break

    new_sid = str(uuid.uuid4())
    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO chat_sessions (
            id, title, workspace_id, selected_model, selected_lane, mascot_id,
            reasoning_effort, max_tokens, privacy_mode, is_forked_from,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_sid,
            title or f"{src['title']} (Fork)",
            src.get("workspace_id", "default"),
            src["selected_model"],
            src["selected_lane"],
            src["mascot_id"],
            src["reasoning_effort"],
            src["max_tokens"],
            src["privacy_mode"],
            session_id,
            now,
            now,
        ),
    )
    for m in copied:
        db.execute(
            """
            INSERT INTO chat_messages (
                id, session_id, parent_message_id, role, content, model_used,
                lane_used, is_free_pool, effort_status, prompt_tokens,
                completion_tokens, finish_reason, rating, citations_json,
                attachments_json, tool_trace_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                new_sid,
                m.get("parent_message_id"),
                m["role"],
                m["content"],
                m.get("model_used"),
                m.get("lane_used"),
                m.get("is_free_pool", 0),
                m.get("effort_status"),
                m.get("prompt_tokens"),
                m.get("completion_tokens"),
                m.get("finish_reason"),
                m.get("rating", 0),
                m.get("citations_json", "[]"),
                m.get("attachments_json", "[]"),
                m.get("tool_trace_json", "[]"),
                m.get("status", "ok"),
                m["created_at"],
            ),
        )
    return db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (new_sid,)) or {}


def rate_message(db: Database, message_id: str, rating: int) -> dict[str, Any]:
    if rating not in (-1, 0, 1):
        raise ValueError("rating must be -1, 0, or 1")
    updated = db.execute(
        "UPDATE chat_messages SET rating = ? WHERE id = ?",
        (rating, message_id),
    )
    if updated == 0:
        raise KeyError(f"Message '{message_id}' not found")
    return db.query_one("SELECT * FROM chat_messages WHERE id = ?", (message_id,)) or {}
