"""Rule-based Model Router with ALL/ANY conditions, sticky threads, and intent classifier."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

import httpx

from backend.config import read_env_secret
from backend.db import Database, utc_now_iso


def _eval_condition(cond: dict[str, Any], ctx: dict[str, Any]) -> bool:
    ctype = str(cond.get("type", "")).strip()
    op = str(cond.get("op", "contains")).strip()
    val = cond.get("value")
    prompt = str(ctx.get("prompt", ""))

    if ctype == "keyword":
        needle = str(val or "").lower()
        return bool(needle) and needle in prompt.lower()

    if ctype == "regex":
        try:
            return bool(re.search(str(val or ""), prompt, re.IGNORECASE))
        except re.error:
            return False

    if ctype == "token_count":
        tokens = int(ctx.get("estimated_tokens", 0))
        threshold = int(val or 0)
        if op == "gt":
            return tokens > threshold
        if op == "lt":
            return tokens < threshold
        return tokens == threshold

    if ctype == "time_of_day":
        # value format: "HH:MM-HH:MM"
        raw = str(val or "")
        if "-" not in raw:
            return False
        start_s, end_s = raw.split("-", 1)
        now_hhmm = str(ctx.get("now_hhmm") or datetime.now().strftime("%H:%M"))
        if start_s <= end_s:
            return start_s <= now_hhmm <= end_s
        return now_hhmm >= start_s or now_hhmm <= end_s

    if ctype == "has_image_attachment":
        expected = bool(val) if val is not None else True
        return bool(ctx.get("has_image_attachment", False)) is expected

    if ctype == "privacy_mode_active":
        expected = bool(val) if val is not None else True
        return bool(ctx.get("privacy_mode", False)) is expected

    return False


async def evaluate_router(
    db: Database,
    *,
    router_id: str | None,
    prompt: str,
    estimated_tokens: int = 0,
    has_image_attachment: bool = False,
    privacy_mode: bool = False,
    now_hhmm: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Evaluate a router's rules top-to-bottom and return matched lane/model + trace."""
    if not router_id:
        return {"matched": False, "rule": None, "trace": []}

    router = db.query_one("SELECT * FROM router_configs WHERE id = ?", (router_id,))
    if not router:
        return {"matched": False, "rule": None, "trace": []}

    rules = db.query_all(
        "SELECT * FROM router_rules WHERE router_id = ? AND enabled = 1 ORDER BY priority ASC",
        (router_id,),
    )
    ctx = {
        "prompt": prompt,
        "estimated_tokens": estimated_tokens,
        "has_image_attachment": has_image_attachment,
        "privacy_mode": privacy_mode,
        "now_hhmm": now_hhmm,
    }
    trace: list[dict[str, Any]] = []

    for rule in rules:
        target_lane = db.query_one("SELECT * FROM lanes WHERE id = ?", (rule["target_lane_id"],))
        if privacy_mode and target_lane and target_lane.get("is_public_free_pool"):
            trace.append(
                {
                    "rule_id": rule["id"],
                    "name": rule["name"],
                    "matched": False,
                    "reason": "privacy_blocked",
                }
            )
            continue

        try:
            conditions = json.loads(rule.get("conditions_json") or "[]")
        except json.JSONDecodeError:
            conditions = []

        matched = False
        reason = "conditions"
        if conditions:
            results = [_eval_condition(c, ctx) for c in conditions]
            matched = all(results) if rule.get("match_mode", "ALL") == "ALL" else any(results)

        # Optional LLM-classified intent rule
        intent = (rule.get("intent_prompt") or "").strip()
        if intent and (not conditions or matched):
            classifier_id = router.get("classifier_lane_id")
            cls_lane = (
                db.query_one("SELECT * FROM lanes WHERE id = ? AND enabled = 1", (classifier_id,))
                if classifier_id
                else None
            )
            if (
                cls_lane
                and http_client is not None
                and not (privacy_mode and cls_lane.get("is_public_free_pool"))
            ):
                try:
                    headers = {"Content-Type": "application/json"}
                    key = read_env_secret(cls_lane.get("api_key_env_var"))
                    if key:
                        headers["Authorization"] = f"Bearer {key}"
                    resp = await http_client.post(
                        f"{cls_lane['base_url'].rstrip('/')}/chat/completions",
                        json={
                            "model": cls_lane["model_id"],
                            "messages": [
                                {
                                    "role": "system",
                                    "content": (
                                        "Answer ONLY YES or NO. Does the user prompt match this "
                                        f"intent: {intent}"
                                    ),
                                },
                                {"role": "user", "content": prompt[:800]},
                            ],
                            "max_tokens": 8,
                            "stream": False,
                        },
                        headers=headers,
                        timeout=4.0,
                    )
                    if resp.status_code < 400:
                        ans = (
                            (resp.json().get("choices") or [{}])[0]
                            .get("message", {})
                            .get("content", "")
                            .strip()
                            .lower()
                        )
                        matched = ans.startswith("yes")
                        reason = f"llm_intent:{ans[:12]}"
                except Exception:
                    matched = False
                    reason = "llm_intent_unavailable"

        trace.append(
            {"rule_id": rule["id"], "name": rule["name"], "matched": matched, "reason": reason}
        )
        if matched:
            return {
                "matched": True,
                "rule": rule,
                "target_lane_id": rule["target_lane_id"],
                "target_model_id": rule["target_model_id"],
                "sticky_thread": bool(router.get("sticky_thread", 1)),
                "trace": trace,
            }

    return {
        "matched": False,
        "rule": None,
        "sticky_thread": bool(router.get("sticky_thread", 1)),
        "trace": trace,
    }


def create_router_with_rule(
    db: Database,
    *,
    name: str,
    sticky_thread: bool = True,
    classifier_lane_id: str | None = None,
) -> dict[str, Any]:
    rid = str(uuid.uuid4())
    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO router_configs (
            id, name, sticky_thread, classifier_lane_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (rid, name.strip(), 1 if sticky_thread else 0, classifier_lane_id, now, now),
    )
    return db.query_one("SELECT * FROM router_configs WHERE id = ?", (rid,)) or {}
