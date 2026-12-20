"""Offline tests for HMAC-SHA256 webhooks, replay window, DLQ, and DLQ replay."""

from __future__ import annotations

import hashlib
import hmac
import json
import time


def _sign(secret: str, raw_body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def test_webhook_valid_hmac_invalid_signature_stale_timestamp_and_dlq_replay(
    make_test_app,
) -> None:
    secret = "whsec_test_secret_12345"
    client = make_test_app(webhook_signing_secret=secret)

    # 1. Valid HMAC + fresh timestamp -> 200 & updates reasoning_effort
    body = json.dumps({"event": "reasoning.set", "effort": "high"}).encode("utf-8")
    now_ts = str(int(time.time()))
    resp_ok = client.post(
        "/api/webhooks/trigger",
        content=body,
        headers={
            "X-Timestamp": now_ts,
            "X-Signature-256": _sign(secret, body),
            "Content-Type": "application/json",
        },
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["reasoning_effort"] == "high"
    assert client.get("/api/reasoning").json()["effort"] == "high"

    # 2. Invalid signature -> 401 + DLQ entry
    bad_body = json.dumps({"event": "reasoning.set", "effort": "low"}).encode("utf-8")
    resp_bad_sig = client.post(
        "/api/webhooks/trigger",
        content=bad_body,
        headers={
            "X-Timestamp": str(int(time.time())),
            "X-Signature-256": "sha256=deadbeef",
            "Content-Type": "application/json",
        },
    )
    assert resp_bad_sig.status_code == 401
    dlq_id = resp_bad_sig.json()["dlq_id"]

    # 3. Stale timestamp (> 300s) -> 400 + DLQ entry
    stale_ts = str(int(time.time()) - 900)
    resp_stale = client.post(
        "/api/webhooks/trigger",
        content=bad_body,
        headers={
            "X-Timestamp": stale_ts,
            "X-Signature-256": _sign(secret, bad_body),
            "Content-Type": "application/json",
        },
    )
    assert resp_stale.status_code == 400

    dlq_list = client.get("/api/webhooks/dlq").json()
    assert len(dlq_list) == 2

    # 4. Replay DLQ entry -> dispatches internal event & updates effort to 'low'
    replay_resp = client.post(f"/api/webhooks/dlq/{dlq_id}/replay")
    assert replay_resp.status_code == 200
    assert replay_resp.json()["ok"] is True
    assert client.get("/api/reasoning").json()["effort"] == "low"
