"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  FolderSync,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Zap,
} from "lucide-react";
import { apiFetch, formatTimestamp } from "@/lib/api";

interface Lane {
  id: string;
  name: string;
  priority: number;
  enabled: number;
  provider_type: string;
  base_url: string;
  model_id: string;
  circuit_state: string;
  failure_count: number;
  last_probe_status: string | null;
  last_probe_latency_ms: number | null;
  is_public_free_pool?: number;
}

interface OfmStatus {
  base_url: string;
  is_loopback: boolean;
  loopback_warning: string | null;
  reachable: boolean;
  api_key_configured: boolean;
  synced_model_count: number;
  ofm_lane_enabled: boolean;
}

interface RequestLog {
  id: string;
  timestamp: string;
  model_requested: string;
  lane_id: string | null;
  lane_name: string | null;
  fallback_chain: string;
  http_status: number;
  latency_ms: number;
  reasoning_effort: string;
  effort_status?: string;
  error_summary: string | null;
}

interface OverviewData {
  gateway: {
    bind: string;
    openai_base_url: string;
    halted: boolean;
    reasoning_effort: "low" | "medium" | "high";
    privacy_mode: boolean;
    sync_paused: boolean;
  };
  lanes: Lane[];
  recent_requests: RequestLog[];
  sync_counts: {
    synced: number;
    deduplicated: number;
    queued: number;
    failed: number;
  };
  dlq_open_count: number;
}

export default function OverviewPage() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [ofm, setOfm] = useState<OfmStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [overviewRes, ofmRes] = await Promise.all([
        apiFetch<OverviewData>("/api/overview"),
        apiFetch<OfmStatus>("/api/ofm/status"),
      ]);
      setData(overviewRes);
      setOfm(ofmRes);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [load]);

  const setEffort = async (effort: "low" | "medium" | "high") => {
    setBusy(true);
    try {
      await apiFetch("/api/reasoning", {
        method: "PUT",
        body: JSON.stringify({ effort }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update effort");
    } finally {
      setBusy(false);
    }
  };

  const toggleHalt = async () => {
    if (!data) return;
    setBusy(true);
    try {
      await apiFetch(
        data.gateway.halted ? "/api/gateway/resume" : "/api/gateway/halt",
        { method: "POST" }
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle gateway");
    } finally {
      setBusy(false);
    }
  };

  const togglePrivacyMode = async () => {
    if (!data) return;
    setBusy(true);
    try {
      await apiFetch("/api/privacy-mode", {
        method: "PUT",
        body: JSON.stringify({ enabled: !data.gateway.privacy_mode }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle privacy mode");
    } finally {
      setBusy(false);
    }
  };

  const activePrimary = (data?.lanes ?? []).find((l) => l.enabled === 1);
  const primaryIsFreePool =
    !data?.gateway.privacy_mode && activePrimary?.is_public_free_pool === 1;

  return (
    <div className="space-y-6">
      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      {/* Top Gateway Status & Controls */}
      <section className="liquid-glass p-6">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
                  data?.gateway.halted
                    ? "bg-[#C83A32]/15 text-[#C83A32]"
                    : "bg-[#D9A44E]/15 text-[#1D2129]"
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    data?.gateway.halted ? "bg-[#C83A32]" : "bg-[#D9A44E]"
                  }`}
                />
                {data?.gateway.halted ? "GATEWAY HALTED" : "GATEWAY ACTIVE"}
              </span>
              <span className="font-mono-tech text-xs text-[#6B7280]">
                {data?.gateway.openai_base_url ?? "http://127.0.0.1:18900/v1"}
              </span>
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-[#1D2129]">
              Control Overview
            </h1>
            <p className="text-sm text-[#6B7280]">
              Live multi-lane OpenAI-compatible router, reasoning effort adapter, and RAG folder sync.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {/* Segmented Reasoning Effort Control */}
            <div className="liquid-glass-subtle flex items-center gap-1 p-1">
              <span className="px-2.5 text-xs font-medium text-[#6B7280]">
                Reasoning
              </span>
              {(["low", "medium", "high"] as const).map((level) => {
                const active = data?.gateway.reasoning_effort === level;
                return (
                  <button
                    key={level}
                    disabled={busy}
                    onClick={() => setEffort(level)}
                    className={`rounded-xl px-3.5 py-1.5 text-xs font-semibold capitalize transition-all ${
                      active
                        ? "bg-[#D9A44E] text-[#1D2129] shadow-sm"
                        : "text-[#6B7280] hover:bg-white/80 hover:text-[#1D2129]"
                    }`}
                  >
                    {level}
                  </button>
                );
              })}
            </div>

            <button
              disabled={busy || !data}
              onClick={togglePrivacyMode}
              className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition-all ${
                data?.gateway.privacy_mode
                  ? "bg-[#D9A44E] text-[#1D2129] shadow-sm"
                  : "liquid-glass-subtle text-[#1D2129] hover:bg-white/80"
              }`}
              title="Skip Public Free Pool lanes and keep requests on local or private BYOK lanes"
            >
              {data?.gateway.privacy_mode
                ? "Privacy Mode: Local Only"
                : "Privacy Mode: Off"}
            </button>

            <button
              disabled={busy || !data}
              onClick={toggleHalt}
              className={`inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold transition-all ${
                data?.gateway.halted
                  ? "bg-[#D9A44E] text-[#1D2129] hover:opacity-90"
                  : "bg-[#C83A32] text-white hover:opacity-90"
              }`}
            >
              {data?.gateway.halted ? (
                <>
                  <PlayCircle className="h-4 w-4" />
                  Resume Gateway
                </>
              ) : (
                <>
                  <PauseCircle className="h-4 w-4" />
                  Halt Gateway
                </>
              )}
            </button>

            <button
              onClick={load}
              className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-[#1D2129] hover:bg-white/80"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>
        </div>
      </section>

      {/* Counters Row */}
      {primaryIsFreePool && (
        <div className="liquid-glass flex flex-wrap items-center justify-between gap-3 border-[#C83A32]/35 px-5 py-3 text-xs">
          <div className="flex items-center gap-2 text-[#1D2129]">
            <span className="rounded-full border border-[#C83A32]/50 bg-[#C83A32]/10 px-2.5 py-0.5 font-semibold text-[#C83A32]">
              Public Free Pool · No Secrets
            </span>
            <span>
              Primary route <span className="font-mono-tech font-semibold">{activePrimary?.id}</span>{" "}
              uses an external free-model pool. Enable Privacy Mode to force local-only routing.
            </span>
          </div>
        </div>
      )}

      <section className="grid grid-cols-2 gap-4 md:grid-cols-5">
        <div className="liquid-glass p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[#6B7280]">
            <span>OFM Sidecar</span>
            <Activity className="h-4 w-4 text-[#D9A44E]" />
          </div>
          <p className="mt-2 text-sm font-semibold text-[#1D2129]">
            {!ofm?.api_key_configured
              ? "Key missing"
              : ofm.reachable
              ? "Connected"
              : "Offline"}
          </p>
          <p className="font-mono-tech mt-0.5 text-[11px] text-[#6B7280]">
            {ofm?.synced_model_count ?? 0} synced models
          </p>
        </div>
        <div className="liquid-glass p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[#6B7280]">
            <span>Synced Docs</span>
            <FolderSync className="h-4 w-4 text-[#D9A44E]" />
          </div>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">
            {data?.sync_counts.synced ?? 0}
          </p>
        </div>
        <div className="liquid-glass p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[#6B7280]">
            <span>SHA-256 Deduplicated</span>
            <Zap className="h-4 w-4 text-[#D9A44E]" />
          </div>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">
            {data?.sync_counts.deduplicated ?? 0}
          </p>
        </div>
        <div className="liquid-glass p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[#6B7280]">
            <span>Queued / Failed Sync</span>
            <AlertTriangle className="h-4 w-4 text-[#C83A32]" />
          </div>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">
            {(data?.sync_counts.queued ?? 0) + (data?.sync_counts.failed ?? 0)}
          </p>
        </div>
        <div className="liquid-glass p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[#6B7280]">
            <span>Open Webhook DLQ</span>
            <Activity className="h-4 w-4 text-[#6B7280]" />
          </div>
          <p
            className={`font-mono-tech mt-2 text-2xl font-semibold ${
              (data?.dlq_open_count ?? 0) > 0 ? "text-[#C83A32]" : "text-[#1D2129]"
            }`}
          >
            {data?.dlq_open_count ?? 0}
          </p>
        </div>
      </section>

      {/* Active & Fallback Lanes */}
      <section className="liquid-glass p-6">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-base font-semibold text-[#1D2129]">
            Ordered Routing Lanes
          </h2>
          <span className="text-xs text-[#6B7280]">
            Priority-ordered failover with exponential circuit breakers
          </span>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
          {(data?.lanes ?? []).map((lane) => {
            const isOpen = lane.circuit_state === "open";
            const isEnabled = lane.enabled === 1;
            return (
              <div
                key={lane.id}
                className="liquid-glass-subtle flex flex-col justify-between p-4"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-tech text-xs font-semibold text-[#6B7280]">
                      P{lane.priority} · {lane.provider_type}
                    </span>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        isOpen
                          ? "bg-[#C83A32]/15 text-[#C83A32]"
                          : isEnabled
                          ? "bg-[#D9A44E]/15 text-[#1D2129]"
                          : "bg-white/80 text-[#6B7280]"
                      }`}
                    >
                      {isOpen
                        ? "Circuit Open"
                        : isEnabled
                        ? "Active"
                        : "Disabled"}
                    </span>
                  </div>
                  <h3 className="text-sm font-semibold text-[#1D2129]">
                    {lane.name}
                  </h3>
                  <p className="font-mono-tech truncate text-xs text-[#6B7280]">
                    {lane.model_id}
                  </p>
                  <p className="font-mono-tech truncate text-[11px] text-[#6B7280]">
                    {lane.base_url}
                  </p>
                </div>
                <div className="mt-4 flex items-center justify-between border-t border-white/80 pt-3 text-[11px] text-[#6B7280]">
                  <span>
                    Probe: {lane.last_probe_status ?? "unprobed"}
                  </span>
                  <span className="font-mono-tech">
                    {lane.last_probe_latency_ms != null
                      ? `${lane.last_probe_latency_ms} ms`
                      : "—"}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Recent Requests & Failovers */}
      <section className="liquid-glass p-6">
        <h2 className="mb-4 text-base font-semibold text-[#1D2129]">
          Recent Gateway Requests &amp; Failovers
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/80 text-[#6B7280]">
                <th className="pb-2.5 font-medium">Timestamp</th>
                <th className="pb-2.5 font-medium">Lane Used</th>
                <th className="pb-2.5 font-medium">Effort</th>
                <th className="pb-2.5 font-medium">Status</th>
                <th className="pb-2.5 font-medium">Latency</th>
                <th className="pb-2.5 font-medium">Failovers</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/60">
              {(data?.recent_requests ?? []).length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-[#6B7280]">
                    No gateway requests recorded yet. Send a chat completion to{" "}
                    <span className="font-mono-tech">http://127.0.0.1:18900/v1</span>.
                  </td>
                </tr>
              ) : (
                (data?.recent_requests ?? []).map((req) => {
                  let failovers: unknown[] = [];
                  try {
                    failovers = JSON.parse(req.fallback_chain || "[]");
                  } catch {
                    failovers = [];
                  }
                  const failed = req.http_status >= 400;
                  return (
                    <tr key={req.id} className="text-[#1D2129]">
                      <td className="font-mono-tech py-2.5 pr-4 text-[#6B7280]">
                        {formatTimestamp(req.timestamp)}
                      </td>
                      <td className="py-2.5 pr-4 font-medium">
                        {req.lane_name || req.lane_id || "None"}
                      </td>
                      <td className="py-2.5 pr-4">
                        <div className="flex items-center gap-1.5">
                          <span className="capitalize">{req.reasoning_effort}</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              req.effort_status === "applied"
                                ? "bg-[#D9A44E]/15 text-[#1D2129]"
                                : "border border-[#6B7280]/30 bg-white/60 text-[#6B7280]"
                            }`}
                          >
                            {req.effort_status ?? "applied"}
                          </span>
                        </div>
                      </td>
                      <td className="py-2.5 pr-4">
                        <span
                          className={`font-mono-tech rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                            failed
                              ? "bg-[#C83A32]/15 text-[#C83A32]"
                              : "bg-[#D9A44E]/15 text-[#1D2129]"
                          }`}
                        >
                          {req.http_status}
                        </span>
                      </td>
                      <td className="font-mono-tech py-2.5 pr-4">
                        {req.latency_ms} ms
                      </td>
                      <td className="font-mono-tech py-2.5 text-[#6B7280]">
                        {failovers.length > 0 ? `${failovers.length} skipped/failed` : "Direct"}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
