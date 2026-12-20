"""Offline tests for APScheduler job registration, Run Now, Halt, and failure capture."""

from __future__ import annotations

from backend.scheduler import SchedulerService


def test_scheduler_jobs_seeded_run_now_halt_and_failure_capture(test_client) -> None:
    jobs = test_client.get("/api/jobs").json()
    job_ids = {j["id"] for j in jobs}
    assert {"folder_rescan", "lane_health_probe", "log_retention_prune"}.issubset(job_ids)

    # Run log_retention_prune now -> succeeds
    run_res = test_client.post("/api/jobs/log_retention_prune/run")
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "success"

    # Inject a failing handler to verify failure logging
    scheduler: SchedulerService = test_client.app.state.services["scheduler"]

    async def boom() -> str:
        raise RuntimeError("simulated job failure")

    scheduler.register_handler("log_retention_prune", boom)
    fail_res = test_client.post("/api/jobs/log_retention_prune/run")
    assert fail_res.status_code == 200
    assert fail_res.json()["status"] == "failed"
    assert "simulated job failure" in fail_res.json()["error_message"]

    # Halt job -> enabled=0, paused=1, halted run logged
    halt_res = test_client.post("/api/jobs/log_retention_prune/halt")
    assert halt_res.status_code == 200
    assert halt_res.json()["enabled"] == 0
    assert halt_res.json()["last_status"] == "halted"

    runs = test_client.get("/api/jobs/log_retention_prune/runs").json()
    statuses = [r["status"] for r in runs]
    assert "success" in statuses
    assert "failed" in statuses
    assert "halted" in statuses
