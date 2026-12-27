"""Lightweight SQLite WAL database helper and schema initialization."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS lanes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    provider_type TEXT NOT NULL DEFAULT 'generic_openai',
    base_url TEXT NOT NULL,
    model_id TEXT NOT NULL,
    api_key_env_var TEXT,
    supports_reasoning_effort INTEGER NOT NULL DEFAULT 0,
    timeout_seconds REAL NOT NULL DEFAULT 30.0,
    cooldown_seconds INTEGER NOT NULL DEFAULT 30,
    failure_count INTEGER NOT NULL DEFAULT 0,
    circuit_state TEXT NOT NULL DEFAULT 'closed',
    cooldown_until TEXT,
    last_error TEXT,
    last_probe_status TEXT,
    last_probe_latency_ms REAL,
    last_probe_at TEXT,
    is_public_free_pool INTEGER NOT NULL DEFAULT 0,
    last_synced_models_json TEXT NOT NULL DEFAULT '[]',
    last_models_sync_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watched_folders (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    workspace_slug TEXT NOT NULL DEFAULT 'default',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_hashes (
    id TEXT PRIMARY KEY,
    folder_id TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    status TEXT NOT NULL,
    document_location TEXT,
    error_message TEXT,
    last_seen_at TEXT NOT NULL,
    synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_hashes_sha256 ON sync_hashes(sha256);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    interval_seconds INTEGER,
    cron_expr TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    paused INTEGER NOT NULL DEFAULT 0,
    last_run_at TEXT,
    last_status TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_runs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    summary TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_job_runs_job_id ON job_runs(job_id, started_at DESC);

CREATE TABLE IF NOT EXISTS webhook_dlq (
    id TEXT PRIMARY KEY,
    event_type TEXT,
    status TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    signature_present INTEGER NOT NULL,
    timestamp_header TEXT,
    replay_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_replayed_at TEXT
);

CREATE TABLE IF NOT EXISTS request_logs (
    id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    model_requested TEXT NOT NULL,
    lane_id TEXT,
    lane_name TEXT,
    fallback_chain TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    reasoning_effort TEXT NOT NULL,
    effort_status TEXT NOT NULL DEFAULT 'applied',
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    stream INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT,
    workspace_id TEXT,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0
);

CREATE INDEX IF NOT EXISTS idx_request_logs_ts ON request_logs(timestamp DESC);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    selected_model TEXT NOT NULL,
    selected_lane TEXT NOT NULL,
    mascot_id TEXT NOT NULL DEFAULT 'orin',
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    max_tokens INTEGER NOT NULL DEFAULT 2048,
    privacy_mode INTEGER NOT NULL DEFAULT 0,
    is_forked_from TEXT,
    sticky_lane_id TEXT,
    sticky_model_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_ws ON chat_sessions(workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    parent_message_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    model_used TEXT,
    lane_used TEXT,
    is_free_pool INTEGER NOT NULL DEFAULT 0,
    effort_status TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    finish_reason TEXT,
    rating INTEGER NOT NULL DEFAULT 0,
    citations_json TEXT NOT NULL DEFAULT '[]',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, created_at ASC);

CREATE TABLE IF NOT EXISTS arena_votes (
    id TEXT PRIMARY KEY,
    prompt TEXT NOT NULL,
    model_a TEXT NOT NULL,
    lane_a TEXT NOT NULL,
    model_b TEXT NOT NULL,
    lane_b TEXT NOT NULL,
    winner TEXT NOT NULL,
    latency_a_ms REAL,
    latency_b_ms REAL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    system_prompt TEXT NOT NULL DEFAULT '',
    temperature REAL NOT NULL DEFAULT 0.7,
    top_p REAL NOT NULL DEFAULT 1.0,
    rag_top_k INTEGER NOT NULL DEFAULT 4,
    rag_min_score REAL NOT NULL DEFAULT 0.0,
    chat_mode TEXT NOT NULL DEFAULT 'chat',
    router_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_documents (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    doc_key TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_path_or_url TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    encoding TEXT DEFAULT 'utf-8',
    embed_status TEXT NOT NULL DEFAULT 'indexed',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ws_docs_ws ON workspace_documents(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rag_chunks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    doc_key TEXT NOT NULL,
    filename TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    embedding_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_ws ON rag_chunks(workspace_id, doc_id);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    workspace_id TEXT,
    content TEXT NOT NULL,
    source_message_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_templates (
    id TEXT PRIMARY KEY,
    command TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    template TEXT NOT NULL,
    workspace_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS router_configs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    sticky_thread INTEGER NOT NULL DEFAULT 1,
    classifier_lane_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS router_rules (
    id TEXT PRIMARY KEY,
    router_id TEXT NOT NULL,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    match_mode TEXT NOT NULL DEFAULT 'ALL',
    conditions_json TEXT NOT NULL DEFAULT '[]',
    intent_prompt TEXT,
    target_lane_id TEXT NOT NULL,
    target_model_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    transport TEXT NOT NULL,
    command TEXT,
    args_json TEXT NOT NULL DEFAULT '[]',
    url TEXT,
    env_json TEXT NOT NULL DEFAULT '{}',
    timeout_s INTEGER NOT NULL DEFAULT 60,
    forward_identity INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'stopped',
    last_error TEXT,
    disabled_tools_json TEXT NOT NULL DEFAULT '[]',
    tools_cache_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    expose_as_tool INTEGER NOT NULL DEFAULT 0,
    nodes_json TEXT NOT NULL DEFAULT '[]',
    edges_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flow_runs (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL,
    status TEXT NOT NULL,
    input_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    transcript TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    decisions_json TEXT NOT NULL DEFAULT '[]',
    audio_filename TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meeting_action_items (
    id TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL,
    description TEXT NOT NULL,
    due_date TEXT,
    completed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    permissions_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role_id TEXT NOT NULL,
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scopes_json TEXT NOT NULL,
    workspace_allowlist_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);

CREATE TABLE IF NOT EXISTS embeds (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL,
    allowed_origins_json TEXT NOT NULL DEFAULT '["http://127.0.0.1:18900"]',
    threads_enabled INTEGER NOT NULL DEFAULT 1,
    rate_limit_rpm INTEGER NOT NULL DEFAULT 30,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lane_pricing (
    lane_id TEXT PRIMARY KEY,
    input_per_1m REAL NOT NULL DEFAULT 0.0,
    output_per_1m REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL
);
"""


class Database:
    """Thread-safe SQLite WAL database wrapper for Clearlane."""

    def __init__(
        self,
        db_path: Path,
        *,
        ofm_base_url: str = "http://127.0.0.1:18902/v1",
        ofm_enabled: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(SCHEMA_SQL)
            self._ensure_columns()
            self._conn.commit()
        self.seed_defaults(ofm_base_url=ofm_base_url, ofm_enabled=ofm_enabled)

    def _ensure_columns(self) -> None:
        """Backwards-compatible column migrations for existing SQLite databases."""
        lane_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(lanes)").fetchall()
        }
        if "is_public_free_pool" not in lane_cols:
            self._conn.execute(
                "ALTER TABLE lanes ADD COLUMN is_public_free_pool INTEGER NOT NULL DEFAULT 0"
            )
        if "last_synced_models_json" not in lane_cols:
            self._conn.execute(
                "ALTER TABLE lanes ADD COLUMN last_synced_models_json TEXT NOT NULL DEFAULT '[]'"
            )
        if "last_models_sync_at" not in lane_cols:
            self._conn.execute("ALTER TABLE lanes ADD COLUMN last_models_sync_at TEXT")

        job_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for col_def in (
            ("job_type", "TEXT NOT NULL DEFAULT 'system'"),
            ("workspace_id", "TEXT"),
            ("prompt_template", "TEXT"),
            ("model_id", "TEXT"),
            ("lane_id", "TEXT"),
            ("privacy_mode", "INTEGER NOT NULL DEFAULT 0"),
            ("allowed_tools_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col_def[0] not in job_cols:
                self._conn.execute(f"ALTER TABLE jobs ADD COLUMN {col_def[0]} {col_def[1]}")

        jr_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(job_runs)").fetchall()
        }
        for col_def in (
            ("output_text", "TEXT"),
            ("tool_trace_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("export_files_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col_def[0] not in jr_cols:
                self._conn.execute(f"ALTER TABLE job_runs ADD COLUMN {col_def[0]} {col_def[1]}")

        sess_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(chat_sessions)").fetchall()
        }
        for col_def in (
            ("workspace_id", "TEXT NOT NULL DEFAULT 'default'"),
            ("is_forked_from", "TEXT"),
            ("sticky_lane_id", "TEXT"),
            ("sticky_model_id", "TEXT"),
        ):
            if col_def[0] not in sess_cols:
                self._conn.execute(
                    f"ALTER TABLE chat_sessions ADD COLUMN {col_def[0]} {col_def[1]}"
                )

        msg_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(chat_messages)").fetchall()
        }
        for col_def in (
            ("parent_message_id", "TEXT"),
            ("rating", "INTEGER NOT NULL DEFAULT 0"),
            ("citations_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("attachments_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("tool_trace_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col_def[0] not in msg_cols:
                self._conn.execute(
                    f"ALTER TABLE chat_messages ADD COLUMN {col_def[0]} {col_def[1]}"
                )
        sync_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(sync_hashes)").fetchall()
        }
        if "document_location" not in sync_cols:
            self._conn.execute("ALTER TABLE sync_hashes ADD COLUMN document_location TEXT")

        req_cols = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(request_logs)").fetchall()
        }
        if "effort_status" not in req_cols:
            self._conn.execute(
                "ALTER TABLE request_logs ADD COLUMN effort_status TEXT NOT NULL DEFAULT 'applied'"
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(sql, params)
            row = cur.fetchone()
            return dict(row) if row is not None else None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount

    def is_wal_enabled(self) -> bool:
        row = self.query_one("PRAGMA journal_mode;")
        if not row:
            return False
        mode = next(iter(row.values()), "")
        return str(mode).lower() == "wal"

    def db_size_bytes(self) -> int:
        if not self.db_path.exists():
            return 0
        total = self.db_path.stat().st_size
        wal = self.db_path.with_suffix(self.db_path.suffix + "-wal")
        if wal.exists():
            total += wal.stat().st_size
        return total

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def seed_defaults(
        self,
        *,
        ofm_base_url: str = "http://127.0.0.1:18902/v1",
        ofm_enabled: bool = False,
    ) -> None:
        """Seed initial settings, lanes, and scheduler jobs if tables are empty."""
        now = utc_now_iso()
        with self.transaction() as conn:
            default_settings = {
                "reasoning_effort": "medium",
                "sync_paused": "false",
                "gateway_halted": "false",
                "privacy_mode": "false",
                "anythingllm_base_url": "http://127.0.0.1:3001",
                "anythingllm_workspace_slug": "default",
            }
            for key, val in default_settings.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, val, now),
                )

            lane_count = conn.execute("SELECT COUNT(*) FROM lanes").fetchone()[0]
            if lane_count == 0:
                default_lanes = [
                    (
                        "ofm-free",
                        "Our Free Model (OFM)",
                        1,
                        1 if ofm_enabled else 0,
                        "generic_openai",
                        ofm_base_url.rstrip("/"),
                        "auto",
                        "OFM_API_KEY",
                        1,
                        30.0,
                        30,
                        1,
                    ),
                    (
                        "ollama-local",
                        "Ollama Local",
                        2,
                        1,
                        "ollama_think",
                        "http://127.0.0.1:11434/v1",
                        "llama3.2:latest",
                        None,
                        0,
                        30.0,
                        30,
                        0,
                    ),
                    (
                        "openai-reasoning-stub",
                        "OpenAI Reasoning (Stub)",
                        3,
                        0,
                        "openai_reasoning",
                        "https://api.openai.com/v1",
                        "o4-mini",
                        "OPENAI_API_KEY",
                        1,
                        45.0,
                        60,
                        0,
                    ),
                    (
                        "openrouter-fallback-stub",
                        "OpenRouter Fallback (Stub)",
                        4,
                        0,
                        "generic_openai",
                        "https://openrouter.ai/api/v1",
                        "anthropic/claude-3.5-sonnet",
                        "OPENROUTER_API_KEY",
                        0,
                        45.0,
                        60,
                        0,
                    ),
                ]
                for lane in default_lanes:
                    conn.execute(
                        """
                        INSERT INTO lanes (
                            id, name, priority, enabled, provider_type, base_url, model_id,
                            api_key_env_var, supports_reasoning_effort, timeout_seconds,
                            cooldown_seconds, is_public_free_pool, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (*lane, now, now),
                    )

            default_jobs = [
                (
                    "folder_rescan",
                    "Folder Rescan",
                    "Scan watched folders for new or modified RAG documents",
                    "interval",
                    300,
                    None,
                    1,
                    1,
                ),
                (
                    "lane_health_probe",
                    "Lane Health Probe",
                    "Probe enabled upstream lanes for availability and latency",
                    "interval",
                    60,
                    None,
                    1,
                    0,
                ),
                (
                    "log_retention_prune",
                    "Log Retention Prune",
                    "Prune old request logs and job run history beyond retention window",
                    "cron",
                    None,
                    "0 3 * * *",
                    1,
                    0,
                ),
            ]
            for job in default_jobs:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO jobs (
                        id, name, description, trigger_type, interval_seconds,
                        cron_expr, enabled, paused, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*job, now),
                )

            conn.execute(
                """
                INSERT OR IGNORE INTO workspaces (
                    id, slug, name, system_prompt, created_at, updated_at
                ) VALUES ('default', 'default', 'Default Workspace',
                    'You are a helpful local-first AI assistant.', ?, ?)
                """,
                (now, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO roles (id, name, permissions_json, created_at)
                VALUES (
                    'admin',
                    'Admin',
                    '["workspaces.manage","documents.manage","chats.view_all","embeds.manage","mcp.manage","users.manage","events.view","roles.manage"]',
                    ?
                )
                """,
                (now,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO roles (id, name, permissions_json, created_at)
                VALUES ('member', 'Member', '["chats.view_all","documents.manage"]', ?)
                """,
                (now,),
            )

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = utc_now_iso()
        self.execute(
            """
            INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, now),
        )

    def record_request_log(
        self,
        *,
        model_requested: str,
        lane_id: str | None,
        lane_name: str | None,
        fallback_chain: list[dict[str, Any]],
        http_status: int,
        latency_ms: float,
        reasoning_effort: str,
        effort_status: str = "applied",
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        stream: bool = False,
        error_summary: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": str(uuid.uuid4()),
            "timestamp": utc_now_iso(),
            "model_requested": model_requested,
            "lane_id": lane_id,
            "lane_name": lane_name,
            "fallback_chain": json.dumps(fallback_chain),
            "http_status": http_status,
            "latency_ms": round(latency_ms, 2),
            "reasoning_effort": reasoning_effort,
            "effort_status": effort_status,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "stream": 1 if stream else 0,
            "error_summary": error_summary,
        }
        self.execute(
            """
            INSERT INTO request_logs (
                id, timestamp, model_requested, lane_id, lane_name, fallback_chain,
                http_status, latency_ms, reasoning_effort, effort_status, prompt_tokens,
                completion_tokens, total_tokens, stream, error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry["id"],
                entry["timestamp"],
                entry["model_requested"],
                entry["lane_id"],
                entry["lane_name"],
                entry["fallback_chain"],
                entry["http_status"],
                entry["latency_ms"],
                entry["reasoning_effort"],
                entry["effort_status"],
                entry["prompt_tokens"],
                entry["completion_tokens"],
                entry["total_tokens"],
                entry["stream"],
                entry["error_summary"],
            ),
        )
        return entry
