"""Deterministic capability tier registry and same-power model recommender."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from backend.db import Database

VALID_MASCOTS = ("pip", "mochi", "sol", "orin")
DEFAULT_MASCOT = "orin"

TIER_LABELS = {
    1: "Tier 1 · Flagship",
    2: "Tier 2 · Strong Mid",
    3: "Tier 3 · Fast / Local",
}

# Calibrated heuristic patterns (substring match on lowercased model_id)
_MODEL_PATTERNS: list[tuple[str, int, float, int, list[str]]] = [
    # Tier 1 · Flagship (~65-80)
    ("deepseek-v4.1", 1, 78.8, 128000, ["reasoning", "coding", "long_context"]),
    ("deepseek v4.1", 1, 78.8, 128000, ["reasoning", "coding", "long_context"]),
    ("kimi-k3.1", 1, 70.3, 128000, ["reasoning", "long_context"]),
    ("kimi k3.1", 1, 70.3, 128000, ["reasoning", "long_context"]),
    ("minimax-m3.1", 1, 67.4, 128000, ["reasoning", "fast"]),
    ("ling-3.1", 1, 66.6, 128000, ["reasoning", "coding"]),
    ("qwen3.8-max", 1, 65.3, 128000, ["reasoning", "coding"]),
    ("kimi-k3", 1, 65.2, 128000, ["reasoning", "long_context"]),
    ("o4-mini", 1, 70.0, 128000, ["reasoning", "coding"]),
    ("o3", 1, 74.0, 128000, ["reasoning", "coding"]),
    ("claude-3.5-sonnet", 2, 63.0, 200000, ["coding", "long_context"]),
    ("claude-4", 1, 72.0, 200000, ["reasoning", "coding", "long_context"]),
    # Tier 2 · Strong Mid / Code (~58-64)
    ("glm-5.3-flash", 2, 57.8, 128000, ["fast", "coding"]),
    ("glm-5.3", 2, 63.4, 128000, ["coding", "reasoning"]),
    ("mimo-v2.6-pro", 2, 62.8, 128000, ["coding", "reasoning"]),
    ("mimo-v2.6-flash", 2, 62.5, 128000, ["fast", "coding"]),
    ("deepseek-v4-pro", 2, 61.0, 128000, ["coding", "reasoning"]),
    ("deepseek-r1", 2, 62.0, 64000, ["reasoning", "coding"]),
    ("qwen3.8-flash-next", 2, 59.9, 128000, ["fast", "coding"]),
    ("gpt-4o", 2, 62.0, 128000, ["coding", "long_context"]),
    # Tier 3 · Fast / Compact / Local (~50-57)
    ("kimi-k2.6", 3, 54.4, 64000, ["fast"]),
    ("qwen3.8-27b", 3, 53.5, 32768, ["coding", "fast"]),
    ("minimax-m3", 3, 51.8, 64000, ["fast"]),
    ("glm-5.1", 3, 51.7, 64000, ["fast"]),
    ("llama3.2", 3, 51.0, 32768, ["fast", "local_private"]),
    ("llama3.1", 3, 52.0, 32768, ["fast", "local_private"]),
    ("qwen2.5", 3, 53.0, 32768, ["coding", "local_private"]),
]


def classify_model(
    model_id: str,
    *,
    is_local_lane: bool = False,
) -> dict[str, Any]:
    """Return capability tier, approximate score, estimated context window, and tags."""
    low = (model_id or "").strip().lower()
    for pattern, tier, score, ctx, tags in _MODEL_PATTERNS:
        if pattern in low:
            merged_tags = list(tags)
            if is_local_lane and "local_private" not in merged_tags:
                merged_tags.append("local_private")
            return {
                "tier": tier,
                "tier_label": TIER_LABELS[tier],
                "approx_score": score,
                "estimated_context_window": ctx,
                "estimated_context": True,
                "tags": merged_tags,
                "match_confidence": "calibrated",
            }

    # Heuristic fallback for unknown/newly synced model IDs
    tags: list[str] = []
    if is_local_lane:
        tags.append("local_private")
    if any(k in low for k in ("coder", "code")):
        tags.append("coding")
    if any(k in low for k in ("think", "reason", "r1", "o3", "o4")):
        tags.append("reasoning")
    if any(k in low for k in ("flash", "mini", "nano", "lite", "fast")):
        tags.append("fast")

    if any(k in low for k in ("max", "ultra", "opus", "v4.1", "k3.1", "m3.1")):
        tier, score, ctx = 1, 67.0, 128000
    elif any(k in low for k in ("pro", "flash", "32b", "70b", "sonnet", "v4", "5.3", "v2.6")):
        tier, score, ctx = 2, 60.0, 128000
    else:
        tier, score, ctx = 3, 52.0, 32768 if is_local_lane else 64000

    return {
        "tier": tier,
        "tier_label": TIER_LABELS[tier],
        "approx_score": score,
        "estimated_context_window": ctx,
        "estimated_context": True,
        "tags": tags or ["fast"],
        "match_confidence": "estimated",
    }


def _lane_cooldown_remaining(lane: dict[str, Any]) -> int:
    if lane.get("circuit_state") != "open" or not lane.get("cooldown_until"):
        return 0
    try:
        until = datetime.fromisoformat(lane["cooldown_until"])
        diff = int((until - datetime.now(UTC)).total_seconds())
        return max(diff, 0)
    except ValueError:
        return 0


def get_chat_models(db: Database) -> list[dict[str, Any]]:
    """List every model across enabled lanes with tier metadata and availability."""
    lanes = db.query_all(
        "SELECT * FROM lanes WHERE enabled = 1 ORDER BY priority ASC, created_at ASC"
    )
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    now_local = ("127.0.0.1", "localhost")

    for lane in lanes:
        cooldown_s = _lane_cooldown_remaining(lane)
        available = cooldown_s == 0
        is_free_pool = bool(lane.get("is_public_free_pool"))
        is_local = (
            not is_free_pool
            and any(h in (lane.get("base_url") or "") for h in now_local)
        )

        candidates = [lane["model_id"]]
        try:
            synced = json.loads(lane.get("last_synced_models_json") or "[]")
            if isinstance(synced, list):
                candidates.extend(str(m) for m in synced if m)
        except json.JSONDecodeError:
            pass

        for mid in candidates:
            key = (lane["id"], mid)
            if key in seen:
                continue
            seen.add(key)
            meta = classify_model(mid, is_local_lane=is_local)
            items.append(
                {
                    "model_id": mid,
                    "lane_id": lane["id"],
                    "lane_name": lane["name"],
                    "lane_priority": lane["priority"],
                    "is_public_free_pool": is_free_pool,
                    "cooldown_remaining_s": cooldown_s,
                    "available": available,
                    **meta,
                }
            )
    return items


def recommend_alternatives(
    db: Database,
    *,
    current_model: str,
    current_lane: str | None = None,
    reason: str = "rate_limit",
    estimated_tokens: int = 0,
    privacy_mode: bool = False,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Rank available alternative models prioritizing same-power tier matches."""
    current_meta = classify_model(current_model)
    cur_tier = current_meta["tier"]
    cur_score = current_meta["approx_score"]

    all_models = get_chat_models(db)
    candidates: list[tuple[tuple[int, float, int, int], dict[str, Any]]] = []

    for item in all_models:
        if item["model_id"] == current_model and (
            not current_lane or item["lane_id"] == current_lane
        ):
            continue
        if not item["available"]:
            continue
        if privacy_mode and item["is_public_free_pool"]:
            continue
        # Skip generic "auto" placeholder if real synced models exist
        if item["model_id"] == "auto" and len(all_models) > 2:
            continue

        tier_delta = item["tier"] - cur_tier
        if tier_delta == 0:
            tier_bucket = 0
            match_label = "~Same Power"
            why = f"Same {item['tier_label']} (~{item['approx_score']})"
        elif tier_delta < 0:
            tier_bucket = 1
            match_label = "Slightly Stronger"
            why = f"Higher tier ({item['tier_label']}) available"
        else:
            tier_bucket = 2
            match_label = (
                "Private Local Fallback"
                if "local_private" in item["tags"]
                else "Lower Tier · Fallback"
            )
            why = (
                "Private local fallback on this Mac"
                if "local_private" in item["tags"]
                else f"Lower tier fallback ({item['tier_label']})"
            )

        if (
            reason == "context_overflow"
            and item["estimated_context_window"] > current_meta["estimated_context_window"]
        ):
            match_label = "Larger Context"
            why = f"~{item['estimated_context_window'] // 1000}k est. context window"

        ctx_penalty = 0
        if reason == "context_overflow":
            ctx_penalty = -item["estimated_context_window"]
        elif estimated_tokens > 0 and item["estimated_context_window"] < estimated_tokens:
            ctx_penalty = 100000

        score_diff = abs(item["approx_score"] - cur_score)
        sort_key = (tier_bucket, score_diff, ctx_penalty, item["lane_priority"])
        candidates.append(
            (
                sort_key,
                {
                    **item,
                    "match_label": match_label,
                    "why": why,
                },
            )
        )

    candidates.sort(key=lambda pair: pair[0])
    return [item for _, item in candidates[:limit]]
