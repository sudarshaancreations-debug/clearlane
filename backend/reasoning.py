"""Live Reasoning Effort per-provider adapter with explicit effort_status tracking."""

from __future__ import annotations

from typing import Any

VALID_EFFORTS = ("low", "medium", "high")
VALID_EFFORT_STATUSES = ("applied", "stripped", "unsupported")
VALID_PROVIDER_TYPES = ("openai_reasoning", "ollama_think", "generic_openai")


def validate_effort(value: str) -> str:
    """Validate and normalize a reasoning effort string."""
    normalized = value.strip().lower()
    if normalized not in VALID_EFFORTS:
        raise ValueError(
            f"Invalid reasoning_effort '{value}'. Must be one of {VALID_EFFORTS}."
        )
    return normalized


def resolve_reasoning_effort(
    body: dict[str, Any],
    header_value: str | None,
    global_default: str,
) -> tuple[str, bool]:
    """Resolve effective reasoning effort and whether it was explicitly requested."""
    if header_value is not None and header_value.strip():
        return validate_effort(header_value), True
    if "reasoning_effort" in body and body["reasoning_effort"] is not None:
        return validate_effort(str(body["reasoning_effort"])), True
    return validate_effort(global_default or "medium"), False


def get_lane_effort_status(lane: dict[str, Any]) -> str:
    """Return static lane capability for Reasoning Effort ('applied' or 'unsupported')."""
    provider_type = lane.get("provider_type", "generic_openai")
    if provider_type in ("openai_reasoning", "ollama_think"):
        return "applied"
    if lane.get("supports_reasoning_effort"):
        return "applied"
    return "unsupported"


def adapt_payload_for_lane(
    payload: dict[str, Any],
    lane: dict[str, Any],
    effort: str,
    explicit_request: bool = False,
    model_override: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Adapt OpenAI chat completion payload and return (adapted_payload, effort_status)."""
    adapted = dict(payload)
    adapted["model"] = model_override or lane["model_id"]
    provider_type = lane.get("provider_type", "generic_openai")

    if provider_type == "openai_reasoning":
        adapted["reasoning_effort"] = effort
        return adapted, "applied"

    if provider_type == "ollama_think":
        adapted.pop("reasoning_effort", None)
        adapted["think"] = effort in ("medium", "high")
        return adapted, "applied"

    # generic_openai: strip reasoning_effort unless explicitly opted in
    if lane.get("supports_reasoning_effort"):
        adapted["reasoning_effort"] = effort
        return adapted, "applied"

    had_param = "reasoning_effort" in adapted and adapted["reasoning_effort"] is not None
    adapted.pop("reasoning_effort", None)
    status = "stripped" if (had_param or explicit_request) else "unsupported"
    return adapted, status
