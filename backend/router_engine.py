"""Multi-lane OpenAI-compatible router engine with failover, SSE streaming, and circuit breaker."""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import Settings, is_loopback_url, read_env_secret
from backend.db import Database, utc_now_iso
from backend.model_tiers import recommend_alternatives
from backend.reasoning import adapt_payload_for_lane, resolve_reasoning_effort


class GatewayHaltedError(Exception):
    """Raised when the gateway is halted by operator."""


class AllLanesFailedError(Exception):
    """Raised when all enabled lanes fail or are in cooldown."""

    def __init__(self, message: str, fallback_chain: list[dict[str, Any]], status_code: int = 502):
        super().__init__(message)
        self.fallback_chain = fallback_chain
        self.status_code = status_code


class RouterEngine:
    """Manages ordered multi-lane routing, SSE streaming, failover, and circuit breakers."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self._owns_client = http_client is None
        self.client = http_client or httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=30),
        )
        self.recent_logs: deque[dict[str, Any]] = deque(maxlen=settings.max_in_memory_logs)

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def get_ordered_lanes(self, enabled_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM lanes"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY priority ASC, created_at ASC"
        return self.db.query_all(sql)

    def _is_lane_available(self, lane: dict[str, Any]) -> tuple[bool, str | None]:
        if lane["circuit_state"] != "open":
            return True, None
        cooldown_until = lane.get("cooldown_until")
        if not cooldown_until:
            return True, None
        until_dt = datetime.fromisoformat(cooldown_until)
        now_dt = datetime.now(UTC)
        if now_dt >= until_dt:
            self.db.execute(
                "UPDATE lanes SET circuit_state = 'half_open', updated_at = ? WHERE id = ?",
                (utc_now_iso(), lane["id"]),
            )
            return True, None
        return False, f"circuit_open_until_{cooldown_until}"

    def _record_lane_success(self, lane_id: str) -> None:
        self.db.execute(
            """
            UPDATE lanes
            SET failure_count = 0, circuit_state = 'closed', cooldown_until = NULL,
                last_error = NULL, updated_at = ?
            WHERE id = ?
            """,
            (utc_now_iso(), lane_id),
        )

    def _record_lane_failure(self, lane: dict[str, Any], reason: str) -> None:
        failures = int(lane.get("failure_count", 0)) + 1
        threshold = self.settings.circuit_failure_threshold
        was_half_open = lane.get("circuit_state") == "half_open"
        now_dt = datetime.now(UTC)

        if failures >= threshold or was_half_open:
            exponent = min(max(failures - threshold, 0), 4)
            base_cooldown = int(
                lane.get("cooldown_seconds") or self.settings.default_circuit_cooldown_seconds
            )
            cooldown = base_cooldown * (2**exponent)
            until_iso = (now_dt + timedelta(seconds=cooldown)).isoformat()
            self.db.execute(
                """
                UPDATE lanes
                SET failure_count = ?, circuit_state = 'open', cooldown_until = ?,
                    last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (failures, until_iso, reason[:500], utc_now_iso(), lane["id"]),
            )
        else:
            self.db.execute(
                """
                UPDATE lanes
                SET failure_count = ?, last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (failures, reason[:500], utc_now_iso(), lane["id"]),
            )

    def reset_breaker(self, lane_id: str) -> dict[str, Any] | None:
        self.db.execute(
            """
            UPDATE lanes
            SET failure_count = 0, circuit_state = 'closed', cooldown_until = NULL,
                last_error = NULL, updated_at = ?
            WHERE id = ?
            """,
            (utc_now_iso(), lane_id),
        )
        return self.db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))

    def _build_upstream_headers(
        self,
        lane: dict[str, Any],
        session_id: str | None = None,
    ) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = read_env_secret(lane.get("api_key_env_var"))
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if session_id:
            headers["X-Session-Id"] = session_id
        return headers

    def _normalize_ofm_wire_payload(
        self,
        payload: dict[str, Any],
        lane: dict[str, Any],
    ) -> dict[str, Any]:
        """Normalize OpenAI fields for OFM gateway compatibility (no developer role, max_tokens)."""
        if lane.get("id") != "ofm-free" and not lane.get("is_public_free_pool"):
            return payload
        out = dict(payload)
        if "max_completion_tokens" in out:
            max_comp = out.pop("max_completion_tokens")
            if "max_tokens" not in out and max_comp is not None:
                out["max_tokens"] = max_comp
        msgs = out.get("messages")
        if isinstance(msgs, list):
            normalized_msgs = []
            for m in msgs:
                if isinstance(m, dict) and m.get("role") == "developer":
                    normalized_msgs.append({**m, "role": "system"})
                else:
                    normalized_msgs.append(m)
            out["messages"] = normalized_msgs
        return out

    def _append_log(self, **kwargs: Any) -> None:
        entry = self.db.record_request_log(**kwargs)
        self.recent_logs.appendleft(entry)

    async def probe_lane(self, lane_id: str) -> dict[str, Any]:
        lane = self.db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))
        if not lane:
            raise KeyError(f"Lane '{lane_id}' not found")
        url = f"{lane['base_url'].rstrip('/')}/models"
        headers = self._build_upstream_headers(lane)
        start = time.perf_counter()
        status_label = "healthy"
        try:
            resp = await self.client.get(
                url,
                headers=headers,
                timeout=min(float(lane.get("timeout_seconds", 10.0)), 10.0),
            )
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            if resp.status_code >= 400:
                status_label = f"http_{resp.status_code}"
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            status_label = f"error:{type(exc).__name__}"

        self.db.execute(
            """
            UPDATE lanes
            SET last_probe_status = ?, last_probe_latency_ms = ?, last_probe_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (status_label, latency_ms, utc_now_iso(), utc_now_iso(), lane_id),
        )
        return self.db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,)) or lane

    async def probe_all_lanes(self) -> list[dict[str, Any]]:
        results = []
        for lane in self.get_ordered_lanes(enabled_only=True):
            results.append(await self.probe_lane(lane["id"]))
        return results

    async def sync_lane_models(self, lane_id: str) -> dict[str, Any]:
        """Fetch /models from an OpenAI-compatible lane and cache model IDs in SQLite."""
        lane = self.db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))
        if not lane:
            raise KeyError(f"Lane '{lane_id}' not found")

        url = f"{lane['base_url'].rstrip('/')}/models"
        headers = self._build_upstream_headers(lane)
        try:
            resp = await self.client.get(url, headers=headers, timeout=5.0)
            if resp.status_code >= 400:
                return {
                    "ok": False,
                    "lane_id": lane_id,
                    "error": f"Upstream returned HTTP {resp.status_code}",
                    "models": [],
                }
            payload = resp.json()
            raw_items = payload.get("data") if isinstance(payload, dict) else []
            models: list[str] = []
            seen: set[str] = set()
            for item in raw_items or []:
                if isinstance(item, dict) and item.get("id"):
                    mid = str(item["id"]).strip()
                    if mid and mid not in seen:
                        seen.add(mid)
                        models.append(mid)

            now = utc_now_iso()
            self.db.execute(
                """
                UPDATE lanes
                SET last_synced_models_json = ?, last_models_sync_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(models), now, now, lane_id),
            )
            return {
                "ok": True,
                "lane_id": lane_id,
                "count": len(models),
                "models": models,
                "synced_at": now,
            }
        except Exception as exc:
            return {
                "ok": False,
                "lane_id": lane_id,
                "error": f"Model sync failed ({type(exc).__name__})",
                "models": [],
            }

    async def get_ofm_status(self) -> dict[str, Any]:
        """Probe external Our Free Model (OFM) loopback sidecar health without leaking secrets."""
        ofm_lane = self.db.query_one("SELECT * FROM lanes WHERE id = 'ofm-free'")
        base_url = (
            ofm_lane["base_url"]
            if ofm_lane
            else self.settings.ofm_base_url
        ).rstrip("/")
        parsed = urlparse(base_url)
        health_url = f"{parsed.scheme}://{parsed.netloc}/health"
        loopback_ok = is_loopback_url(base_url)
        api_key_configured = bool(
            self.settings.ofm_api_key or read_env_secret("OFM_API_KEY")
        )

        synced_models: list[str] = []
        if ofm_lane:
            try:
                synced_models = json.loads(ofm_lane.get("last_synced_models_json") or "[]")
            except json.JSONDecodeError:
                synced_models = []

        reachable = False
        status_code: int | None = None
        error_msg: str | None = None
        try:
            resp = await self.client.get(health_url, timeout=3.0)
            status_code = resp.status_code
            reachable = resp.status_code < 400
            if not reachable:
                error_msg = f"HTTP {resp.status_code}"
        except Exception as exc:
            error_msg = type(exc).__name__

        return {
            "base_url": base_url,
            "health_url": health_url,
            "is_loopback": loopback_ok,
            "loopback_warning": (
                None if loopback_ok else "OFM_BASE_URL does not point to a loopback host"
            ),
            "reachable": reachable,
            "status_code": status_code,
            "error": error_msg,
            "api_key_configured": api_key_configured,
            "synced_model_count": len(synced_models),
            "ofm_lane_enabled": bool(ofm_lane and ofm_lane.get("enabled") == 1),
        }

    def list_models(self) -> dict[str, Any]:
        """Return OpenAI-compatible model catalog including synced lane models."""
        lanes = self.get_ordered_lanes(enabled_only=True)
        models: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for lane in lanes:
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
                models.append(
                    {
                        "id": mid,
                        "object": "model",
                        "created": 1700000000,
                        "owned_by": f"anything-router:{lane['id']}",
                    }
                )
        return {"object": "list", "data": models}

    def _resolve_candidate_lanes(
        self,
        model_requested: str,
    ) -> list[tuple[dict[str, Any], str | None]]:
        """Order enabled lanes, prioritizing explicit <lane_id>/<model> or synced model matches."""
        lanes = self.get_ordered_lanes(enabled_only=True)
        req = (model_requested or "auto").strip()
        if not req or req == "auto":
            return [(lane, None) for lane in lanes]

        if "/" in req:
            prefix, rest = req.split("/", 1)
            for lane in lanes:
                if lane["id"] == prefix and rest:
                    others = [(other, None) for other in lanes if other["id"] != prefix]
                    return [(lane, rest), *others]

        matched: list[tuple[dict[str, Any], str | None]] = []
        unmatched: list[tuple[dict[str, Any], str | None]] = []
        for lane in lanes:
            try:
                synced = json.loads(lane.get("last_synced_models_json") or "[]")
            except json.JSONDecodeError:
                synced = []
            if req == lane["model_id"] or (isinstance(synced, list) and req in synced):
                matched.append((lane, req))
            else:
                unmatched.append((lane, None))
        return [*matched, *unmatched]

    def _is_privacy_blocked(self, lane: dict[str, Any], block_public: bool) -> bool:
        return bool(block_public and lane.get("is_public_free_pool"))

    async def route_chat_completion(
        self,
        body: dict[str, Any],
        header_effort: str | None = None,
        block_public_free_pool: bool | None = None,
    ) -> tuple[dict[str, Any], str, str, str, bool]:
        """Execute non-streaming chat completion across ordered lanes with failover."""
        if self.db.get_setting("gateway_halted", "false") == "true":
            raise GatewayHaltedError("Gateway is currently halted by operator")

        global_effort = self.db.get_setting("reasoning_effort", "medium")
        effort, explicit_req = resolve_reasoning_effort(body, header_effort, global_effort)
        model_requested = str(body.get("model", "auto"))

        global_privacy = self.db.get_setting("privacy_mode", "false") == "true"
        block_public = (
            block_public_free_pool
            if block_public_free_pool is not None
            else bool(body.get("block_public_free_pool", global_privacy))
        )

        candidates = self._resolve_candidate_lanes(model_requested)
        fallback_chain: list[dict[str, Any]] = []
        start_total = time.perf_counter()

        for lane, model_override in candidates:
            if self._is_privacy_blocked(lane, block_public):
                fallback_chain.append(
                    {"lane_id": lane["id"], "status": "skipped", "reason": "privacy_guard_skipped"}
                )
                continue

            available, skip_reason = self._is_lane_available(lane)
            if not available:
                fallback_chain.append(
                    {"lane_id": lane["id"], "status": "skipped", "reason": skip_reason}
                )
                continue

            payload, effort_status = adapt_payload_for_lane(
                body,
                lane,
                effort,
                explicit_request=explicit_req,
                model_override=model_override,
            )
            payload = self._normalize_ofm_wire_payload(payload, lane)
            payload.pop("block_public_free_pool", None)
            payload["stream"] = False
            url = f"{lane['base_url'].rstrip('/')}/chat/completions"
            headers = self._build_upstream_headers(lane, session_id=body.get("session_id"))
            timeout = float(
                lane.get("timeout_seconds") or self.settings.default_lane_timeout_seconds
            )
            is_free_pool = bool(lane.get("is_public_free_pool"))

            try:
                resp = await self.client.post(url, json=payload, headers=headers, timeout=timeout)
                if resp.status_code == 429 or resp.status_code >= 500:
                    reason = f"http_{resp.status_code}"
                    self._record_lane_failure(lane, reason)
                    fallback_chain.append(
                        {"lane_id": lane["id"], "status": resp.status_code, "reason": reason}
                    )
                    continue

                if resp.status_code >= 400:
                    # 4xx client error (non-429): return directly without tripping breaker
                    latency_ms = (time.perf_counter() - start_total) * 1000.0
                    self._append_log(
                        model_requested=model_requested,
                        lane_id=lane["id"],
                        lane_name=lane["name"],
                        fallback_chain=fallback_chain,
                        http_status=resp.status_code,
                        latency_ms=latency_ms,
                        reasoning_effort=effort,
                        effort_status=effort_status,
                        stream=False,
                        error_summary=f"Upstream returned HTTP {resp.status_code}",
                    )
                    return resp.json(), lane["id"], effort, effort_status, is_free_pool

                data = resp.json()
                self._record_lane_success(lane["id"])
                latency_ms = (time.perf_counter() - start_total) * 1000.0
                usage = data.get("usage") or {}
                self._append_log(
                    model_requested=model_requested,
                    lane_id=lane["id"],
                    lane_name=lane["name"],
                    fallback_chain=fallback_chain,
                    http_status=resp.status_code,
                    latency_ms=latency_ms,
                    reasoning_effort=effort,
                    effort_status=effort_status,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    total_tokens=usage.get("total_tokens"),
                    stream=False,
                )
                return data, lane["id"], effort, effort_status, is_free_pool

            except (httpx.TimeoutException, httpx.RequestError) as exc:
                reason = f"network_{type(exc).__name__}"
                self._record_lane_failure(lane, reason)
                fallback_chain.append({"lane_id": lane["id"], "status": 0, "reason": reason})
                continue

        latency_ms = (time.perf_counter() - start_total) * 1000.0
        self._append_log(
            model_requested=model_requested,
            lane_id=None,
            lane_name=None,
            fallback_chain=fallback_chain,
            http_status=502,
            latency_ms=latency_ms,
            reasoning_effort=effort,
            effort_status="unsupported",
            stream=False,
            error_summary="All enabled lanes failed or are in cooldown",
        )
        raise AllLanesFailedError(
            "All enabled lanes failed or are in cooldown",
            fallback_chain=fallback_chain,
            status_code=502,
        )

    async def route_chat_completion_stream(
        self,
        body: dict[str, Any],
        header_effort: str | None = None,
        block_public_free_pool: bool | None = None,
    ) -> tuple[AsyncIterator[bytes], str, str, str, bool]:
        """Establish an SSE stream across ordered lanes, failing over before the first byte."""
        if self.db.get_setting("gateway_halted", "false") == "true":
            raise GatewayHaltedError("Gateway is currently halted by operator")

        global_effort = self.db.get_setting("reasoning_effort", "medium")
        effort, explicit_req = resolve_reasoning_effort(body, header_effort, global_effort)
        model_requested = str(body.get("model", "auto"))

        global_privacy = self.db.get_setting("privacy_mode", "false") == "true"
        block_public = (
            block_public_free_pool
            if block_public_free_pool is not None
            else bool(body.get("block_public_free_pool", global_privacy))
        )

        candidates = self._resolve_candidate_lanes(model_requested)
        fallback_chain: list[dict[str, Any]] = []
        start_total = time.perf_counter()

        for lane, model_override in candidates:
            if self._is_privacy_blocked(lane, block_public):
                fallback_chain.append(
                    {"lane_id": lane["id"], "status": "skipped", "reason": "privacy_guard_skipped"}
                )
                continue

            available, skip_reason = self._is_lane_available(lane)
            if not available:
                fallback_chain.append(
                    {"lane_id": lane["id"], "status": "skipped", "reason": skip_reason}
                )
                continue

            payload, effort_status = adapt_payload_for_lane(
                body,
                lane,
                effort,
                explicit_request=explicit_req,
                model_override=model_override,
            )
            payload = self._normalize_ofm_wire_payload(payload, lane)
            payload.pop("block_public_free_pool", None)
            payload["stream"] = True
            url = f"{lane['base_url'].rstrip('/')}/chat/completions"
            headers = self._build_upstream_headers(lane, session_id=body.get("session_id"))
            timeout = float(
                lane.get("timeout_seconds") or self.settings.default_lane_timeout_seconds
            )
            is_free_pool = bool(lane.get("is_public_free_pool"))

            stream_cm = self.client.stream(
                "POST", url, json=payload, headers=headers, timeout=timeout
            )
            try:
                resp = await stream_cm.__aenter__()
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                reason = f"network_{type(exc).__name__}"
                self._record_lane_failure(lane, reason)
                fallback_chain.append({"lane_id": lane["id"], "status": 0, "reason": reason})
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                reason = f"http_{resp.status_code}"
                await stream_cm.__aexit__(None, None, None)
                self._record_lane_failure(lane, reason)
                fallback_chain.append(
                    {"lane_id": lane["id"], "status": resp.status_code, "reason": reason}
                )
                continue

            # Pull first non-empty chunk before committing to this lane
            byte_iter = resp.aiter_bytes()
            first_chunk: bytes | None = None
            try:
                async for chunk in byte_iter:
                    if chunk:
                        first_chunk = chunk
                        break
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                await stream_cm.__aexit__(type(exc), exc, exc.__traceback__)
                reason = f"stream_init_{type(exc).__name__}"
                self._record_lane_failure(lane, reason)
                fallback_chain.append({"lane_id": lane["id"], "status": 0, "reason": reason})
                continue

            if first_chunk is None:
                await stream_cm.__aexit__(None, None, None)
                reason = "empty_stream"
                self._record_lane_failure(lane, reason)
                fallback_chain.append({"lane_id": lane["id"], "status": 502, "reason": reason})
                continue

            self._record_lane_success(lane["id"])

            async def _stream_generator(
                cm: Any = stream_cm,
                it: AsyncIterator[bytes] = byte_iter,
                head: bytes = first_chunk,
                chosen_lane: dict[str, Any] = lane,
                chosen_effort_status: str = effort_status,
            ) -> AsyncIterator[bytes]:
                stream_http_status = 200
                stream_err: str | None = None
                try:
                    yield head
                    async for rest_chunk in it:
                        if rest_chunk:
                            yield rest_chunk
                except (httpx.TimeoutException, httpx.RequestError) as exc:
                    stream_http_status = 502
                    stream_err = f"mid_stream_{type(exc).__name__}"
                    self._record_lane_failure(chosen_lane, stream_err)
                    yield (
                        b'data: {"error":{"message":"Upstream stream interrupted",'
                        b'"type":"stream_interrupted"}}\n\n'
                    )
                finally:
                    await cm.__aexit__(None, None, None)
                    latency_ms = (time.perf_counter() - start_total) * 1000.0
                    self._append_log(
                        model_requested=model_requested,
                        lane_id=chosen_lane["id"],
                        lane_name=chosen_lane["name"],
                        fallback_chain=fallback_chain,
                        http_status=stream_http_status,
                        latency_ms=latency_ms,
                        reasoning_effort=effort,
                        effort_status=chosen_effort_status,
                        stream=True,
                        error_summary=stream_err,
                    )

            return _stream_generator(), lane["id"], effort, effort_status, is_free_pool

        latency_ms = (time.perf_counter() - start_total) * 1000.0
        self._append_log(
            model_requested=model_requested,
            lane_id=None,
            lane_name=None,
            fallback_chain=fallback_chain,
            http_status=502,
            latency_ms=latency_ms,
            reasoning_effort=effort,
            effort_status="unsupported",
            stream=True,
            error_summary="All enabled lanes failed or are in cooldown (stream)",
        )
        raise AllLanesFailedError(
            "All enabled lanes failed or are in cooldown",
            fallback_chain=fallback_chain,
            status_code=502,
        )

    @staticmethod
    def _classify_http_limit(status_code: int, body_text: str) -> tuple[str, str]:
        low = body_text.lower()
        if status_code == 429 or any(
            k in low for k in ("rate limit", "rate_limit", "quota", "too many requests")
        ):
            return "rate_limit", f"Rate or session limit reached (HTTP {status_code})."
        if status_code in (400, 413) and any(
            k in low
            for k in (
                "context_length_exceeded",
                "maximum context length",
                "prompt too long",
                "token limit",
                "context window",
            )
        ):
            return "context_overflow", f"Context window exceeded (HTTP {status_code})."
        if status_code >= 500 or status_code == 0:
            return "lane_down", f"Lane unavailable (HTTP {status_code})."
        return "lane_down", f"Upstream rejected request (HTTP {status_code})."

    async def strict_chat_turn_events(
        self,
        *,
        session_id: str,
        messages: list[dict[str, Any]],
        model_id: str,
        lane_id: str,
        effort: str,
        max_tokens: int,
        privacy_mode: bool,
        estimated_tokens: int = 0,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a strict /chat turn; emit limit_reached instead of silent downgrade."""
        if self.db.get_setting("gateway_halted", "false") == "true":
            yield {
                "type": "limit_reached",
                "reason": "lane_down",
                "message": "Gateway is currently halted by operator.",
                "current_model": model_id,
                "current_lane": lane_id,
                "partial_content": "",
                "alternatives": [],
            }
            return

        lane = self.db.query_one("SELECT * FROM lanes WHERE id = ? AND enabled = 1", (lane_id,))
        if not lane:
            alts = recommend_alternatives(
                self.db,
                current_model=model_id,
                current_lane=lane_id,
                reason="lane_down",
                estimated_tokens=estimated_tokens,
                privacy_mode=privacy_mode,
            )
            yield {
                "type": "limit_reached",
                "reason": "lane_down",
                "message": f"Selected lane '{lane_id}' is disabled or missing.",
                "current_model": model_id,
                "current_lane": lane_id,
                "partial_content": "",
                "alternatives": alts,
            }
            return

        if self._is_privacy_blocked(lane, privacy_mode):
            alts = recommend_alternatives(
                self.db,
                current_model=model_id,
                current_lane=lane_id,
                reason="lane_down",
                estimated_tokens=estimated_tokens,
                privacy_mode=True,
            )
            yield {
                "type": "limit_reached",
                "reason": "lane_down",
                "message": "Privacy Mode (Local Only) blocks Public Free Pool lanes.",
                "current_model": model_id,
                "current_lane": lane_id,
                "partial_content": "",
                "alternatives": alts,
            }
            return

        available, skip_reason = self._is_lane_available(lane)
        if not available:
            alts = recommend_alternatives(
                self.db,
                current_model=model_id,
                current_lane=lane_id,
                reason="rate_limit",
                estimated_tokens=estimated_tokens,
                privacy_mode=privacy_mode,
            )
            yield {
                "type": "limit_reached",
                "reason": "rate_limit",
                "message": f"Lane '{lane_id}' is in cooldown ({skip_reason}).",
                "current_model": model_id,
                "current_lane": lane_id,
                "partial_content": "",
                "alternatives": alts,
            }
            return

        raw_payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
        }
        adapted, effort_status = adapt_payload_for_lane(
            raw_payload,
            lane,
            effort,
            explicit_request=True,
            model_override=model_id,
        )
        adapted = self._normalize_ofm_wire_payload(adapted, lane)
        url = f"{lane['base_url'].rstrip('/')}/chat/completions"
        headers = self._build_upstream_headers(lane, session_id=session_id)
        timeout = float(lane.get("timeout_seconds") or self.settings.default_lane_timeout_seconds)
        is_free_pool = bool(lane.get("is_public_free_pool"))

        yield {
            "type": "meta",
            "model": model_id,
            "lane_id": lane_id,
            "effort": effort,
            "effort_status": effort_status,
            "is_free_pool": is_free_pool,
        }

        start = time.perf_counter()
        try:
            async with self.client.stream(
                "POST", url, json=adapted, headers=headers, timeout=timeout
            ) as resp:
                if resp.status_code >= 400:
                    err_bytes = await resp.aread()
                    err_text = err_bytes.decode("utf-8", errors="replace")
                    reason, msg = self._classify_http_limit(resp.status_code, err_text)
                    if resp.status_code == 429 or resp.status_code >= 500:
                        self._record_lane_failure(lane, reason)
                    alts = recommend_alternatives(
                        self.db,
                        current_model=model_id,
                        current_lane=lane_id,
                        reason=reason,
                        estimated_tokens=estimated_tokens,
                        privacy_mode=privacy_mode,
                    )
                    yield {
                        "type": "limit_reached",
                        "reason": reason,
                        "message": msg,
                        "current_model": model_id,
                        "current_lane": lane_id,
                        "partial_content": "",
                        "alternatives": alts,
                    }
                    return

                content_type = resp.headers.get("content-type", "").lower()
                accumulated: list[str] = []
                finish_reason = "stop"
                prompt_tokens: int | None = None
                completion_tokens: int | None = None

                if "text/event-stream" in content_type or content_type == "":
                    buffer = ""
                    async for chunk in resp.aiter_text():
                        buffer += chunk
                        while "\n" in buffer:
                            line, buffer = buffer.split("\n", 1)
                            line = line.strip()
                            if not line.startswith("data:"):
                                continue
                            data_str = line.removeprefix("data:").strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                evt = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if "usage" in evt and isinstance(evt["usage"], dict):
                                prompt_tokens = evt["usage"].get("prompt_tokens")
                                completion_tokens = evt["usage"].get("completion_tokens")
                            choices = evt.get("choices") or []
                            if choices:
                                c0 = choices[0]
                                if c0.get("finish_reason"):
                                    finish_reason = str(c0["finish_reason"])
                                delta = (c0.get("delta") or {}).get("content")
                                if delta:
                                    accumulated.append(delta)
                                    yield {"type": "delta", "content": delta}
                else:
                    raw_json = json.loads((await resp.aread()).decode("utf-8"))
                    choices = raw_json.get("choices") or []
                    if choices:
                        c0 = choices[0]
                        if c0.get("finish_reason"):
                            finish_reason = str(c0["finish_reason"])
                        msg_obj = c0.get("message") or {}
                        text = msg_obj.get("content") or ""
                        if text:
                            accumulated.append(text)
                            yield {"type": "delta", "content": text}
                    usage = raw_json.get("usage") or {}
                    prompt_tokens = usage.get("prompt_tokens")
                    completion_tokens = usage.get("completion_tokens")

                full_text = "".join(accumulated)
                self._record_lane_success(lane_id)
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)

                if finish_reason == "length" or (not full_text.strip() and finish_reason == "stop"):
                    alts = recommend_alternatives(
                        self.db,
                        current_model=model_id,
                        current_lane=lane_id,
                        reason="output_length",
                        estimated_tokens=estimated_tokens,
                        privacy_mode=privacy_mode,
                    )
                    yield {
                        "type": "limit_reached",
                        "reason": "output_length",
                        "message": (
                            f"Output token ceiling hit on '{model_id}' "
                            f"(finish_reason={finish_reason})."
                        ),
                        "current_model": model_id,
                        "current_lane": lane_id,
                        "partial_content": full_text,
                        "alternatives": alts,
                    }
                    return

                yield {
                    "type": "done",
                    "content": full_text,
                    "finish_reason": finish_reason,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "latency_ms": latency_ms,
                    "effort_status": effort_status,
                    "is_free_pool": is_free_pool,
                }

        except (httpx.TimeoutException, httpx.RequestError) as exc:
            self._record_lane_failure(lane, f"network_{type(exc).__name__}")
            alts = recommend_alternatives(
                self.db,
                current_model=model_id,
                current_lane=lane_id,
                reason="lane_down",
                estimated_tokens=estimated_tokens,
                privacy_mode=privacy_mode,
            )
            yield {
                "type": "limit_reached",
                "reason": "lane_down",
                "message": f"Connection to '{lane_id}' failed ({type(exc).__name__}).",
                "current_model": model_id,
                "current_lane": lane_id,
                "partial_content": "",
                "alternatives": alts,
            }

