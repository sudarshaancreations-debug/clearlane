"""HMAC-SHA256 webhook verification, replay window, Dead-Letter Queue (DLQ), and replay."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from typing import Any

from backend.config import Settings, read_env_secret
from backend.db import Database, utc_now_iso
from backend.reasoning import validate_effort
from backend.router_engine import RouterEngine
from backend.sync_watcher import SyncService


def verify_webhook_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    secret: str | None,
    replay_window_seconds: int,
    now_ts: float | None = None,
) -> tuple[bool, int, str]:
    """Verify X-Timestamp replay window and X-Signature-256 HMAC-SHA256 in constant time."""
    if not secret:
        return False, 503, "WEBHOOK_SIGNING_SECRET is not configured"

    if not timestamp_header:
        return False, 400, "Missing X-Timestamp header"

    try:
        ts_val = float(timestamp_header)
    except ValueError:
        return False, 400, "Invalid X-Timestamp header"

    current = now_ts if now_ts is not None else time.time()
    if abs(current - ts_val) > replay_window_seconds:
        return False, 400, "Timestamp outside replay window"

    if not signature_header or not signature_header.startswith("sha256="):
        return False, 401, "Missing or malformed X-Signature-256 header"

    expected = (
        "sha256="
        + hmac.new(
            secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
    )

    if not hmac.compare_digest(signature_header, expected):
        return False, 401, "Invalid HMAC-SHA256 signature"

    return True, 200, "Verified"


class WebhookService:
    """Handles inbound HMAC webhooks, internal event dispatch, and DLQ storage/replay."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        router_engine: RouterEngine,
        sync_service: SyncService,
    ) -> None:
        self.db = db
        self.settings = settings
        self.router_engine = router_engine
        self.sync_service = sync_service

    def _get_secret(self) -> str | None:
        return self.settings.webhook_signing_secret or read_env_secret("WEBHOOK_SIGNING_SECRET")

    def _record_dlq(
        self,
        *,
        event_type: str | None,
        status: str,
        http_status: int,
        reason: str,
        payload_text: str,
        signature_present: bool,
        timestamp_header: str | None,
    ) -> str:
        dlq_id = str(uuid.uuid4())
        self.db.execute(
            """
            INSERT INTO webhook_dlq (
                id, event_type, status, http_status, reason, payload_json,
                signature_present, timestamp_header, replay_count, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                dlq_id,
                event_type,
                status,
                http_status,
                reason[:500],
                payload_text,
                1 if signature_present else 0,
                timestamp_header,
                utc_now_iso(),
            ),
        )
        return dlq_id

    async def _dispatch_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_type = str(payload.get("event", "")).strip()
        if event_type == "sync.rescan":
            res = await self.sync_service.rescan_all(dry_run=bool(payload.get("dry_run", False)))
            return {"event": event_type, "result": res}
        if event_type == "lane.probe":
            lanes = await self.router_engine.probe_all_lanes()
            return {"event": event_type, "probed": len(lanes)}
        if event_type == "reasoning.set":
            effort = validate_effort(str(payload.get("effort", "")))
            self.db.set_setting("reasoning_effort", effort)
            return {"event": event_type, "reasoning_effort": effort}
        raise ValueError(f"Unsupported webhook event '{event_type}'")

    async def handle_trigger(
        self,
        *,
        raw_body: bytes,
        signature_header: str | None,
        timestamp_header: str | None,
    ) -> tuple[int, dict[str, Any]]:
        """Validate HMAC + timestamp, dispatch event, and record rejections/failures in DLQ."""
        payload_text = raw_body.decode("utf-8", errors="replace")
        event_type: str | None = None
        parsed: dict[str, Any] = {}
        try:
            maybe = json.loads(payload_text) if payload_text.strip() else {}
            if isinstance(maybe, dict):
                parsed = maybe
                event_type = maybe.get("event")
        except json.JSONDecodeError:
            parsed = {}

        ok, status_code, reason = verify_webhook_signature(
            raw_body=raw_body,
            signature_header=signature_header,
            timestamp_header=timestamp_header,
            secret=self._get_secret(),
            replay_window_seconds=self.settings.webhook_replay_window_seconds,
        )

        if not ok:
            dlq_id = self._record_dlq(
                event_type=event_type,
                status="rejected",
                http_status=status_code,
                reason=reason,
                payload_text=payload_text,
                signature_present=bool(signature_header),
                timestamp_header=timestamp_header,
            )
            return status_code, {"ok": False, "error": reason, "dlq_id": dlq_id}

        try:
            dispatch_result = await self._dispatch_event(parsed)
            return 200, {"ok": True, **dispatch_result}
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            dlq_id = self._record_dlq(
                event_type=event_type,
                status="failed",
                http_status=422,
                reason=err_msg,
                payload_text=payload_text,
                signature_present=True,
                timestamp_header=timestamp_header,
            )
            return 422, {"ok": False, "error": err_msg, "dlq_id": dlq_id}

    async def replay_dlq(self, dlq_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM webhook_dlq WHERE id = ?", (dlq_id,))
        if not row:
            raise KeyError(f"DLQ entry '{dlq_id}' not found")

        payload = json.loads(row["payload_json"])
        now = utc_now_iso()
        try:
            result = await self._dispatch_event(payload)
            self.db.execute(
                """
                UPDATE webhook_dlq
                SET status = 'replayed', replay_count = replay_count + 1,
                    last_replayed_at = ?, reason = 'Replayed successfully'
                WHERE id = ?
                """,
                (now, dlq_id),
            )
            return {"ok": True, "dlq_id": dlq_id, **result}
        except Exception as exc:
            err_msg = f"Replay failed: {type(exc).__name__}: {exc}"[:500]
            self.db.execute(
                """
                UPDATE webhook_dlq
                SET status = 'failed', replay_count = replay_count + 1,
                    last_replayed_at = ?, reason = ?
                WHERE id = ?
                """,
                (now, err_msg, dlq_id),
            )
            return {"ok": False, "dlq_id": dlq_id, "error": err_msg}
