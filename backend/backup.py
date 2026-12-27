"""One-click secret-free backup & restore (.zip) for Clearlane configuration."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

from backend.db import Database, utc_now_iso

BACKUP_TABLES = (
    "workspaces",
    "memories",
    "prompt_templates",
    "router_configs",
    "router_rules",
    "flows",
    "jobs",
    "lanes",
    "lane_pricing",
)


def export_secret_free_backup(db: Database) -> bytes:
    """Create a .zip backup strictly stripping all secrets, hashed keys, and passwords."""
    payload: dict[str, Any] = {
        "version": "1.0",
        "exported_at": utc_now_iso(),
        "tables": {},
    }
    for table in BACKUP_TABLES:
        rows = db.query_all(f"SELECT * FROM {table}")
        payload["tables"][table] = rows

    # Include only safe non-secret settings
    safe_keys = (
        "reasoning_effort",
        "privacy_mode",
        "anythingllm_base_url",
        "anythingllm_workspace_slug",
    )
    placeholders = ",".join("?" for _ in safe_keys)
    settings_rows = db.query_all(
        f"SELECT key, value, updated_at FROM settings WHERE key IN ({placeholders})",
        safe_keys,
    )
    payload["tables"]["settings"] = settings_rows

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("clearlane_backup.json", json.dumps(payload, indent=2))
    return buf.getvalue()


def import_secret_free_backup(db: Database, zip_bytes: bytes) -> dict[str, Any]:
    """Restore configuration from a secret-free backup .zip without importing secret tables."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        if "clearlane_backup.json" not in zf.namelist():
            raise ValueError("Invalid backup archive: missing clearlane_backup.json")
        data = json.loads(zf.read("clearlane_backup.json").decode("utf-8"))

    tables = data.get("tables") or {}
    restored_counts: dict[str, int] = {}

    for table in BACKUP_TABLES:
        rows = tables.get(table) or []
        count = 0
        for row in rows:
            if not isinstance(row, dict) or not row:
                continue
            cols = list(row.keys())
            placeholders = ", ".join("?" for _ in cols)
            col_names = ", ".join(cols)
            db.execute(
                f"INSERT OR REPLACE INTO {table} ({col_names}) VALUES ({placeholders})",
                tuple(row[c] for c in cols),
            )
            count += 1
        restored_counts[table] = count

    return {"ok": True, "restored": restored_counts}
