"""Optional Multi-User RBAC (off by default), Scoped API Keys, and Embed origin/rate helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from backend.config import Settings
from backend.db import Database, utc_now_iso

ALL_PERMISSIONS = (
    "workspaces.manage",
    "documents.manage",
    "chats.view_all",
    "embeds.manage",
    "mcp.manage",
    "users.manage",
    "events.view",
    "roles.manage",
)
HIGH_RISK_PERMISSIONS = {"users.manage", "roles.manage", "mcp.manage"}
ALL_API_SCOPES = (
    "chat",
    "workspaces",
    "documents",
    "openai",
    "embeds",
    "mcp",
    "users",
    "webhooks",
)

# Bounded per-embed rate limiter in memory
_EMBED_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=200))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, salt_b64, dk_b64 = stored.split("$", 2)
        if alg != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def sign_session_cookie(user_id: str, role_id: str, secret: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"uid": user_id, "rid": role_id, "iat": int(time.time())}).encode()
    ).decode()
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_cookie(token: str, secret: str) -> dict[str, Any] | None:
    try:
        payload, sig = token.rsplit(".", 1)
        expected = hmac.new(
            secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return json.loads(base64.urlsafe_b64decode(payload.encode()).decode())
    except Exception:
        return None


def create_role_with_escalation_check(
    db: Database,
    *,
    name: str,
    permissions: list[str],
    actor_permissions: set[str],
) -> dict[str, Any]:
    """Create a custom role, blocking privilege escalation beyond actor_permissions."""
    invalid = set(permissions) - set(ALL_PERMISSIONS)
    if invalid:
        raise ValueError(f"Unknown permissions: {sorted(invalid)}")
    escalated = set(permissions) - actor_permissions
    if escalated:
        raise PermissionError(
            f"Privilege escalation denied: actor lacks permissions {sorted(escalated)}"
        )
    rid = str(uuid.uuid4())
    db.execute(
        "INSERT INTO roles (id, name, permissions_json, created_at) VALUES (?, ?, ?, ?)",
        (rid, name.strip(), json.dumps(sorted(set(permissions))), utc_now_iso()),
    )
    return db.query_one("SELECT * FROM roles WHERE id = ?", (rid,)) or {}


def create_user_account(
    db: Database,
    *,
    username: str,
    password: str,
    role_id: str,
    actor_permissions: set[str] | None = None,
) -> dict[str, Any]:
    role = db.query_one("SELECT * FROM roles WHERE id = ?", (role_id,))
    if not role:
        raise KeyError(f"Role '{role_id}' not found")
    role_perms = set(json.loads(role["permissions_json"]))
    if actor_permissions is not None:
        escalated = role_perms - actor_permissions
        if escalated:
            raise PermissionError(
                f"Privilege escalation denied: cannot assign role with {sorted(escalated)}"
            )
    uid = str(uuid.uuid4())
    db.execute(
        """
        INSERT INTO users (id, username, password_hash, role_id, disabled, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (uid, username.strip(), hash_password(password), role_id, utc_now_iso()),
    )
    row = db.query_one(
        "SELECT id, username, role_id, disabled, created_at FROM users WHERE id = ?", (uid,)
    )
    return row or {}


def generate_scoped_api_key(
    db: Database,
    *,
    name: str,
    scopes: list[str],
    workspace_allowlist: list[str] | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    """Generate a scoped API key, returning the raw key ONCE and storing only SHA-256 hash."""
    invalid = set(scopes) - set(ALL_API_SCOPES)
    if invalid:
        raise ValueError(f"Invalid scopes: {sorted(invalid)}")
    raw_key = f"cl_live_{secrets.token_urlsafe(24)}"
    key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    prefix = raw_key[:12]
    kid = str(uuid.uuid4())
    db.execute(
        """
        INSERT INTO api_keys (
            id, name, key_prefix, key_hash, scopes_json,
            workspace_allowlist_json, created_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            kid,
            name.strip(),
            prefix,
            key_hash,
            json.dumps(sorted(set(scopes))),
            json.dumps(workspace_allowlist or []),
            created_by,
            utc_now_iso(),
        ),
    )
    return {
        "id": kid,
        "name": name.strip(),
        "key": raw_key,
        "key_prefix": prefix,
        "scopes": sorted(set(scopes)),
        "workspace_allowlist": workspace_allowlist or [],
    }


def verify_scoped_api_key(
    db: Database,
    raw_key: str,
    *,
    required_scope: str,
    workspace_slug: str | None = None,
) -> dict[str, Any] | None:
    """Verify a raw API key by SHA-256 hash using hmac.compare_digest and check scope/workspace."""
    cand_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    rows = db.query_all("SELECT * FROM api_keys")
    matched: dict[str, Any] | None = None
    for row in rows:
        if hmac.compare_digest(row["key_hash"], cand_hash):
            matched = row
            break
    if not matched:
        return None

    scopes = set(json.loads(matched.get("scopes_json") or "[]"))
    if required_scope not in scopes:
        raise PermissionError(f"API key lacks required scope '{required_scope}'")

    allowlist = json.loads(matched.get("workspace_allowlist_json") or "[]")
    if workspace_slug and allowlist and workspace_slug not in allowlist:
        raise PermissionError(f"API key not permitted for workspace '{workspace_slug}'")

    db.execute(
        "UPDATE api_keys SET last_used_at = ? WHERE id = ?",
        (utc_now_iso(), matched["id"]),
    )
    return matched


def check_embed_origin_and_rate(
    embed: dict[str, Any],
    origin: str | None,
) -> tuple[bool, str | None]:
    allowed = json.loads(embed.get("allowed_origins_json") or "[]")
    if allowed and origin and origin not in allowed:
        return False, f"Origin '{origin}' not in embed allowlist"

    rpm = int(embed.get("rate_limit_rpm") or 30)
    now = time.time()
    bucket = _EMBED_RATE_BUCKETS[embed["id"]]
    while bucket and (now - bucket[0]) > 60.0:
        bucket.popleft()
    if len(bucket) >= rpm:
        return False, "Embed rate limit exceeded"
    bucket.append(now)
    return True, None


def get_session_secret(settings: Settings) -> str:
    return settings.session_signing_secret or "clearlane-local-ephemeral-session-key"
