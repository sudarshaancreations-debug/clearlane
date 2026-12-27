"""Global & workspace-scoped memories with token-budgeted system prompt injection."""

from __future__ import annotations

import uuid
from typing import Any

from backend.db import Database, utc_now_iso


def list_memories(db: Database, workspace_id: str | None = None) -> list[dict[str, Any]]:
    if workspace_id:
        return db.query_all(
            "SELECT * FROM memories WHERE workspace_id = ? OR workspace_id IS NULL "
            "ORDER BY created_at DESC",
            (workspace_id,),
        )
    return db.query_all("SELECT * FROM memories ORDER BY created_at DESC")


def add_memory(
    db: Database,
    *,
    content: str,
    workspace_id: str | None = None,
    source_message_id: str | None = None,
) -> dict[str, Any]:
    mid = str(uuid.uuid4())
    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO memories (id, workspace_id, content, source_message_id, enabled, created_at)
        VALUES (?, ?, ?, ?, 1, ?)
        """,
        (mid, workspace_id, content.strip(), source_message_id, now),
    )
    return db.query_one("SELECT * FROM memories WHERE id = ?", (mid,)) or {}


def build_memory_system_block(
    db: Database,
    *,
    workspace_id: str | None,
    max_chars: int = 2400,
) -> str:
    """Render enabled global + workspace memories within a strict character budget."""
    rows = db.query_all(
        """
        SELECT workspace_id, content FROM memories
        WHERE enabled = 1 AND (workspace_id IS NULL OR workspace_id = ?)
        ORDER BY workspace_id IS NULL DESC, created_at DESC
        """,
        (workspace_id or "default",),
    )
    lines: list[str] = []
    used = 0
    for r in rows:
        scope = "Global" if r["workspace_id"] is None else "Workspace"
        line = f"- [{scope}] {r['content']}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    if not lines:
        return ""
    return "Active User Memories:\n" + "\n".join(lines)
