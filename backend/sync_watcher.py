"""Watchdog folder sync, path canonicalization, SHA-256 dedupe, and AnythingLLM client."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from backend.config import Settings, read_env_secret
from backend.db import Database, utc_now_iso
from backend.rag_engine import RagEngine

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf", ".csv", ".json", ".docx"}
IGNORED_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
IGNORED_SUFFIXES = (".tmp", ".part", ".swp", ".swx", "~")
IGNORED_DIRS = {".git", "__pycache__", "node_modules", ".venv"}


class PathValidationError(ValueError):
    """Raised when a file path fails security, extension, or size validation."""


def compute_sha256_streaming(file_path: Path, chunk_size: int = 65536) -> str:
    """Compute SHA-256 digest of a file using fixed-size streaming reads."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_watch_path(
    file_path: Path,
    root_dir: Path,
    max_file_size_bytes: int,
) -> Path:
    """Canonicalize and validate a candidate file against root containment and hygiene rules."""
    resolved_root = root_dir.resolve(strict=False)
    resolved_file = file_path.resolve(strict=False)

    if not resolved_file.is_relative_to(resolved_root):
        raise PathValidationError(
            f"Path escapes configured watch root: '{file_path}' -> '{resolved_file}'"
        )

    rel_parts = resolved_file.relative_to(resolved_root).parts
    for part in rel_parts[:-1]:
        if part.startswith(".") or part in IGNORED_DIRS:
            raise PathValidationError(f"Ignored directory segment '{part}'")

    name = resolved_file.name
    if not name or name.startswith(".") or name in IGNORED_NAMES or name.endswith(IGNORED_SUFFIXES):
        raise PathValidationError(f"Ignored hidden or temporary file '{name}'")

    if resolved_file.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise PathValidationError(f"Unsupported extension '{resolved_file.suffix}'")

    if not resolved_file.is_file():
        raise PathValidationError(f"Not a regular file: '{resolved_file}'")

    size = resolved_file.stat().st_size
    if size > max_file_size_bytes:
        raise PathValidationError(
            f"File size {size} exceeds max limit of {max_file_size_bytes} bytes"
        )

    return resolved_file


@dataclass
class UploadResult:
    ok: bool
    status: str
    document_location: str | None = None
    error_message: str | None = None


class AnythingLLMClient:
    """Async HTTP client wrapper for AnythingLLM document upload & workspace embedding."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self._owns_client = http_client is None
        self.client = http_client or httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _base_url(self) -> str:
        val = self.db.get_setting("anythingllm_base_url", self.settings.anythingllm_base_url)
        return val.rstrip("/")

    def _headers(self) -> dict[str, str]:
        api_key = self.settings.anythingllm_api_key or read_env_secret("ANYTHINGLLM_API_KEY")
        if api_key:
            return {"Authorization": f"Bearer {api_key}"}
        return {}

    async def update_workspace_embeddings(
        self,
        document_location: str,
        workspace_slug: str,
    ) -> UploadResult:
        """Trigger AnythingLLM workspace embedding update for an already-uploaded document."""
        if not workspace_slug:
            return UploadResult(ok=True, status="synced", document_location=document_location)
        update_path = self.settings.anythingllm_workspace_update_endpoint.format(
            slug=workspace_slug
        )
        update_url = f"{self._base_url()}{update_path}"
        headers = self._headers()
        try:
            resp = await self.client.post(
                update_url,
                json={"adds": [document_location]},
                headers=headers,
                timeout=30.0,
            )
            if resp.status_code >= 400:
                return UploadResult(
                    ok=False,
                    status="uploaded_pending_embed",
                    document_location=document_location,
                    error_message=f"AnythingLLM update-embeddings HTTP {resp.status_code}",
                )
            return UploadResult(ok=True, status="synced", document_location=document_location)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            return UploadResult(
                ok=False,
                status="uploaded_pending_embed",
                document_location=document_location,
                error_message=f"Embedding update unreachable ({type(exc).__name__})",
            )
        except Exception as exc:
            return UploadResult(
                ok=False,
                status="uploaded_pending_embed",
                document_location=document_location,
                error_message=f"Embedding update error: {type(exc).__name__}",
            )

    async def upload_document(self, file_path: Path, workspace_slug: str) -> UploadResult:
        """Upload document to AnythingLLM and trigger workspace embedding update."""
        upload_url = f"{self._base_url()}{self.settings.anythingllm_upload_endpoint}"
        headers = self._headers()
        try:
            content = file_path.read_bytes()
            files = {"file": (file_path.name, content, "application/octet-stream")}
            resp = await self.client.post(upload_url, files=files, headers=headers, timeout=30.0)
            if resp.status_code >= 400:
                return UploadResult(
                    ok=False,
                    status="failed",
                    error_message=f"AnythingLLM upload HTTP {resp.status_code}",
                )
            data = {}
            try:
                data = resp.json()
            except Exception:
                data = {}
            docs = data.get("documents") or []
            if docs and isinstance(docs, list) and isinstance(docs[0], dict):
                location = docs[0].get("location")
                if location:
                    return await self.update_workspace_embeddings(str(location), workspace_slug)
            return UploadResult(ok=True, status="synced")
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            return UploadResult(
                ok=False,
                status="queued",
                error_message=f"AnythingLLM unreachable ({type(exc).__name__})",
            )
        except Exception as exc:
            return UploadResult(
                ok=False,
                status="failed",
                error_message=f"Upload error: {type(exc).__name__}",
            )


class _WatchdogHandler(FileSystemEventHandler):
    """Bridges watchdog filesystem events into the FastAPI asyncio event loop with debounce."""

    def __init__(
        self,
        sync_service: SyncService,
        folder_id: str,
        root_dir: Path,
        workspace_slug: str,
        loop: asyncio.AbstractEventLoop,
        debounce_seconds: float = 0.9,
    ) -> None:
        self.sync_service = sync_service
        self.folder_id = folder_id
        self.root_dir = root_dir
        self.workspace_slug = workspace_slug
        self.loop = loop
        self.debounce_seconds = debounce_seconds
        self._lock = threading.Lock()
        self._last_seen: dict[str, float] = {}

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(Path(str(event.src_path)))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(Path(str(event.src_path)))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self.sync_service.rag_engine is not None:
            resolved = Path(str(event.src_path)).resolve(strict=False)
            self.sync_service.rag_engine.delete_document_vectors(
                self.workspace_slug,
                f"watch:{resolved}",
            )

    def _schedule(self, file_path: Path) -> None:
        if self.sync_service.is_paused():
            return
        key = str(file_path)
        now = time.monotonic()
        with self._lock:
            prev = self._last_seen.get(key)
            if prev is not None and (now - prev) < self.debounce_seconds:
                return
            self._last_seen[key] = now
            if len(self._last_seen) > 1000:
                cutoff = now - self.debounce_seconds * 2
                self._last_seen = {k: v for k, v in self._last_seen.items() if v >= cutoff}
        asyncio.run_coroutine_threadsafe(
            self.sync_service.process_file(
                file_path=file_path,
                folder_id=self.folder_id,
                root_dir=self.root_dir,
                workspace_slug=self.workspace_slug,
            ),
            self.loop,
        )


class SyncService:
    """Manages watched folders, SHA-256 deduplication, and watchdog observer lifecycle."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        client: AnythingLLMClient,
        rag_engine: RagEngine | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.client = client
        self.rag_engine = rag_engine
        self._observer: Observer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def is_paused(self) -> bool:
        return self.db.get_setting("sync_paused", "false") == "true"

    def set_paused(self, paused: bool) -> None:
        self.db.set_setting("sync_paused", "true" if paused else "false")

    def start_observer(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self.reload_watches()

    def stop_observer(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=3.0)
            self._observer = None

    def reload_watches(self) -> None:
        self.stop_observer()
        if self._loop is None:
            return
        folders = self.db.query_all("SELECT * FROM watched_folders WHERE enabled = 1")
        if not folders:
            return
        observer = Observer()
        scheduled_any = False
        for folder in folders:
            root = Path(folder["path"]).resolve(strict=False)
            if not root.is_dir():
                continue
            handler = _WatchdogHandler(
                sync_service=self,
                folder_id=folder["id"],
                root_dir=root,
                workspace_slug=folder["workspace_slug"],
                loop=self._loop,
            )
            observer.schedule(handler, str(root), recursive=True)
            scheduled_any = True
        if scheduled_any:
            observer.start()
            self._observer = observer

    def add_folder(self, path_str: str, workspace_slug: str = "default") -> dict[str, Any]:
        resolved = Path(path_str).expanduser().resolve(strict=False)
        if not resolved.is_dir():
            raise ValueError(f"Watched directory does not exist: '{resolved}'")
        folder_id = str(uuid.uuid4())
        now = utc_now_iso()
        self.db.execute(
            """
            INSERT INTO watched_folders (id, path, workspace_slug, enabled, created_at)
            VALUES (?, ?, ?, 1, ?)
            """,
            (folder_id, str(resolved), workspace_slug, now),
        )
        # Unpause folder_rescan job automatically when a folder is added
        self.db.execute(
            "UPDATE jobs SET paused = 0, updated_at = ? WHERE id = 'folder_rescan'",
            (now,),
        )
        self.reload_watches()
        return self.db.query_one("SELECT * FROM watched_folders WHERE id = ?", (folder_id,)) or {}

    def remove_folder(self, folder_id: str) -> bool:
        deleted = self.db.execute("DELETE FROM watched_folders WHERE id = ?", (folder_id,))
        self.reload_watches()
        return deleted > 0

    async def process_file(
        self,
        *,
        file_path: Path,
        folder_id: str,
        root_dir: Path,
        workspace_slug: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Validate, hash, deduplicate, and upload an eligible file."""
        max_bytes = self.settings.max_sync_file_size_mb * 1024 * 1024
        resolved = validate_watch_path(file_path, root_dir, max_bytes)
        sha256 = compute_sha256_streaming(resolved)
        file_size = resolved.stat().st_size
        now = utc_now_iso()
        path_key = str(resolved)

        existing_path = self.db.query_one(
            "SELECT * FROM sync_hashes WHERE file_path = ?",
            (path_key,),
        )
        if (
            existing_path
            and existing_path["sha256"] == sha256
            and existing_path["status"] in ("synced", "deduplicated")
        ):
            self.db.execute(
                "UPDATE sync_hashes SET last_seen_at = ? WHERE id = ?",
                (now, existing_path["id"]),
            )
            return {**existing_path, "action": "unchanged"}

        # Resume partial upload directly at update-embeddings if SHA-256 still matches
        if (
            existing_path
            and existing_path["sha256"] == sha256
            and existing_path["status"] == "uploaded_pending_embed"
            and existing_path.get("document_location")
        ):
            if dry_run:
                return {"file_path": path_key, "sha256": sha256, "action": "dry_run_resume_embed"}
            result = await self.client.update_workspace_embeddings(
                existing_path["document_location"],
                workspace_slug,
            )
            synced_at = now if result.ok else None
            self.db.execute(
                """
                UPDATE sync_hashes
                SET status = ?, document_location = ?, error_message = ?,
                    last_seen_at = ?, synced_at = COALESCE(?, synced_at)
                WHERE id = ?
                """,
                (
                    result.status,
                    result.document_location,
                    result.error_message,
                    now,
                    synced_at,
                    existing_path["id"],
                ),
            )
            return {
                "id": existing_path["id"],
                "file_path": path_key,
                "sha256": sha256,
                "status": result.status,
                "document_location": result.document_location,
                "error_message": result.error_message,
                "action": result.status,
            }

        # Check if identical SHA-256 content already synced from another path
        existing_hash = self.db.query_one(
            "SELECT * FROM sync_hashes WHERE sha256 = ? AND status = 'synced' AND file_path != ?",
            (sha256, path_key),
        )
        if existing_hash:
            record_id = existing_path["id"] if existing_path else str(uuid.uuid4())
            if dry_run:
                return {"file_path": path_key, "sha256": sha256, "action": "dry_run_deduplicated"}
            self.db.execute(
                """
                INSERT INTO sync_hashes (
                    id, folder_id, file_path, sha256, file_size, status,
                    error_message, last_seen_at, synced_at
                ) VALUES (?, ?, ?, ?, ?, 'deduplicated', NULL, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    sha256 = excluded.sha256,
                    file_size = excluded.file_size,
                    status = 'deduplicated',
                    error_message = NULL,
                    last_seen_at = excluded.last_seen_at
                """,
                (record_id, folder_id, path_key, sha256, file_size, now, now),
            )
            return {
                "id": record_id,
                "file_path": path_key,
                "sha256": sha256,
                "status": "deduplicated",
                "action": "deduplicated",
            }

        if dry_run:
            return {"file_path": path_key, "sha256": sha256, "action": "dry_run_would_upload"}

        if self.rag_engine is not None:
            try:
                await self.rag_engine.ingest_bytes(
                    workspace_id=workspace_slug or "default",
                    doc_key=f"watch:{path_key}",
                    filename=resolved.name,
                    raw_bytes=resolved.read_bytes(),
                    source_type="watch",
                    source_path_or_url=path_key,
                )
            except Exception:
                pass

        result = await self.client.upload_document(resolved, workspace_slug)
        record_id = existing_path["id"] if existing_path else str(uuid.uuid4())
        synced_at = now if result.ok else None
        self.db.execute(
            """
            INSERT INTO sync_hashes (
                id, folder_id, file_path, sha256, file_size, status,
                document_location, error_message, last_seen_at, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_path) DO UPDATE SET
                sha256 = excluded.sha256,
                file_size = excluded.file_size,
                status = excluded.status,
                document_location = COALESCE(
                    excluded.document_location, sync_hashes.document_location
                ),
                error_message = excluded.error_message,
                last_seen_at = excluded.last_seen_at,
                synced_at = COALESCE(excluded.synced_at, sync_hashes.synced_at)
            """,
            (
                record_id,
                folder_id,
                path_key,
                sha256,
                file_size,
                result.status,
                result.document_location,
                result.error_message,
                now,
                synced_at,
            ),
        )
        return {
            "id": record_id,
            "file_path": path_key,
            "sha256": sha256,
            "status": result.status,
            "document_location": result.document_location,
            "error_message": result.error_message,
            "action": result.status,
        }

    async def rescan_all(self, dry_run: bool = False) -> dict[str, Any]:
        """Scan all enabled watched folders and process eligible files."""
        if self.is_paused() and not dry_run:
            return {"paused": True, "scanned": 0, "results": []}

        folders = self.db.query_all("SELECT * FROM watched_folders WHERE enabled = 1")
        results: list[dict[str, Any]] = []
        skipped = 0
        for folder in folders:
            root = Path(folder["path"]).resolve(strict=False)
            if not root.is_dir():
                continue
            for candidate in root.rglob("*"):
                if candidate.is_dir():
                    continue
                try:
                    res = await self.process_file(
                        file_path=candidate,
                        folder_id=folder["id"],
                        root_dir=root,
                        workspace_slug=folder["workspace_slug"],
                        dry_run=dry_run,
                    )
                    results.append(res)
                except PathValidationError:
                    skipped += 1
        return {
            "paused": False,
            "dry_run": dry_run,
            "processed": len(results),
            "skipped": skipped,
            "results": results,
        }
