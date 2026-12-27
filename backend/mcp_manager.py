"""MCP Client Manager (lazy official mcp SDK) with stdio allowlist & paginated tools."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from backend.db import Database, utc_now_iso

ALLOWED_STDIO_COMMANDS = {
    "npx",
    "node",
    "python",
    "python3",
    "uv",
    "uvx",
    "docker",
}


def validate_stdio_command(command: str | None, args: list[str]) -> tuple[bool, str | None]:
    """Validate stdio MCP command against safe allowlist (no shell interpolation)."""
    if not command or not command.strip():
        return False, "Missing stdio command"
    exe = Path(command.strip()).name.lower()
    if any(ch in command for ch in (";", "|", "&", "`", "$", ">", "<")):
        return False, "Shell metacharacters are forbidden in MCP stdio command"
    for arg in args:
        if any(ch in str(arg) for ch in (";", "|", "&", "`")):
            return False, "Shell metacharacters are forbidden in MCP stdio args"
    if exe not in ALLOWED_STDIO_COMMANDS:
        return (
            False,
            f"Command '{exe}' is not in the default allowlist {sorted(ALLOWED_STDIO_COMMANDS)}",
        )
    return True, None


class McpManager:
    """Manages MCP server configs, lifecycle, tool pagination, and enable/disable toggles."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def mcp_sdk_available(self) -> bool:
        try:
            import mcp  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def list_servers(self) -> list[dict[str, Any]]:
        rows = self.db.query_all("SELECT * FROM mcp_servers ORDER BY created_at ASC")
        for r in rows:
            r["args"] = json.loads(r.get("args_json") or "[]")
            r["disabled_tools"] = json.loads(r.get("disabled_tools_json") or "[]")
            r["tools"] = json.loads(r.get("tools_cache_json") or "[]")
        return rows

    def add_server(
        self,
        *,
        name: str,
        transport: str,
        command: str | None = None,
        args: list[str] | None = None,
        url: str | None = None,
        timeout_s: int = 60,
        forward_identity: bool = False,
    ) -> dict[str, Any]:
        if transport not in ("stdio", "sse", "streamable_http"):
            raise ValueError("transport must be stdio, sse, or streamable_http")
        arg_list = args or []
        warning = None
        if transport == "stdio":
            ok, warn = validate_stdio_command(command, arg_list)
            if not ok and warn and "forbidden" in warn:
                raise ValueError(warn)
            if not ok:
                warning = warn

        sid = str(uuid.uuid4())
        now = utc_now_iso()
        self.db.execute(
            """
            INSERT INTO mcp_servers (
                id, name, transport, command, args_json, url, timeout_s,
                forward_identity, enabled, status, last_error, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'stopped', ?, ?, ?)
            """,
            (
                sid,
                name.strip(),
                transport,
                command,
                json.dumps(arg_list),
                url,
                max(5, min(int(timeout_s), 300)),
                1 if forward_identity else 0,
                warning,
                now,
                now,
            ),
        )
        return self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (sid,)) or {}

    def delete_server(self, server_id: str) -> bool:
        return self.db.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,)) > 0

    def stop_server(self, server_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        self.db.execute(
            "UPDATE mcp_servers SET status = 'stopped', updated_at = ? WHERE id = ?",
            (now, server_id),
        )
        return self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)) or {}

    def toggle_tool(self, server_id: str, tool_name: str, enabled: bool) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,))
        if not row:
            raise KeyError(f"MCP server '{server_id}' not found")
        disabled = set(json.loads(row.get("disabled_tools_json") or "[]"))
        if enabled:
            disabled.discard(tool_name)
        else:
            disabled.add(tool_name)
        self.db.execute(
            "UPDATE mcp_servers SET disabled_tools_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(sorted(disabled)), utc_now_iso(), server_id),
        )
        return self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)) or {}

    def list_tools_paginated(
        self,
        server_id: str,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,))
        if not row:
            raise KeyError(f"MCP server '{server_id}' not found")
        tools = json.loads(row.get("tools_cache_json") or "[]")
        disabled = set(json.loads(row.get("disabled_tools_json") or "[]"))
        start = max(0, (page - 1) * page_size)
        slice_items = tools[start : start + page_size]
        for t in slice_items:
            if isinstance(t, dict):
                t["enabled"] = t.get("name") not in disabled
        return {
            "server_id": server_id,
            "page": page,
            "page_size": page_size,
            "total": len(tools),
            "tools": slice_items,
        }

    async def reload_server(self, server_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,))
        if not row:
            raise KeyError(f"MCP server '{server_id}' not found")
        now = utc_now_iso()

        if not self.mcp_sdk_available():
            self.db.execute(
                """
                UPDATE mcp_servers SET status = 'error', last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                ("mcp SDK not installed (pip install -e '.[mcp]')", now, server_id),
            )
            return self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)) or {}

        try:
            from mcp import ClientSession, StdioServerParameters  # type: ignore[import-not-found]
            from mcp.client.sse import sse_client  # type: ignore[import-not-found]
            from mcp.client.stdio import stdio_client  # type: ignore[import-not-found]

            tools_list: list[dict[str, Any]] = []
            if row["transport"] == "stdio" and row.get("command"):
                params = StdioServerParameters(
                    command=row["command"],
                    args=json.loads(row.get("args_json") or "[]"),
                )
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        res = await session.list_tools()
                        tools_list = [
                            {"name": t.name, "description": t.description or ""}
                            for t in getattr(res, "tools", [])
                        ]
            elif row["transport"] == "sse" and row.get("url"):
                async with sse_client(row["url"]) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        res = await session.list_tools()
                        tools_list = [
                            {"name": t.name, "description": t.description or ""}
                            for t in getattr(res, "tools", [])
                        ]

            self.db.execute(
                """
                UPDATE mcp_servers
                SET status = 'connected', last_error = NULL, tools_cache_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(tools_list), now, server_id),
            )
        except Exception as exc:
            self.db.execute(
                """
                UPDATE mcp_servers SET status = 'error', last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (f"{type(exc).__name__}: {exc}"[:300], now, server_id),
            )
        return self.db.query_one("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)) or {}
