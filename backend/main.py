"""FastAPI application factory, lifespan management, and Next.js static export serving."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import create_api_router
from backend.config import Settings, read_env_secret
from backend.db import Database
from backend.mcp_manager import McpManager
from backend.rag_engine import RagEngine
from backend.router_engine import RouterEngine
from backend.scheduler import SchedulerService
from backend.sync_watcher import AnythingLLMClient, SyncService
from backend.telegram_bridge import TelegramBridge
from backend.webhooks import WebhookService


def _resolve_static_page(dist_dir: Path, path_str: str) -> Path | None:
    """Resolve Next.js static export HTML routes safely within dist_dir."""
    root = dist_dir.resolve()
    clean = path_str.strip("/")
    candidates = [
        root / "index.html" if not clean else root / f"{clean}.html",
        root / clean / "index.html" if clean else root / "index.html",
        root / clean if clean else root / "index.html",
    ]
    for candidate in candidates:
        resolved = candidate.resolve(strict=False)
        if resolved.is_relative_to(root) and resolved.is_file():
            return resolved
    return None


def create_app(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    enable_background_services: bool = True,
) -> FastAPI:
    """Create and configure the Clearlane FastAPI application."""
    cfg = settings or Settings()
    ofm_key = cfg.ofm_api_key or read_env_secret("OFM_API_KEY")
    db = Database(
        cfg.db_path,
        ofm_base_url=cfg.ofm_base_url,
        ofm_enabled=bool(ofm_key),
    )
    router_engine = RouterEngine(db=db, settings=cfg, http_client=http_client)
    rag_engine = RagEngine(db=db, settings=cfg, http_client=router_engine.client)
    anythingllm_client = AnythingLLMClient(settings=cfg, db=db, http_client=http_client)
    sync_service = SyncService(
        db=db, settings=cfg, client=anythingllm_client, rag_engine=rag_engine
    )
    scheduler = SchedulerService(
        db=db,
        settings=cfg,
        router_engine=router_engine,
        sync_service=sync_service,
        rag_engine=rag_engine,
    )
    webhooks = WebhookService(
        db=db,
        settings=cfg,
        router_engine=router_engine,
        sync_service=sync_service,
    )
    mcp_manager = McpManager(db=db)
    telegram_bridge = TelegramBridge(
        db=db,
        settings=cfg,
        router_engine=router_engine,
        http_client=router_engine.client,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if enable_background_services:
            loop = asyncio.get_running_loop()
            sync_service.start_observer(loop)
            scheduler.start()
        try:
            yield
        finally:
            if enable_background_services:
                scheduler.shutdown()
                sync_service.stop_observer()
            await router_engine.aclose()
            await anythingllm_client.aclose()
            db.close()

    app = FastAPI(
        title="Clearlane",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    app.state.services = {
        "settings": cfg,
        "db": db,
        "router_engine": router_engine,
        "anythingllm_client": anythingllm_client,
        "sync_service": sync_service,
        "scheduler": scheduler,
        "webhooks": webhooks,
        "rag_engine": rag_engine,
        "mcp_manager": mcp_manager,
        "telegram_bridge": telegram_bridge,
    }

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    app.include_router(create_api_router())

    dist_dir = cfg.frontend_dist_dir
    if dist_dir.is_dir():
        next_assets = dist_dir / "_next"
        if next_assets.is_dir():
            app.mount("/_next", StaticFiles(directory=str(next_assets)), name="next-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path.startswith("v1/"):
                raise HTTPException(status_code=404, detail="Not found")
            target = _resolve_static_page(dist_dir, full_path)
            if target is not None:
                return FileResponse(target)
            fallback = dist_dir / "404.html"
            if fallback.is_file():
                return FileResponse(fallback, status_code=404)
            raise HTTPException(status_code=404, detail="Page not found")

    return app


app = create_app()


def run() -> None:
    """Run Clearlane strictly on 127.0.0.1:18900."""
    cfg = Settings()
    uvicorn.run(
        "backend.main:app",
        host=cfg.host,
        port=cfg.port,
        log_level="info",
    )


if __name__ == "__main__":
    run()
