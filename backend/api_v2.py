"""Phase 1-3 extended API routes: Arena, Workspaces, RAG, Router Rules, Agents, MCP, Flows, Auth."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend.agents import run_agent_loop
from backend.backup import export_secret_free_backup, import_secret_free_backup
from backend.config import Settings
from backend.db import Database, utc_now_iso
from backend.exports import export_chat_bytes
from backend.flow_engine import run_flow
from backend.mcp_manager import McpManager
from backend.memories import add_memory, list_memories
from backend.model_router_rules import create_router_with_rule, evaluate_router
from backend.ollama_manager import (
    delete_ollama_model,
    list_ollama_models,
    pull_ollama_model_stream,
    refresh_ollama_lane_catalog,
)
from backend.rag_engine import RagEngine
from backend.router_engine import RouterEngine
from backend.scraper import SSRFBlockedError, fetch_url_markdown
from backend.security_auth import (
    ALL_PERMISSIONS,
    check_embed_origin_and_rate,
    create_role_with_escalation_check,
    create_user_account,
    generate_scoped_api_key,
    get_session_secret,
    sign_session_cookie,
    verify_password,
    verify_scoped_api_key,
    verify_session_cookie,
)
from backend.telegram_bridge import TelegramBridge
from backend.voice import create_meeting_from_transcript, get_meeting_detail, transcribe_audio_bytes
from backend.web_search import PrivacyModeSearchBlockedError, search_web
from backend.workspaces import create_workspace, fork_thread, list_workspaces, rate_message


class ArenaRunRequest(BaseModel):
    prompt: str
    model_a: str
    lane_a: str
    model_b: str
    lane_b: str
    effort: str = "medium"


class ArenaVoteRequest(BaseModel):
    prompt: str
    model_a: str
    lane_a: str
    model_b: str
    lane_b: str
    winner: str
    latency_a_ms: float | None = None
    latency_b_ms: float | None = None


class WorkspaceCreate(BaseModel):
    name: str
    slug: str | None = None
    system_prompt: str = ""
    chat_mode: str = "chat"
    rag_top_k: int = 4
    rag_min_score: float = 0.0
    router_id: str | None = None


class WorkspacePatch(BaseModel):
    name: str | None = None
    system_prompt: str | None = None
    chat_mode: str | None = None
    rag_top_k: int | None = None
    rag_min_score: float | None = None
    router_id: str | None = None


class ScrapeRequest(BaseModel):
    urls: list[str]
    allow_loopback_for_test: bool = False


class SearchQueryRequest(BaseModel):
    query: str
    top_k: int = 4
    min_score: float = 0.0


class ForkRequest(BaseModel):
    up_to_message_id: str | None = None
    title: str | None = None


class RateRequest(BaseModel):
    rating: int


class MemoryCreate(BaseModel):
    content: str
    workspace_id: str | None = None
    source_message_id: str | None = None


class PromptCreate(BaseModel):
    command: str
    title: str
    template: str
    workspace_id: str | None = None


class WebSearchRequest(BaseModel):
    query: str
    max_results: int = 5
    privacy_mode: bool = False
    allow_web_search_in_privacy: bool = False


class RouterCreate(BaseModel):
    name: str
    sticky_thread: bool = True
    classifier_lane_id: str | None = None


class RouterRuleCreate(BaseModel):
    name: str
    priority: int = 1
    match_mode: str = "ALL"
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    intent_prompt: str | None = None
    target_lane_id: str
    target_model_id: str


class RouterSimulateRequest(BaseModel):
    prompt: str
    estimated_tokens: int = 0
    has_image_attachment: bool = False
    privacy_mode: bool = False
    now_hhmm: str | None = None


class AgentRunRequest(BaseModel):
    query: str
    workspace_id: str = "default"
    lane_id: str = "ollama-local"
    model_id: str = "llama3.2:latest"
    privacy_mode: bool = False
    max_steps: int = Field(default=6, ge=1, le=12)
    pinned_tools: list[str] = Field(default_factory=list)


class McpServerCreate(BaseModel):
    name: str
    transport: str = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    timeout_s: int = 60
    forward_identity: bool = False


class ToolToggleRequest(BaseModel):
    enabled: bool


class FlowCreate(BaseModel):
    name: str
    description: str = ""
    expose_as_tool: bool = False
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)


class FlowRunRequest(BaseModel):
    input_vars: dict[str, Any] = Field(default_factory=dict)
    allow_loopback_http: bool = False


class MeetingCreate(BaseModel):
    title: str
    transcript: str
    audio_filename: str | None = None


class ActionItemPatch(BaseModel):
    completed: bool


class OllamaPullRequest(BaseModel):
    name: str


class LoginRequest(BaseModel):
    username: str
    password: str


class RoleCreate(BaseModel):
    name: str
    permissions: list[str]


class UserCreate(BaseModel):
    username: str
    password: str
    role_id: str


class ApiKeyCreate(BaseModel):
    name: str
    scopes: list[str]
    workspace_allowlist: list[str] = Field(default_factory=list)


class EmbedCreate(BaseModel):
    workspace_id: str = "default"
    title: str = "Clearlane Widget"
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://127.0.0.1:18900"])
    threads_enabled: bool = True
    rate_limit_rpm: int = 30


class EmbedChatRequest(BaseModel):
    message: str


class PricingUpdate(BaseModel):
    input_per_1m: float = 0.0
    output_per_1m: float = 0.0


def _services(request: Request) -> dict[str, Any]:
    return request.app.state.services


def _actor_permissions(request: Request, db: Database, settings: Settings) -> set[str]:
    if not settings.enable_multi_user:
        return set(ALL_PERMISSIONS)
    cookie = request.cookies.get("clearlane_session")
    if not cookie:
        raise HTTPException(status_code=401, detail="Authentication required in multi-user mode")
    claims = verify_session_cookie(cookie, get_session_secret(settings))
    if not claims:
        raise HTTPException(status_code=401, detail="Invalid session cookie")
    role = db.query_one("SELECT permissions_json FROM roles WHERE id = ?", (claims["rid"],))
    if not role:
        return set()
    return set(json.loads(role["permissions_json"]))


def create_v2_router() -> APIRouter:
    r = APIRouter()

    # ------------------------------------------------------------------
    # Phase 1: Side-by-Side Model Arena
    # ------------------------------------------------------------------
    @r.post("/api/arena/run")
    async def arena_run(
        payload: ArenaRunRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        engine: RouterEngine = services["router_engine"]

        async def _call(lane_id: str, model_id: str) -> dict[str, Any]:
            t0 = time.perf_counter()
            try:
                data, used_lane, effort, eff_st, free_pool = await engine.route_chat_completion(
                    body={
                        "model": f"{lane_id}/{model_id}",
                        "reasoning_effort": payload.effort,
                        "messages": [{"role": "user", "content": payload.prompt}],
                    }
                )
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
                return {
                    "ok": True,
                    "lane_id": used_lane,
                    "model_id": model_id,
                    "content": content,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "effort": effort,
                    "effort_status": eff_st,
                    "is_free_pool": free_pool,
                    "usage": data.get("usage") or {},
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "lane_id": lane_id,
                    "model_id": model_id,
                    "error": f"{type(exc).__name__}: {exc}",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        res_a, res_b = await asyncio.gather(
            _call(payload.lane_a, payload.model_a),
            _call(payload.lane_b, payload.model_b),
        )
        return {"a": res_a, "b": res_b}

    @r.post("/api/arena/vote", status_code=201)
    async def arena_vote(
        payload: ArenaVoteRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        if payload.winner not in ("a", "b", "tie"):
            raise HTTPException(status_code=400, detail="winner must be a, b, or tie")
        vid = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO arena_votes (
                id, prompt, model_a, lane_a, model_b, lane_b, winner,
                latency_a_ms, latency_b_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                vid,
                payload.prompt[:500],
                payload.model_a,
                payload.lane_a,
                payload.model_b,
                payload.lane_b,
                payload.winner,
                payload.latency_a_ms,
                payload.latency_b_ms,
                utc_now_iso(),
            ),
        )
        return db.query_one("SELECT * FROM arena_votes WHERE id = ?", (vid,)) or {}

    @r.get("/api/arena/votes")
    async def list_arena_votes(
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        db: Database = services["db"]
        return db.query_all("SELECT * FROM arena_votes ORDER BY created_at DESC LIMIT 50")

    # ------------------------------------------------------------------
    # Phase 2: Workspaces, Documents, RAG, Scraper, Fork, Rating, Exports
    # ------------------------------------------------------------------
    @r.get("/api/workspaces")
    async def get_workspaces(
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        return list_workspaces(services["db"])

    @r.post("/api/workspaces", status_code=201)
    async def post_workspace(
        payload: WorkspaceCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return create_workspace(
            services["db"],
            name=payload.name,
            slug=payload.slug,
            system_prompt=payload.system_prompt,
            chat_mode=payload.chat_mode,
            rag_top_k=payload.rag_top_k,
            rag_min_score=payload.rag_min_score,
            router_id=payload.router_id,
        )

    @r.patch("/api/workspaces/{ws_id}")
    async def patch_workspace(
        ws_id: str,
        payload: WorkspacePatch,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        data = payload.model_dump(exclude_unset=True)
        if data:
            data["updated_at"] = utc_now_iso()
            cols = ", ".join(f"{k} = ?" for k in data)
            db.execute(f"UPDATE workspaces SET {cols} WHERE id = ?", (*data.values(), ws_id))
        ws = db.query_one("SELECT * FROM workspaces WHERE id = ?", (ws_id,))
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return ws

    @r.delete("/api/workspaces/{ws_id}")
    async def del_workspace(
        ws_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        if ws_id == "default":
            raise HTTPException(status_code=400, detail="Cannot delete default workspace")
        deleted = services["db"].execute("DELETE FROM workspaces WHERE id = ?", (ws_id,))
        if deleted == 0:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return {"deleted": True}

    @r.get("/api/workspaces/{ws_id}/documents")
    async def list_workspace_docs(
        ws_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        return services["db"].query_all(
            "SELECT * FROM workspace_documents WHERE workspace_id = ? ORDER BY created_at DESC",
            (ws_id,),
        )

    @r.post("/api/workspaces/{ws_id}/upload", status_code=201)
    async def upload_workspace_doc(
        ws_id: str,
        file: UploadFile = File(...),
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        rag: RagEngine = services["rag_engine"]
        raw = await file.read()
        fname = file.filename or "document.txt"
        return await rag.ingest_bytes(
            workspace_id=ws_id,
            doc_key=f"upload:{fname}",
            filename=fname,
            raw_bytes=raw,
            source_type="upload",
        )

    @r.post("/api/workspaces/{ws_id}/scrape")
    async def scrape_into_workspace(
        ws_id: str,
        payload: ScrapeRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        rag: RagEngine = services["rag_engine"]
        engine: RouterEngine = services["router_engine"]
        ingested: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for url in payload.urls:
            try:
                res = await fetch_url_markdown(
                    url,
                    http_client=engine.client,
                    allow_loopback_for_test=payload.allow_loopback_for_test,
                )
                doc = await rag.ingest_bytes(
                    workspace_id=ws_id,
                    doc_key=f"web:{res['url']}",
                    filename=f"{res['url'].split('/')[-1] or 'page'}.md",
                    raw_bytes=res["markdown"].encode("utf-8"),
                    source_type="web",
                    source_path_or_url=res["url"],
                )
                ingested.append(doc)
            except SSRFBlockedError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                errors.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
        return {"ingested": ingested, "errors": errors}

    @r.patch("/api/workspaces/{ws_id}/documents/{doc_id}/pin")
    async def pin_workspace_doc(
        ws_id: str,
        doc_id: str,
        pinned: bool = True,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        db.execute(
            """
            UPDATE workspace_documents
            SET pinned = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (1 if pinned else 0, utc_now_iso(), doc_id, ws_id),
        )
        return db.query_one("SELECT * FROM workspace_documents WHERE id = ?", (doc_id,)) or {}

    @r.delete("/api/workspaces/{ws_id}/documents/{doc_id}")
    async def delete_workspace_doc(
        ws_id: str,
        doc_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        rag: RagEngine = services["rag_engine"]
        doc = db.query_one(
            "SELECT doc_key FROM workspace_documents WHERE id = ? AND workspace_id = ?",
            (doc_id, ws_id),
        )
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        removed = rag.delete_document_vectors(ws_id, doc["doc_key"])
        return {"deleted": True, "chunks_removed": removed}

    @r.post("/api/workspaces/{ws_id}/search")
    async def search_workspace(
        ws_id: str,
        payload: SearchQueryRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        rag: RagEngine = services["rag_engine"]
        return await rag.search(
            workspace_id=ws_id,
            query=payload.query,
            top_k=payload.top_k,
            min_score=payload.min_score,
        )

    @r.post("/api/rag/compact")
    async def compact_rag(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        rag: RagEngine = services["rag_engine"]
        res = rag.compact_vector_store()
        return {**res, **rag.backend_info()}

    @r.post("/api/chat/sessions/{session_id}/fork", status_code=201)
    async def fork_chat_session(
        session_id: str,
        payload: ForkRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        try:
            return fork_thread(
                services["db"],
                session_id=session_id,
                up_to_message_id=payload.up_to_message_id,
                title=payload.title,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @r.post("/api/chat/messages/{message_id}/rate")
    async def rate_chat_message(
        message_id: str,
        payload: RateRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        try:
            return rate_message(services["db"], message_id, payload.rating)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @r.get("/api/chat/sessions/{session_id}/export")
    async def export_chat(
        session_id: str,
        format: str = "md",
        services: dict[str, Any] = Depends(_services),
    ) -> Response:
        db: Database = services["db"]
        sess = db.query_one("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        msgs = db.query_all(
            "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC",
            (session_id,),
        )
        try:
            blob, mime, ext = export_chat_bytes(session=sess, messages=msgs, fmt=format)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=blob,
            media_type=mime,
            headers={"Content-Disposition": f'attachment; filename="clearlane-chat.{ext}"'},
        )

    # Memories & Prompt Templates
    @r.get("/api/memories")
    async def get_memories(
        workspace_id: str | None = None,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        return list_memories(services["db"], workspace_id=workspace_id)

    @r.post("/api/memories", status_code=201)
    async def post_memory(
        payload: MemoryCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return add_memory(
            services["db"],
            content=payload.content,
            workspace_id=payload.workspace_id,
            source_message_id=payload.source_message_id,
        )

    @r.delete("/api/memories/{memory_id}")
    async def del_memory(
        memory_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        services["db"].execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return {"deleted": True}

    @r.get("/api/prompts")
    async def get_prompts(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM prompt_templates ORDER BY command ASC")

    @r.post("/api/prompts", status_code=201)
    async def post_prompt(
        payload: PromptCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        pid = str(uuid.uuid4())
        cmd = payload.command.strip().lstrip("/")
        services["db"].execute(
            """
            INSERT INTO prompt_templates (id, command, title, template, workspace_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                cmd,
                payload.title.strip(),
                payload.template,
                payload.workspace_id,
                utc_now_iso(),
            ),
        )
        return services["db"].query_one("SELECT * FROM prompt_templates WHERE id = ?", (pid,)) or {}

    @r.post("/api/search/web")
    async def live_web_search(
        payload: WebSearchRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        try:
            return await search_web(
                query=payload.query,
                settings=services["settings"],
                max_results=payload.max_results,
                privacy_mode=payload.privacy_mode,
                allow_web_search_in_privacy=payload.allow_web_search_in_privacy,
                http_client=services["router_engine"].client,
            )
        except PrivacyModeSearchBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @r.post("/v1/images/generations")
    async def image_generations(
        request: Request,
        services: dict[str, Any] = Depends(_services),
    ) -> Response:
        settings: Settings = services["settings"]
        if not settings.image_backend_url:
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "message": "IMAGE_BACKEND_URL is not configured.",
                        "type": "image_backend_unconfigured",
                    }
                },
            )
        body = await request.json()
        resp = await services["router_engine"].client.post(
            f"{settings.image_backend_url.rstrip('/')}/v1/images/generations",
            json=body,
            timeout=60.0,
        )
        return Response(
            content=resp.content, status_code=resp.status_code, media_type="application/json"
        )

    # ------------------------------------------------------------------
    # Phase 2: Rule-Based Model Routers
    # ------------------------------------------------------------------
    @r.get("/api/routers")
    async def list_routers(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM router_configs ORDER BY created_at ASC")

    @r.post("/api/routers", status_code=201)
    async def create_router(
        payload: RouterCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return create_router_with_rule(
            services["db"],
            name=payload.name,
            sticky_thread=payload.sticky_thread,
            classifier_lane_id=payload.classifier_lane_id,
        )

    @r.get("/api/routers/{router_id}/rules")
    async def list_router_rules(
        router_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        return services["db"].query_all(
            "SELECT * FROM router_rules WHERE router_id = ? ORDER BY priority ASC",
            (router_id,),
        )

    @r.post("/api/routers/{router_id}/rules", status_code=201)
    async def add_router_rule(
        router_id: str,
        payload: RouterRuleCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        rid = str(uuid.uuid4())
        services["db"].execute(
            """
            INSERT INTO router_rules (
                id, router_id, name, priority, enabled, match_mode, conditions_json,
                intent_prompt, target_lane_id, target_model_id, created_at
            ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                rid,
                router_id,
                payload.name,
                payload.priority,
                payload.match_mode if payload.match_mode in ("ALL", "ANY") else "ALL",
                json.dumps(payload.conditions),
                payload.intent_prompt,
                payload.target_lane_id,
                payload.target_model_id,
                utc_now_iso(),
            ),
        )
        return services["db"].query_one("SELECT * FROM router_rules WHERE id = ?", (rid,)) or {}

    @r.delete("/api/routers/rules/{rule_id}")
    async def del_router_rule(
        rule_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        services["db"].execute("DELETE FROM router_rules WHERE id = ?", (rule_id,))
        return {"deleted": True}

    @r.post("/api/routers/{router_id}/simulate")
    async def simulate_router(
        router_id: str,
        payload: RouterSimulateRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return await evaluate_router(
            services["db"],
            router_id=router_id,
            prompt=payload.prompt,
            estimated_tokens=payload.estimated_tokens,
            has_image_attachment=payload.has_image_attachment,
            privacy_mode=payload.privacy_mode,
            now_hhmm=payload.now_hhmm,
            http_client=services["router_engine"].client,
        )

    # ------------------------------------------------------------------
    # Phase 3: Agents, MCP, Flows, Meetings/Voice, Ollama, RBAC, Keys, Embeds, Backup
    # ------------------------------------------------------------------
    @r.post("/api/agents/run")
    async def run_agent(
        payload: AgentRunRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        lane = db.query_one("SELECT * FROM lanes WHERE id = ?", (payload.lane_id,))
        if not lane:
            raise HTTPException(status_code=404, detail="Lane not found")
        try:
            return await run_agent_loop(
                query=payload.query,
                db=db,
                settings=services["settings"],
                rag_engine=services["rag_engine"],
                workspace_id=payload.workspace_id,
                lane=lane,
                model_id=payload.model_id,
                privacy_mode=payload.privacy_mode,
                http_client=services["router_engine"].client,
                max_steps=payload.max_steps,
                pinned_tools=payload.pinned_tools,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @r.get("/api/v1/mcp-servers")
    async def mcp_list(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["mcp_manager"].list_servers()

    @r.post("/api/v1/mcp-servers", status_code=201)
    async def mcp_add(
        payload: McpServerCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        try:
            return services["mcp_manager"].add_server(
                name=payload.name,
                transport=payload.transport,
                command=payload.command,
                args=payload.args,
                url=payload.url,
                timeout_s=payload.timeout_s,
                forward_identity=payload.forward_identity,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @r.delete("/api/v1/mcp-servers/{server_id}")
    async def mcp_delete(
        server_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        if not services["mcp_manager"].delete_server(server_id):
            raise HTTPException(status_code=404, detail="MCP server not found")
        return {"deleted": True}

    @r.post("/api/v1/mcp-servers/{server_id}/reload")
    async def mcp_reload(
        server_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return await services["mcp_manager"].reload_server(server_id)

    @r.post("/api/v1/mcp-servers/{server_id}/stop")
    async def mcp_stop(
        server_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return services["mcp_manager"].stop_server(server_id)

    @r.get("/api/v1/mcp-servers/{server_id}/tools")
    async def mcp_tools(
        server_id: str,
        page: int = 1,
        page_size: int = 20,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        mgr: McpManager = services["mcp_manager"]
        return mgr.list_tools_paginated(server_id, page=page, page_size=page_size)

    @r.post("/api/v1/mcp-servers/{server_id}/tools/{tool_name}/toggle")
    async def mcp_toggle_tool(
        server_id: str,
        tool_name: str,
        payload: ToolToggleRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return services["mcp_manager"].toggle_tool(server_id, tool_name, payload.enabled)

    # Visual Flows
    @r.get("/api/flows")
    async def list_flows(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM flows ORDER BY created_at DESC")

    @r.post("/api/flows", status_code=201)
    async def create_flow(
        payload: FlowCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        fid = str(uuid.uuid4())
        now = utc_now_iso()
        services["db"].execute(
            """
            INSERT INTO flows (
                id, name, description, enabled, expose_as_tool,
                nodes_json, edges_json, created_at, updated_at
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                fid,
                payload.name.strip(),
                payload.description,
                1 if payload.expose_as_tool else 0,
                json.dumps(payload.nodes),
                json.dumps(payload.edges),
                now,
                now,
            ),
        )
        return services["db"].query_one("SELECT * FROM flows WHERE id = ?", (fid,)) or {}

    @r.delete("/api/flows/{flow_id}")
    async def delete_flow(
        flow_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        services["db"].execute("DELETE FROM flows WHERE id = ?", (flow_id,))
        return {"deleted": True}

    @r.post("/api/flows/{flow_id}/run")
    async def execute_flow(
        flow_id: str,
        payload: FlowRunRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return await run_flow(
            db=services["db"],
            settings=services["settings"],
            rag_engine=services["rag_engine"],
            flow_id=flow_id,
            input_vars=payload.input_vars,
            http_client=services["router_engine"].client,
            allow_loopback_http=payload.allow_loopback_http,
        )

    @r.get("/api/flows/{flow_id}/runs")
    async def list_flow_runs(
        flow_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> list[dict[str, Any]]:
        return services["db"].query_all(
            "SELECT * FROM flow_runs WHERE flow_id = ? ORDER BY created_at DESC LIMIT 30",
            (flow_id,),
        )

    # Meetings & Voice
    @r.get("/api/meetings")
    async def list_meetings(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM meetings ORDER BY created_at DESC")

    @r.post("/api/meetings", status_code=201)
    async def create_meeting(
        payload: MeetingCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return create_meeting_from_transcript(
            services["db"],
            title=payload.title,
            transcript=payload.transcript,
            audio_filename=payload.audio_filename,
        )

    @r.get("/api/meetings/{meeting_id}")
    async def get_meeting(
        meeting_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        m = get_meeting_detail(services["db"], meeting_id)
        if not m:
            raise HTTPException(status_code=404, detail="Meeting not found")
        return m

    @r.post("/api/meetings/transcribe")
    async def transcribe_meeting_audio(
        file: UploadFile = File(...),
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        raw = await file.read()
        return await transcribe_audio_bytes(
            audio_bytes=raw,
            filename=file.filename or "audio.mp3",
            settings=services["settings"],
            http_client=services["router_engine"].client,
        )

    @r.patch("/api/meetings/action-items/{item_id}")
    async def toggle_action_item(
        item_id: str,
        payload: ActionItemPatch,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        services["db"].execute(
            "UPDATE meeting_action_items SET completed = ? WHERE id = ?",
            (1 if payload.completed else 0, item_id),
        )
        return (
            services["db"].query_one("SELECT * FROM meeting_action_items WHERE id = ?", (item_id,))
            or {}
        )

    # Ollama Manager
    @r.get("/api/ollama/models")
    async def ollama_models(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        return await list_ollama_models(services["settings"], services["router_engine"].client)

    @r.post("/api/ollama/pull")
    async def ollama_pull(
        payload: OllamaPullRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> StreamingResponse:
        return StreamingResponse(
            pull_ollama_model_stream(
                payload.name, services["settings"], services["router_engine"].client
            ),
            media_type="text/event-stream",
        )

    @r.delete("/api/ollama/models/{name:path}")
    async def ollama_delete(
        name: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        return await delete_ollama_model(
            name, services["settings"], services["router_engine"].client
        )

    @r.post("/api/ollama/refresh")
    async def ollama_refresh(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        return await refresh_ollama_lane_catalog(
            services["db"], services["settings"], services["router_engine"].client
        )

    # RBAC & Scoped API Keys
    @r.get("/api/auth/status")
    async def auth_status(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        settings: Settings = services["settings"]
        return {"enable_multi_user": settings.enable_multi_user}

    @r.post("/api/auth/login")
    async def auth_login(
        payload: LoginRequest,
        services: dict[str, Any] = Depends(_services),
    ) -> JSONResponse:
        db: Database = services["db"]
        settings: Settings = services["settings"]
        user = db.query_one("SELECT * FROM users WHERE username = ?", (payload.username,))
        if (
            not user
            or user["disabled"]
            or not verify_password(payload.password, user["password_hash"])
        ):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        token = sign_session_cookie(user["id"], user["role_id"], get_session_secret(settings))
        resp = JSONResponse({"ok": True, "username": user["username"], "role_id": user["role_id"]})
        resp.set_cookie("clearlane_session", token, httponly=True, samesite="lax")
        return resp

    @r.get("/api/roles")
    async def list_roles(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM roles ORDER BY created_at ASC")

    @r.post("/api/roles", status_code=201)
    async def create_role(
        request: Request,
        payload: RoleCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        actor_perms = _actor_permissions(request, db, services["settings"])
        try:
            return create_role_with_escalation_check(
                db,
                name=payload.name,
                permissions=payload.permissions,
                actor_permissions=actor_perms,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @r.get("/api/users")
    async def list_users(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all(
            "SELECT id, username, role_id, disabled, created_at FROM users ORDER BY created_at ASC"
        )

    @r.post("/api/users", status_code=201)
    async def create_user(
        request: Request,
        payload: UserCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        actor_perms = _actor_permissions(request, db, services["settings"])
        try:
            return create_user_account(
                db,
                username=payload.username,
                password=payload.password,
                role_id=payload.role_id,
                actor_permissions=actor_perms,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @r.get("/api/api-keys")
    async def list_api_keys(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all(
            "SELECT id, name, key_prefix, scopes_json, workspace_allowlist_json, "
            "created_at, last_used_at FROM api_keys ORDER BY created_at DESC"
        )

    @r.post("/api/api-keys", status_code=201)
    async def create_api_key(
        payload: ApiKeyCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        try:
            return generate_scoped_api_key(
                services["db"],
                name=payload.name,
                scopes=payload.scopes,
                workspace_allowlist=payload.workspace_allowlist,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @r.delete("/api/api-keys/{key_id}")
    async def delete_api_key(
        key_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        services["db"].execute("DELETE FROM api_keys WHERE id = ?", (key_id,))
        return {"deleted": True}

    @r.get("/api/scoped-check")
    async def scoped_check(
        required_scope: str = "chat",
        workspace_slug: str | None = None,
        authorization: str | None = Header(default=None),
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing scoped Bearer key")
        raw = authorization.removeprefix("Bearer ").strip()
        try:
            rec = verify_scoped_api_key(
                services["db"],
                raw,
                required_scope=required_scope,
                workspace_slug=workspace_slug,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not rec:
            raise HTTPException(status_code=401, detail="Invalid API key")
        return {"ok": True, "key_id": rec["id"]}

    # Embeds
    @r.get("/api/embeds")
    async def list_embeds(services: dict[str, Any] = Depends(_services)) -> list[dict[str, Any]]:
        return services["db"].query_all("SELECT * FROM embeds ORDER BY created_at DESC")

    @r.post("/api/embeds", status_code=201)
    async def create_embed(
        payload: EmbedCreate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        eid = str(uuid.uuid4())
        services["db"].execute(
            """
            INSERT INTO embeds (
                id, workspace_id, title, allowed_origins_json, threads_enabled,
                rate_limit_rpm, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                eid,
                payload.workspace_id,
                payload.title,
                json.dumps(payload.allowed_origins),
                1 if payload.threads_enabled else 0,
                payload.rate_limit_rpm,
                utc_now_iso(),
            ),
        )
        return services["db"].query_one("SELECT * FROM embeds WHERE id = ?", (eid,)) or {}

    @r.delete("/api/embeds/{embed_id}")
    async def delete_embed(
        embed_id: str,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, bool]:
        services["db"].execute("DELETE FROM embeds WHERE id = ?", (embed_id,))
        return {"deleted": True}

    @r.post("/api/embeds/{embed_id}/chat")
    async def embed_chat(
        embed_id: str,
        payload: EmbedChatRequest,
        origin: str | None = Header(default=None),
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        db: Database = services["db"]
        embed = db.query_one("SELECT * FROM embeds WHERE id = ? AND enabled = 1", (embed_id,))
        if not embed:
            raise HTTPException(status_code=404, detail="Embed not found or disabled")
        ok, err = check_embed_origin_and_rate(embed, origin)
        if not ok:
            raise HTTPException(status_code=403 if "Origin" in (err or "") else 429, detail=err)
        data, lane_id, _, _, _ = await services["router_engine"].route_chat_completion(
            body={"model": "auto", "messages": [{"role": "user", "content": payload.message}]}
        )
        reply = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        return {"reply": reply, "lane_id": lane_id}

    # Backup & Restore
    @r.get("/api/backup/export")
    async def backup_export(services: dict[str, Any] = Depends(_services)) -> Response:
        blob = export_secret_free_backup(services["db"])
        return Response(
            content=blob,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="clearlane-backup.zip"'},
        )

    @r.post("/api/backup/import")
    async def backup_import(
        file: UploadFile = File(...),
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        try:
            return import_secret_free_backup(services["db"], await file.read())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Analytics & Pricing
    @r.get("/api/analytics/summary")
    async def analytics_summary(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        db: Database = services["db"]
        settings: Settings = services["settings"]
        logs = db.query_all("SELECT * FROM request_logs ORDER BY timestamp DESC LIMIT 500")
        pricing_rows = db.query_all("SELECT * FROM lane_pricing")
        pricing = {p["lane_id"]: p for p in pricing_rows}

        total_reqs = len(logs)
        total_tokens = sum(int(x.get("total_tokens") or 0) for x in logs)
        failover_count = 0
        est_spend = 0.0
        by_lane: dict[str, dict[str, Any]] = {}

        for log in logs:
            lid = log.get("lane_id") or "none"
            bucket = by_lane.setdefault(
                lid, {"lane_id": lid, "requests": 0, "tokens": 0, "avg_latency_ms": 0.0}
            )
            bucket["requests"] += 1
            bucket["tokens"] += int(log.get("total_tokens") or 0)
            bucket["avg_latency_ms"] += float(log.get("latency_ms") or 0.0)
            try:
                chain = json.loads(log.get("fallback_chain") or "[]")
                if chain:
                    failover_count += 1
            except json.JSONDecodeError:
                pass
            if lid in pricing:
                p_in = int(log.get("prompt_tokens") or 0) / 1_000_000.0
                p_out = int(log.get("completion_tokens") or 0) / 1_000_000.0
                est_spend += (
                    p_in * pricing[lid]["input_per_1m"] + p_out * pricing[lid]["output_per_1m"]
                )

        for b in by_lane.values():
            if b["requests"] > 0:
                b["avg_latency_ms"] = round(b["avg_latency_ms"] / b["requests"], 2)

        return {
            "total_requests": total_reqs,
            "total_tokens": total_tokens,
            "failover_count": failover_count,
            "estimated_spend_usd": round(est_spend, 4),
            "daily_budget_usd": settings.daily_budget_usd,
            "budget_exceeded": est_spend > settings.daily_budget_usd,
            "by_lane": list(by_lane.values()),
            "pricing": pricing_rows,
        }

    @r.put("/api/analytics/pricing/{lane_id}")
    async def set_lane_pricing(
        lane_id: str,
        payload: PricingUpdate,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        services["db"].execute(
            """
            INSERT INTO lane_pricing (lane_id, input_per_1m, output_per_1m, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(lane_id) DO UPDATE SET
                input_per_1m = excluded.input_per_1m,
                output_per_1m = excluded.output_per_1m,
                updated_at = excluded.updated_at
            """,
            (lane_id, payload.input_per_1m, payload.output_per_1m, utc_now_iso()),
        )
        return (
            services["db"].query_one("SELECT * FROM lane_pricing WHERE lane_id = ?", (lane_id,))
            or {}
        )

    # Telegram Bridge
    @r.get("/api/telegram/status")
    async def telegram_status(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        tb: TelegramBridge = services["telegram_bridge"]
        return {"enabled": tb.is_enabled()}

    @r.post("/api/telegram/webhook")
    async def telegram_webhook(
        request: Request,
        services: dict[str, Any] = Depends(_services),
    ) -> dict[str, Any]:
        tb: TelegramBridge = services["telegram_bridge"]
        return await tb.handle_update(await request.json())

    # Diagnostics helper for RAG backend
    @r.get("/api/rag/status")
    async def rag_status(services: dict[str, Any] = Depends(_services)) -> dict[str, Any]:
        return services["rag_engine"].backend_info()

    return r
