"""FastAPI REST endpoints and OpenAI-compatible /v1/* gateway routes."""

from __future__ import annotations

import hmac
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend.api_v2 import create_v2_router
from backend.config import Settings, is_loopback_url, read_env_secret
from backend.db import Database, utc_now_iso
from backend.model_tiers import (
    DEFAULT_MASCOT,
    VALID_MASCOTS,
    get_chat_models,
    recommend_alternatives,
)
from backend.reasoning import VALID_PROVIDER_TYPES, get_lane_effort_status, validate_effort
from backend.router_engine import AllLanesFailedError, GatewayHaltedError, RouterEngine
from backend.scheduler import SchedulerService
from backend.sync_watcher import SyncService
from backend.webhooks import WebhookService


class ReasoningUpdate(BaseModel):
    effort: str


class PrivacyModeUpdate(BaseModel):
    enabled: bool


class LaneCreate(BaseModel):
    id: str | None = None
    name: str
    priority: int = Field(default=10, ge=1, le=1000)
    enabled: bool = True
    provider_type: str = "generic_openai"
    base_url: str
    model_id: str
    api_key_env_var: str | None = None
    supports_reasoning_effort: bool = False
    is_public_free_pool: bool = False
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    cooldown_seconds: int = Field(default=30, ge=1, le=3600)


class LaneUpdate(BaseModel):
    name: str | None = None
    priority: int | None = Field(default=None, ge=1, le=1000)
    enabled: bool | None = None
    provider_type: str | None = None
    base_url: str | None = None
    model_id: str | None = None
    api_key_env_var: str | None = None
    supports_reasoning_effort: bool | None = None
    is_public_free_pool: bool | None = None
    timeout_seconds: float | None = Field(default=None, ge=1.0, le=300.0)
    cooldown_seconds: int | None = Field(default=None, ge=1, le=3600)


class LaneReorderRequest(BaseModel):
    lane_ids: list[str]


class WatchFolderCreate(BaseModel):
    path: str
    workspace_slug: str = "default"


class RescanRequest(BaseModel):
    dry_run: bool = False


class JobUpdate(BaseModel):
    interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    cron_expr: str | None = None


class SettingsUpdate(BaseModel):
    anythingllm_base_url: str | None = None
    anythingllm_workspace_slug: str | None = None


class RecommendAlternativesRequest(BaseModel):
    current_model: str
    current_lane: str | None = None
    reason: str = "rate_limit"
    estimated_tokens: int = 0
    privacy_mode: bool = False


class ChatSessionCreate(BaseModel):
    title: str = "New Chat"
    selected_model: str | None = None
    selected_lane: str | None = None
    mascot_id: str = DEFAULT_MASCOT
    reasoning_effort: str = "medium"
    max_tokens: int = Field(default=2048, ge=128, le=32768)
    privacy_mode: bool | None = None


class ChatSessionPatch(BaseModel):
    title: str | None = None
    selected_model: str | None = None
    selected_lane: str | None = None
    mascot_id: str | None = None
    reasoning_effort: str | None = None
    max_tokens: int | None = Field(default=None, ge=128, le=32768)
    privacy_mode: bool | None = None


class ChatSendRequest(BaseModel):
    content: str = ""
    action: str = "normal"  # normal | continue_truncated | compact_and_send


class ChatSwitchModelRequest(BaseModel):
    model_id: str
    lane_id: str


class EstimateTokensRequest(BaseModel):
    text: str = ""
    messages: list[dict[str, Any]] = Field(default_factory=list)


def _get_services(request: Request) -> dict[str, Any]:
    return request.app.state.services


async def verify_v1_bearer(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    """Optional constant-time bearer auth for /v1/* when GATEWAY_AUTH_TOKEN is configured."""
    settings: Settings = request.app.state.services["settings"]
    expected = settings.gateway_auth_token or read_env_secret("GATEWAY_AUTH_TOKEN")
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid Bearer token")


def create_api_router() -> APIRouter:
    router = APIRouter()

    # ------------------------------------------------------------------
    # Health & Overview
    # ------------------------------------------------------------------
    @router.get("/api/health")
    async def health(services: dict[str, Any] = Depends(_get_services)) -> dict[str, Any]:
        db: Database = services["db"]
        settings: Settings = services["settings"]
        return {
            "status": "ok",
            "bind": f"{settings.host}:{settings.port}",
            "gateway_halted": db.get_setting("gateway_halted", "false") == "true",
            "db_wal": db.is_wal_enabled(),
        }

    @router.get("/api/overview")
    async def overview(services: dict[str, Any] = Depends(_get_services)) -> dict[str, Any]:
        db: Database = services["db"]
        settings: Settings = services["settings"]
        lanes = db.query_all("SELECT * FROM lanes ORDER BY priority ASC, created_at ASC")
        recent_logs = db.query_all("SELECT * FROM request_logs ORDER BY timestamp DESC LIMIT 20")
        sync_counts_rows = db.query_all(
            "SELECT status, COUNT(*) AS count FROM sync_hashes GROUP BY status"
        )
        sync_counts = {row["status"]: row["count"] for row in sync_counts_rows}
        dlq_open = db.query_one(
            "SELECT COUNT(*) AS count FROM webhook_dlq WHERE status IN ('rejected', 'failed')"
        )
        jobs = db.query_all("SELECT * FROM jobs ORDER BY id ASC")
        return {
            "gateway": {
                "bind": f"{settings.host}:{settings.port}",
                "openai_base_url": f"http://{settings.host}:{settings.port}/v1",
                "halted": db.get_setting("gateway_halted", "false") == "true",
                "reasoning_effort": db.get_setting("reasoning_effort", "medium"),
                "privacy_mode": db.get_setting("privacy_mode", "false") == "true",
                "sync_paused": db.get_setting("sync_paused", "false") == "true",
            },
            "lanes": lanes,
            "recent_requests": recent_logs,
            "sync_counts": {
                "synced": sync_counts.get("synced", 0),
                "deduplicated": sync_counts.get("deduplicated", 0),
                "queued": sync_counts.get("queued", 0),
                "failed": sync_counts.get("failed", 0),
            },
            "jobs": jobs,
            "dlq_open_count": dlq_open["count"] if dlq_open else 0,
        }

    # ------------------------------------------------------------------
    # OpenAI-Compatible /v1/* Gateway
    # ------------------------------------------------------------------
    @router.get("/v1/models", dependencies=[Depends(verify_v1_bearer)])
    async def list_models(services: dict[str, Any] = Depends(_get_services)) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]
        return engine.list_models()

    @router.post("/v1/chat/completions", dependencies=[Depends(verify_v1_bearer)])
    async def chat_completions(
        request: Request,
        x_reasoning_effort: str | None = Header(default=None),
        x_block_public_free_pool: str | None = Header(default=None),
        x_clearlane_privacy_mode: str | None = Header(default=None),
        services: dict[str, Any] = Depends(_get_services),
    ) -> Response:
        engine: RouterEngine = services["router_engine"]
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body") from exc

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")

        block_public: bool | None = None
        priv_hdr = x_clearlane_privacy_mode or x_block_public_free_pool
        if priv_hdr is not None:
            block_public = priv_hdr.strip().lower() in ("1", "true", "yes")

        is_stream = bool(body.get("stream", False))
        try:
            if is_stream:
                (
                    stream_gen,
                    lane_id,
                    effort,
                    effort_status,
                    is_free_pool,
                ) = await engine.route_chat_completion_stream(
                    body=body,
                    header_effort=x_reasoning_effort,
                    block_public_free_pool=block_public,
                )
                return StreamingResponse(
                    stream_gen,
                    media_type="text/event-stream",
                    headers={
                        "X-Clearlane-Lane": lane_id,
                        "X-Clearlane-Effort": effort,
                        "X-Clearlane-Effort-Status": effort_status,
                        "X-Clearlane-Free-Pool": "true" if is_free_pool else "false",
                        "Cache-Control": "no-cache",
                    },
                )
            data, lane_id, effort, effort_status, is_free_pool = await engine.route_chat_completion(
                body=body,
                header_effort=x_reasoning_effort,
                block_public_free_pool=block_public,
            )
            return JSONResponse(
                content=data,
                headers={
                    "X-Clearlane-Lane": lane_id,
                    "X-Clearlane-Effort": effort,
                    "X-Clearlane-Effort-Status": effort_status,
                    "X-Clearlane-Free-Pool": "true" if is_free_pool else "false",
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayHaltedError as exc:
            return JSONResponse(
                status_code=503,
                content={"error": {"message": str(exc), "type": "gateway_halted"}},
            )
        except AllLanesFailedError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={
                    "error": {
                        "message": str(exc),
                        "type": "all_lanes_failed",
                        "fallback_chain": exc.fallback_chain,
                    }
                },
            )

    # ------------------------------------------------------------------
    # Reasoning Effort & Gateway Halt/Resume
    # ------------------------------------------------------------------
    @router.get("/api/reasoning")
    async def get_reasoning(services: dict[str, Any] = Depends(_get_services)) -> dict[str, str]:
        db: Database = services["db"]
        return {"effort": db.get_setting("reasoning_effort", "medium")}

    @router.put("/api/reasoning")
    async def set_reasoning(
        payload: ReasoningUpdate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, str]:
        db: Database = services["db"]
        try:
            effort = validate_effort(payload.effort)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        db.set_setting("reasoning_effort", effort)
        return {"effort": effort}

    @router.post("/api/gateway/halt")
    async def halt_gateway(services: dict[str, Any] = Depends(_get_services)) -> dict[str, bool]:
        db: Database = services["db"]
        db.set_setting("gateway_halted", "true")
        return {"halted": True}

    @router.post("/api/gateway/resume")
    async def resume_gateway(services: dict[str, Any] = Depends(_get_services)) -> dict[str, bool]:
        db: Database = services["db"]
        db.set_setting("gateway_halted", "false")
        return {"halted": False}

    @router.put("/api/privacy-mode")
    async def set_privacy_mode(
        payload: PrivacyModeUpdate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, bool]:
        db: Database = services["db"]
        db.set_setting("privacy_mode", "true" if payload.enabled else "false")
        return {"privacy_mode": payload.enabled}

    # ------------------------------------------------------------------
    # Lanes Management
    # ------------------------------------------------------------------
    @router.get("/api/lanes")
    async def get_lanes(services: dict[str, Any] = Depends(_get_services)) -> list[dict[str, Any]]:
        engine: RouterEngine = services["router_engine"]
        lanes = engine.get_ordered_lanes(enabled_only=False)
        return [{**lane, "effort_status": get_lane_effort_status(lane)} for lane in lanes]

    @router.post("/api/lanes", status_code=201)
    async def create_lane(
        payload: LaneCreate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        if payload.provider_type not in VALID_PROVIDER_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"provider_type must be one of {VALID_PROVIDER_TYPES}",
            )
        lane_id = payload.id or f"lane-{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        db.execute(
            """
            INSERT INTO lanes (
                id, name, priority, enabled, provider_type, base_url, model_id,
                api_key_env_var, supports_reasoning_effort, is_public_free_pool,
                timeout_seconds, cooldown_seconds, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lane_id,
                payload.name,
                payload.priority,
                1 if payload.enabled else 0,
                payload.provider_type,
                payload.base_url.rstrip("/"),
                payload.model_id,
                payload.api_key_env_var or None,
                1 if payload.supports_reasoning_effort else 0,
                1 if payload.is_public_free_pool else 0,
                payload.timeout_seconds,
                payload.cooldown_seconds,
                now,
                now,
            ),
        )
        return db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,)) or {}

    @router.put("/api/lanes/{lane_id}")
    async def update_lane(
        lane_id: str,
        payload: LaneUpdate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        existing = db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))
        if not existing:
            raise HTTPException(status_code=404, detail="Lane not found")

        updates: dict[str, Any] = {}
        data = payload.model_dump(exclude_unset=True)
        if "provider_type" in data and data["provider_type"] not in VALID_PROVIDER_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"provider_type must be one of {VALID_PROVIDER_TYPES}",
            )
        for key, val in data.items():
            if key in ("enabled", "supports_reasoning_effort", "is_public_free_pool") and (
                val is not None
            ):
                updates[key] = 1 if val else 0
            elif key == "base_url" and val is not None:
                updates[key] = val.rstrip("/")
            else:
                updates[key] = val

        if updates:
            updates["updated_at"] = utc_now_iso()
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            db.execute(
                f"UPDATE lanes SET {set_clause} WHERE id = ?",
                (*updates.values(), lane_id),
            )
        return db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,)) or {}

    @router.delete("/api/lanes/{lane_id}")
    async def delete_lane(
        lane_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, bool]:
        db: Database = services["db"]
        deleted = db.execute("DELETE FROM lanes WHERE id = ?", (lane_id,))
        if deleted == 0:
            raise HTTPException(status_code=404, detail="Lane not found")
        return {"deleted": True}

    @router.post("/api/lanes/reorder")
    async def reorder_lanes(
        payload: LaneReorderRequest,
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        now = utc_now_iso()
        for idx, lane_id in enumerate(payload.lane_ids, start=1):
            db.execute(
                "UPDATE lanes SET priority = ?, updated_at = ? WHERE id = ?",
                (idx, now, lane_id),
            )
        return db.query_all("SELECT * FROM lanes ORDER BY priority ASC, created_at ASC")

    @router.post("/api/lanes/{lane_id}/reset-breaker")
    async def reset_lane_breaker(
        lane_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]
        lane = engine.reset_breaker(lane_id)
        if not lane:
            raise HTTPException(status_code=404, detail="Lane not found")
        return lane

    @router.post("/api/lanes/{lane_id}/probe")
    async def probe_lane(
        lane_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]
        try:
            return await engine.probe_lane(lane_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/lanes/{lane_id}/sync-models")
    async def sync_lane_models(
        lane_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]
        try:
            return await engine.sync_lane_models(lane_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/ofm/status")
    async def get_ofm_status(
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]
        return await engine.get_ofm_status()

    # ------------------------------------------------------------------
    # Folder Sync & SHA-256 Dedupe
    # ------------------------------------------------------------------
    @router.get("/api/sync/folders")
    async def list_sync_folders(
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        sync_service: SyncService = services["sync_service"]
        folders = db.query_all("SELECT * FROM watched_folders ORDER BY created_at DESC")
        return {"paused": sync_service.is_paused(), "folders": folders}

    @router.post("/api/sync/folders", status_code=201)
    async def add_sync_folder(
        payload: WatchFolderCreate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        sync_service: SyncService = services["sync_service"]
        try:
            return sync_service.add_folder(payload.path, payload.workspace_slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/sync/folders/{folder_id}")
    async def delete_sync_folder(
        folder_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, bool]:
        sync_service: SyncService = services["sync_service"]
        if not sync_service.remove_folder(folder_id):
            raise HTTPException(status_code=404, detail="Watched folder not found")
        return {"deleted": True}

    @router.post("/api/sync/pause")
    async def pause_sync(services: dict[str, Any] = Depends(_get_services)) -> dict[str, bool]:
        sync_service: SyncService = services["sync_service"]
        sync_service.set_paused(True)
        return {"paused": True}

    @router.post("/api/sync/resume")
    async def resume_sync(services: dict[str, Any] = Depends(_get_services)) -> dict[str, bool]:
        sync_service: SyncService = services["sync_service"]
        sync_service.set_paused(False)
        return {"paused": False}

    @router.post("/api/sync/rescan")
    async def rescan_sync(
        payload: RescanRequest | None = None,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        sync_service: SyncService = services["sync_service"]
        dry_run = payload.dry_run if payload else False
        return await sync_service.rescan_all(dry_run=dry_run)

    @router.get("/api/sync/files")
    async def list_sync_files(
        status: str | None = None,
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        if status:
            return db.query_all(
                "SELECT * FROM sync_hashes WHERE status = ? ORDER BY last_seen_at DESC LIMIT 200",
                (status,),
            )
        return db.query_all("SELECT * FROM sync_hashes ORDER BY last_seen_at DESC LIMIT 200")

    # ------------------------------------------------------------------
    # Scheduled Jobs (APScheduler)
    # ------------------------------------------------------------------
    @router.get("/api/jobs")
    async def list_jobs(services: dict[str, Any] = Depends(_get_services)) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all("SELECT * FROM jobs ORDER BY id ASC")

    @router.post("/api/jobs/{job_id}/run")
    async def run_job_now(
        job_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        scheduler: SchedulerService = services["scheduler"]
        try:
            return await scheduler.run_now(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/jobs/{job_id}/pause")
    async def pause_job(
        job_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        scheduler: SchedulerService = services["scheduler"]
        return scheduler.pause_job(job_id)

    @router.post("/api/jobs/{job_id}/resume")
    async def resume_job(
        job_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        scheduler: SchedulerService = services["scheduler"]
        return scheduler.resume_job(job_id)

    @router.post("/api/jobs/{job_id}/halt")
    async def halt_job(
        job_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        scheduler: SchedulerService = services["scheduler"]
        return scheduler.halt_job(job_id)

    @router.put("/api/jobs/{job_id}")
    async def update_job(
        job_id: str,
        payload: JobUpdate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        scheduler: SchedulerService = services["scheduler"]
        try:
            return scheduler.update_schedule(
                job_id,
                interval_seconds=payload.interval_seconds,
                cron_expr=payload.cron_expr,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/jobs/{job_id}/runs")
    async def list_job_runs(
        job_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all(
            "SELECT * FROM job_runs WHERE job_id = ? ORDER BY started_at DESC LIMIT 50",
            (job_id,),
        )

    # ------------------------------------------------------------------
    # Webhooks & DLQ
    # ------------------------------------------------------------------
    @router.post("/api/webhooks/trigger")
    async def trigger_webhook(
        request: Request,
        x_signature_256: str | None = Header(default=None),
        x_timestamp: str | None = Header(default=None),
        services: dict[str, Any] = Depends(_get_services),
    ) -> JSONResponse:
        webhooks: WebhookService = services["webhooks"]
        raw_body = await request.body()
        status_code, body = await webhooks.handle_trigger(
            raw_body=raw_body,
            signature_header=x_signature_256,
            timestamp_header=x_timestamp,
        )
        return JSONResponse(status_code=status_code, content=body)

    @router.get("/api/webhooks/dlq")
    async def list_webhook_dlq(
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all("SELECT * FROM webhook_dlq ORDER BY created_at DESC LIMIT 100")

    @router.post("/api/webhooks/dlq/{dlq_id}/replay")
    async def replay_webhook_dlq(
        dlq_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        webhooks: WebhookService = services["webhooks"]
        try:
            return await webhooks.replay_dlq(dlq_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Settings & Diagnostics (Strict Secret Redaction)
    # ------------------------------------------------------------------
    @router.get("/api/settings")
    async def get_settings(services: dict[str, Any] = Depends(_get_services)) -> dict[str, Any]:
        db: Database = services["db"]
        settings: Settings = services["settings"]
        return {
            "bind": f"{settings.host}:{settings.port}",
            "openai_base_url": f"http://{settings.host}:{settings.port}/v1",
            "cors_origins": settings.cors_origins,
            "anythingllm_base_url": db.get_setting(
                "anythingllm_base_url", settings.anythingllm_base_url
            ),
            "anythingllm_workspace_slug": db.get_setting(
                "anythingllm_workspace_slug", settings.anythingllm_workspace_slug
            ),
            "anythingllm_upload_endpoint": settings.anythingllm_upload_endpoint,
            "ofm_base_url": settings.ofm_base_url,
            "ofm_is_loopback": is_loopback_url(settings.ofm_base_url),
            "max_sync_file_size_mb": settings.max_sync_file_size_mb,
            "db_path": str(db.db_path),
            "db_size_bytes": db.db_size_bytes(),
            "db_wal": db.is_wal_enabled(),
            "secrets": settings.secret_presence(),
        }

    @router.put("/api/settings")
    async def update_settings(
        payload: SettingsUpdate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        if payload.anythingllm_base_url is not None:
            db.set_setting("anythingllm_base_url", payload.anythingllm_base_url.rstrip("/"))
        if payload.anythingllm_workspace_slug is not None:
            db.set_setting("anythingllm_workspace_slug", payload.anythingllm_workspace_slug.strip())
        return await get_settings(services)

    # ------------------------------------------------------------------
    # Built-in /chat Chatbot & Same-Power Recommender
    # ------------------------------------------------------------------
    @router.get("/api/chat/models")
    async def list_chat_models(
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return get_chat_models(db)

    @router.post("/api/chat/recommend-alternatives")
    async def recommend_chat_alternatives(
        payload: RecommendAlternativesRequest,
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return recommend_alternatives(
            db,
            current_model=payload.current_model,
            current_lane=payload.current_lane,
            reason=payload.reason,
            estimated_tokens=payload.estimated_tokens,
            privacy_mode=payload.privacy_mode,
        )

    @router.post("/api/chat/estimate-tokens")
    async def estimate_chat_tokens(payload: EstimateTokensRequest) -> dict[str, int]:
        total_chars = len(payload.text)
        for m in payload.messages:
            total_chars += len(str(m.get("content", ""))) + 16
        return {"estimated_tokens": max(1, total_chars // 4) if total_chars > 0 else 0}

    @router.get("/api/chat/sessions")
    async def list_chat_sessions(
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all("SELECT * FROM chat_sessions ORDER BY updated_at DESC LIMIT 50")

    @router.post("/api/chat/sessions", status_code=201)
    async def create_chat_session(
        payload: ChatSessionCreate,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        if payload.mascot_id not in VALID_MASCOTS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid mascot_id '{payload.mascot_id}'. Must be one of {VALID_MASCOTS}.",
            )
        try:
            effort = validate_effort(payload.reasoning_effort)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        models = get_chat_models(db)
        privacy = (
            payload.privacy_mode
            if payload.privacy_mode is not None
            else (db.get_setting("privacy_mode", "false") == "true")
        )
        default_item = next(
            (m for m in models if not (privacy and m["is_public_free_pool"])),
            models[0] if models else {"model_id": "llama3.2:latest", "lane_id": "ollama-local"},
        )
        sel_model = payload.selected_model or default_item["model_id"]
        sel_lane = payload.selected_lane or default_item["lane_id"]
        sid = str(uuid.uuid4())
        now = utc_now_iso()
        db.execute(
            """
            INSERT INTO chat_sessions (
                id, title, selected_model, selected_lane, mascot_id,
                reasoning_effort, max_tokens, privacy_mode, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                payload.title.strip() or "New Chat",
                sel_model,
                sel_lane,
                payload.mascot_id,
                effort,
                payload.max_tokens,
                1 if privacy else 0,
                now,
                now,
            ),
        )
        return db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (sid,)) or {}

    @router.patch("/api/chat/sessions/{session_id}")
    async def patch_chat_session(
        session_id: str,
        payload: ChatSessionPatch,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        existing = db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
        if not existing:
            raise HTTPException(status_code=404, detail="Chat session not found")

        data = payload.model_dump(exclude_unset=True)
        updates: dict[str, Any] = {}
        if "mascot_id" in data and data["mascot_id"] not in VALID_MASCOTS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid mascot_id '{data['mascot_id']}'. Must be one of {VALID_MASCOTS}.",
            )
        if "reasoning_effort" in data and data["reasoning_effort"] is not None:
            try:
                data["reasoning_effort"] = validate_effort(data["reasoning_effort"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        for k, v in data.items():
            if k == "privacy_mode" and v is not None:
                updates[k] = 1 if v else 0
            else:
                updates[k] = v
        if updates:
            updates["updated_at"] = utc_now_iso()
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            db.execute(
                f"UPDATE chat_sessions SET {set_clause} WHERE id = ?",
                (*updates.values(), session_id),
            )
        return db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)) or {}

    @router.delete("/api/chat/sessions/{session_id}")
    async def delete_chat_session(
        session_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, bool]:
        db: Database = services["db"]
        deleted = db.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
        if deleted == 0:
            raise HTTPException(status_code=404, detail="Chat session not found")
        return {"deleted": True}

    @router.get("/api/chat/sessions/{session_id}/messages")
    async def list_chat_messages(
        session_id: str,
        services: dict[str, Any] = Depends(_get_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all(
            "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC",
            (session_id,),
        )

    @router.post("/api/chat/sessions/{session_id}/switch-model")
    async def switch_chat_model(
        session_id: str,
        payload: ChatSwitchModelRequest,
        services: dict[str, Any] = Depends(_get_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        existing = db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
        if not existing:
            raise HTTPException(status_code=404, detail="Chat session not found")
        db.execute(
            """
            UPDATE chat_sessions
            SET selected_model = ?, selected_lane = ?, updated_at = ?
            WHERE id = ?
            """,
            (payload.model_id, payload.lane_id, utc_now_iso(), session_id),
        )
        return db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)) or {}

    @router.post("/api/chat/sessions/{session_id}/send")
    async def send_chat_message(
        session_id: str,
        payload: ChatSendRequest,
        services: dict[str, Any] = Depends(_get_services),
    ) -> StreamingResponse:
        db: Database = services["db"]
        engine: RouterEngine = services["router_engine"]
        session = db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
        if not session:
            raise HTTPException(status_code=404, detail="Chat session not found")

        now = utc_now_iso()
        if payload.action == "normal" and payload.content.strip():
            db.execute(
                """
                INSERT INTO chat_messages (
                    id, session_id, role, content, status, created_at
                ) VALUES (?, ?, 'user', ?, 'ok', ?)
                """,
                (str(uuid.uuid4()), session_id, payload.content.strip(), now),
            )
            if session["title"] == "New Chat":
                short_title = payload.content.strip().splitlines()[0][:48]
                db.execute(
                    "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                    (short_title, now, session_id),
                )

        history = db.query_all(
            "SELECT role, content, status FROM chat_messages WHERE session_id = ? "
            "ORDER BY created_at ASC",
            (session_id,),
        )

        if payload.action == "compact_and_send":
            # Keep first system-like context + compact summary of earlier turns + last 4 turns
            tail = history[-4:] if len(history) > 4 else history
            older = history[:-4] if len(history) > 4 else []
            wire_messages: list[dict[str, str]] = []
            if older:
                recap_lines = [
                    f"- {m['role']}: {m['content'][:160].replace(chr(10), ' ')}" for m in older[-8:]
                ]
                wire_messages.append(
                    {
                        "role": "system",
                        "content": "Compacted conversation recap:\n" + "\n".join(recap_lines),
                    }
                )
            wire_messages.extend({"role": m["role"], "content": m["content"]} for m in tail)
        elif payload.action == "continue_truncated":
            wire_messages = [{"role": m["role"], "content": m["content"]} for m in history]
            wire_messages.append(
                {
                    "role": "user",
                    "content": (
                        "Please continue your previous response seamlessly from where it left off."
                    ),
                }
            )
        else:
            wire_messages = [{"role": m["role"], "content": m["content"]} for m in history]

        est_tokens = max(1, sum(len(m["content"]) for m in wire_messages) // 4)
        privacy_mode = bool(session.get("privacy_mode")) or (
            db.get_setting("privacy_mode", "false") == "true"
        )

        async def _sse() -> AsyncIterator[bytes]:
            meta_info: dict[str, Any] = {}
            async for evt in engine.strict_chat_turn_events(
                session_id=session_id,
                messages=wire_messages,
                model_id=session["selected_model"],
                lane_id=session["selected_lane"],
                effort=session["reasoning_effort"],
                max_tokens=int(session["max_tokens"]),
                privacy_mode=privacy_mode,
                estimated_tokens=est_tokens,
            ):
                if evt["type"] == "meta":
                    meta_info = evt
                elif evt["type"] == "done":
                    db.execute(
                        """
                        INSERT INTO chat_messages (
                            id, session_id, role, content, model_used, lane_used,
                            is_free_pool, effort_status, prompt_tokens, completion_tokens,
                            finish_reason, status, created_at
                        ) VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            session_id,
                            evt["content"],
                            meta_info.get("model", session["selected_model"]),
                            meta_info.get("lane_id", session["selected_lane"]),
                            1 if evt.get("is_free_pool") else 0,
                            evt.get("effort_status", "applied"),
                            evt.get("prompt_tokens"),
                            evt.get("completion_tokens"),
                            evt.get("finish_reason", "stop"),
                            utc_now_iso(),
                        ),
                    )
                    db.execute(
                        "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                        (utc_now_iso(), session_id),
                    )
                elif evt["type"] == "limit_reached" and evt.get("partial_content"):
                    db.execute(
                        """
                        INSERT INTO chat_messages (
                            id, session_id, role, content, model_used, lane_used,
                            is_free_pool, effort_status, finish_reason, status, created_at
                        ) VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, 'length', 'truncated', ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            session_id,
                            evt["partial_content"],
                            meta_info.get("model", session["selected_model"]),
                            meta_info.get("lane_id", session["selected_lane"]),
                            1 if meta_info.get("is_free_pool") else 0,
                            meta_info.get("effort_status", "applied"),
                            utc_now_iso(),
                        ),
                    )

                yield f"data: {json.dumps(evt)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return StreamingResponse(
            _sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    router.include_router(create_v2_router())
    return router
