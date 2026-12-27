"""APScheduler persistent job runner with Run Now, Pause/Resume, Halt, and run history."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.agents import run_agent_loop
from backend.config import Settings
from backend.db import Database, utc_now_iso
from backend.rag_engine import RagEngine
from backend.router_engine import RouterEngine
from backend.sync_watcher import SyncService


class SchedulerService:
    """Manages APScheduler AsyncIOScheduler jobs backed by SQLite metadata & run logs."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        router_engine: RouterEngine,
        sync_service: SyncService,
        rag_engine: RagEngine | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.router_engine = router_engine
        self.sync_service = sync_service
        self.rag_engine = rag_engine
        self.scheduler = AsyncIOScheduler(timezone=UTC)
        self._handlers: dict[str, Callable[[], Awaitable[str]]] = {
            "folder_rescan": self._run_folder_rescan,
            "lane_health_probe": self._run_lane_health_probe,
            "log_retention_prune": self._run_log_retention_prune,
        }

    def register_handler(self, job_id: str, handler: Callable[[], Awaitable[str]]) -> None:
        """Allow registering or overriding a job handler (useful for tests & extensions)."""
        self._handlers[job_id] = handler

    async def _run_folder_rescan(self) -> str:
        res = await self.sync_service.rescan_all(dry_run=False)
        return f"processed={res.get('processed', 0)}, skipped={res.get('skipped', 0)}"

    async def _run_lane_health_probe(self) -> str:
        probed = await self.router_engine.probe_all_lanes()
        return f"probed={len(probed)} lanes"

    async def _run_log_retention_prune(self) -> str:
        cutoff = (datetime.now(UTC) - timedelta(days=self.settings.log_retention_days)).isoformat()
        deleted_req = self.db.execute("DELETE FROM request_logs WHERE timestamp < ?", (cutoff,))
        deleted_runs = self.db.execute("DELETE FROM job_runs WHERE started_at < ?", (cutoff,))
        return f"pruned request_logs={deleted_req}, job_runs={deleted_runs}"

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
        self.sync_scheduler_from_db()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def sync_scheduler_from_db(self) -> None:
        """Synchronize APScheduler jobs with the SQLite jobs table."""
        rows = self.db.query_all("SELECT * FROM jobs")
        for row in rows:
            job_id = row["id"]
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)

            if not row["enabled"]:
                continue
            if row.get("job_type", "system") == "system" and job_id not in self._handlers:
                continue

            if row["trigger_type"] == "cron" and row.get("cron_expr"):
                trigger = CronTrigger.from_crontab(row["cron_expr"], timezone=UTC)
            else:
                seconds = int(row.get("interval_seconds") or 60)
                trigger = IntervalTrigger(seconds=max(seconds, 5))

            self.scheduler.add_job(
                self._execute_and_record,
                trigger=trigger,
                id=job_id,
                args=[job_id],
                replace_existing=True,
                coalesce=True,
                max_instances=1,
            )
            if row["paused"]:
                self.scheduler.pause_job(job_id)

    async def _execute_and_record(self, job_id: str) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        handler = self._handlers.get(job_id)
        is_agent_job = bool(job and job.get("job_type") == "agent_prompt")
        if not handler and not is_agent_job:
            raise KeyError(f"No handler registered for job '{job_id}'")

        started_at = utc_now_iso()
        start = time.perf_counter()
        status = "success"
        summary: str | None = None
        output_text: str | None = None
        tool_trace_json = "[]"
        error_message: str | None = None

        try:
            if is_agent_job and job is not None:
                if self.rag_engine is None:
                    raise RuntimeError("RagEngine unavailable for scheduled agent job")
                lane_id = job.get("lane_id") or "ollama-local"
                lane = self.db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))
                if not lane:
                    raise RuntimeError(f"Lane '{lane_id}' not found")
                agent_res = await run_agent_loop(
                    query=str(job.get("prompt_template") or ""),
                    db=self.db,
                    settings=self.settings,
                    rag_engine=self.rag_engine,
                    workspace_id=str(job.get("workspace_id") or "default"),
                    lane=lane,
                    model_id=str(job.get("model_id") or lane["model_id"]),
                    privacy_mode=bool(job.get("privacy_mode")),
                    http_client=self.router_engine.client,
                    pinned_tools=json.loads(job.get("allowed_tools_json") or "[]"),
                )
                output_text = agent_res.get("answer", "")
                tool_trace_json = json.dumps(agent_res.get("tool_trace", []))
                summary = f"Agent completed ({agent_res.get('tools_loaded', 0)} tools)"
            elif handler:
                summary = await handler()
        except Exception as exc:
            status = "failed"
            error_message = f"{type(exc).__name__}: {exc}"[:500]

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        finished_at = utc_now_iso()
        run_id = str(uuid.uuid4())

        self.db.execute(
            """
            INSERT INTO job_runs (
                id, job_id, status, duration_ms, summary, error_message,
                output_text, tool_trace_json, started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                job_id,
                status,
                duration_ms,
                summary,
                error_message,
                output_text,
                tool_trace_json,
                started_at,
                finished_at,
            ),
        )
        self.db.execute(
            "UPDATE jobs SET last_run_at = ?, last_status = ?, updated_at = ? WHERE id = ?",
            (finished_at, status, finished_at, job_id),
        )
        return {
            "id": run_id,
            "job_id": job_id,
            "status": status,
            "duration_ms": duration_ms,
            "summary": summary,
            "error_message": error_message,
            "started_at": started_at,
            "finished_at": finished_at,
        }

    async def run_now(self, job_id: str) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not job:
            raise KeyError(f"Job '{job_id}' not found")
        return await self._execute_and_record(job_id)

    def pause_job(self, job_id: str) -> dict[str, Any]:
        self.db.execute(
            "UPDATE jobs SET paused = 1, updated_at = ? WHERE id = ?",
            (utc_now_iso(), job_id),
        )
        if self.scheduler.get_job(job_id):
            self.scheduler.pause_job(job_id)
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}

    def resume_job(self, job_id: str) -> dict[str, Any]:
        self.db.execute(
            "UPDATE jobs SET enabled = 1, paused = 0, updated_at = ? WHERE id = ?",
            (utc_now_iso(), job_id),
        )
        self.sync_scheduler_from_db()
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}

    def halt_job(self, job_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        self.db.execute(
            """
            UPDATE jobs
            SET enabled = 0, paused = 1, last_status = 'halted', updated_at = ?
            WHERE id = ?
            """,
            (now, job_id),
        )
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
        self.db.execute(
            """
            INSERT INTO job_runs (
                id, job_id, status, duration_ms, summary, error_message, started_at, finished_at
            ) VALUES (?, ?, 'halted', 0.0, 'Halted by operator', NULL, ?, ?)
            """,
            (str(uuid.uuid4()), job_id, now, now),
        )
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}

    def update_schedule(
        self,
        job_id: str,
        *,
        interval_seconds: int | None = None,
        cron_expr: str | None = None,
    ) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not job:
            raise KeyError(f"Job '{job_id}' not found")
        if cron_expr is not None:
            CronTrigger.from_crontab(cron_expr, timezone=UTC)
            self.db.execute(
                "UPDATE jobs SET trigger_type = 'cron', cron_expr = ?, updated_at = ? WHERE id = ?",
                (cron_expr, utc_now_iso(), job_id),
            )
        elif interval_seconds is not None:
            self.db.execute(
                """
                UPDATE jobs
                SET trigger_type = 'interval', interval_seconds = ?, updated_at = ?
                WHERE id = ?
                """,
                (max(int(interval_seconds), 5), utc_now_iso(), job_id),
            )
        self.sync_scheduler_from_db()
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}
