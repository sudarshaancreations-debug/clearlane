"use client";

import React, { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronUp, OctagonAlert, Pause, Play, Zap } from "lucide-react";
import { apiFetch, formatTimestamp } from "@/lib/api";

interface Job {
  id: string;
  name: string;
  description: string;
  trigger_type: string;
  interval_seconds: number | null;
  cron_expr: string | null;
  enabled: number;
  paused: number;
  last_run_at: string | null;
  last_status: string | null;
}

interface JobRun {
  id: string;
  job_id: string;
  status: string;
  duration_ms: number;
  summary: string | null;
  error_message: string | null;
  started_at: string;
}

export default function JobsPage() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [expandedJob, setExpandedJob] = useState<string | null>(null);
  const [runs, setRuns] = useState<Record<string, JobRun[]>>({});
  const [intervals, setIntervals] = useState<Record<string, number>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await apiFetch<Job[]>("/api/jobs");
      setJobs(data);
      const map: Record<string, number> = {};
      for (const j of data) {
        if (j.interval_seconds) map[j.id] = j.interval_seconds;
      }
      setIntervals(map);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load jobs");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const loadRuns = async (jobId: string) => {
    const data = await apiFetch<JobRun[]>(`/api/jobs/${jobId}/runs`);
    setRuns((prev) => ({ ...prev, [jobId]: data }));
  };

  const toggleExpand = async (jobId: string) => {
    if (expandedJob === jobId) {
      setExpandedJob(null);
      return;
    }
    setExpandedJob(jobId);
    await loadRuns(jobId);
  };

  const runAction = async (jobId: string, action: "run" | "pause" | "resume" | "halt") => {
    setBusyId(jobId);
    try {
      await apiFetch(`/api/jobs/${jobId}/${action}`, { method: "POST" });
      await load();
      if (expandedJob === jobId) {
        await loadRuns(jobId);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${action} job`);
    } finally {
      setBusyId(null);
    }
  };

  const saveInterval = async (jobId: string) => {
    setBusyId(jobId);
    try {
      await apiFetch(`/api/jobs/${jobId}`, {
        method: "PUT",
        body: JSON.stringify({ interval_seconds: intervals[jobId] || 60 }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update interval");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <h1 className="text-2xl font-semibold text-[#1D2129]">
          Scheduled Jobs (APScheduler)
        </h1>
        <p className="mt-1 text-sm text-[#6B7280]">
          Persistent background tasks with Run Now, Pause/Resume, Halt, and execution log inspection.
        </p>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      <div className="space-y-4">
        {jobs.map((job) => {
          const isFailedOrHalted =
            job.last_status === "failed" || job.last_status === "halted" || job.enabled === 0;
          const isExpanded = expandedJob === job.id;
          return (
            <div key={job.id} className="liquid-glass p-5 space-y-4">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-semibold text-[#1D2129]">
                      {job.name}
                    </h2>
                    <span className="font-mono-tech rounded-full bg-white/80 px-2.5 py-0.5 text-[11px] text-[#6B7280]">
                      {job.trigger_type === "cron"
                        ? `cron: ${job.cron_expr}`
                        : `every ${job.interval_seconds}s`}
                    </span>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        isFailedOrHalted
                          ? "bg-[#C83A32]/15 text-[#C83A32]"
                          : job.paused === 1
                          ? "bg-white/80 text-[#6B7280]"
                          : "bg-[#D9A44E]/15 text-[#1D2129]"
                      }`}
                    >
                      {job.enabled === 0
                        ? "Halted"
                        : job.paused === 1
                        ? "Paused"
                        : "Scheduled"}
                    </span>
                  </div>
                  <p className="text-xs text-[#6B7280]">{job.description}</p>
                  <p className="font-mono-tech text-[11px] text-[#6B7280]">
                    Last run: {formatTimestamp(job.last_run_at)} · Status:{" "}
                    {job.last_status ?? "never"}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {job.trigger_type === "interval" && (
                    <div className="flex items-center gap-1.5">
                      <input
                        type="number"
                        min={5}
                        value={intervals[job.id] ?? job.interval_seconds ?? 60}
                        onChange={(e) =>
                          setIntervals((prev) => ({
                            ...prev,
                            [job.id]: Number(e.target.value),
                          }))
                        }
                        className="font-mono-tech w-20 rounded-xl border border-white bg-white/80 px-2.5 py-1.5 text-xs text-[#1D2129]"
                      />
                      <button
                        disabled={busyId === job.id}
                        onClick={() => saveInterval(job.id)}
                        className="liquid-glass-subtle px-2.5 py-1.5 text-xs font-medium text-[#1D2129] hover:bg-white"
                      >
                        Set (s)
                      </button>
                    </div>
                  )}

                  <button
                    disabled={busyId === job.id}
                    onClick={() => runAction(job.id, "run")}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-3.5 py-1.5 text-xs font-semibold text-[#1D2129] hover:opacity-90"
                  >
                    <Zap className="h-3.5 w-3.5" />
                    Run Now
                  </button>

                  {job.paused === 1 || job.enabled === 0 ? (
                    <button
                      disabled={busyId === job.id}
                      onClick={() => runAction(job.id, "resume")}
                      className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-[#1D2129]"
                    >
                      <Play className="h-3.5 w-3.5 text-[#D9A44E]" />
                      Resume
                    </button>
                  ) : (
                    <button
                      disabled={busyId === job.id}
                      onClick={() => runAction(job.id, "pause")}
                      className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-[#1D2129]"
                    >
                      <Pause className="h-3.5 w-3.5" />
                      Pause
                    </button>
                  )}

                  <button
                    disabled={busyId === job.id}
                    onClick={() => runAction(job.id, "halt")}
                    className="inline-flex items-center gap-1 rounded-xl bg-[#C83A32] px-3 py-1.5 text-xs font-semibold text-white hover:opacity-90"
                  >
                    <OctagonAlert className="h-3.5 w-3.5" />
                    Halt
                  </button>

                  <button
                    onClick={() => toggleExpand(job.id)}
                    className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-[#6B7280]"
                  >
                    Logs
                    {isExpanded ? (
                      <ChevronUp className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>
              </div>

              {isExpanded && (
                <div className="liquid-glass-subtle p-4">
                  <h3 className="mb-2 text-xs font-semibold text-[#1D2129]">
                    Recent Execution History
                  </h3>
                  {(runs[job.id] ?? []).length === 0 ? (
                    <p className="text-xs text-[#6B7280]">No runs recorded yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {(runs[job.id] ?? []).map((r) => (
                        <div
                          key={r.id}
                          className="flex flex-wrap items-center justify-between gap-2 border-b border-white/70 pb-2 text-xs last:border-0 last:pb-0"
                        >
                          <div className="flex items-center gap-2">
                            <span
                              className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                                r.status === "failed" || r.status === "halted"
                                  ? "bg-[#C83A32]/15 text-[#C83A32]"
                                  : "bg-[#D9A44E]/15 text-[#1D2129]"
                              }`}
                            >
                              {r.status}
                            </span>
                            <span className="text-[#1D2129]">
                              {r.error_message || r.summary || "Completed"}
                            </span>
                          </div>
                          <div className="font-mono-tech text-[11px] text-[#6B7280]">
                            {r.duration_ms} ms · {formatTimestamp(r.started_at)}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
