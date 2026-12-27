"use client";

import React, { useCallback, useEffect, useState } from "react";
import { BarChart3 } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface LaneStat {
  lane_id: string;
  requests: number;
  tokens: number;
  avg_latency_ms: number;
}

interface AnalyticsSummary {
  total_requests: number;
  total_tokens: number;
  failover_count: number;
  estimated_spend_usd: number;
  daily_budget_usd: number;
  budget_exceeded: boolean;
  by_lane: LaneStat[];
}

export default function AnalyticsPage() {
  const [data, setData] = useState<AnalyticsSummary | null>(null);

  const load = useCallback(async () => {
    setData(await apiFetch<AnalyticsSummary>("/api/analytics/summary"));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const maxReq = Math.max(1, ...(data?.by_lane ?? []).map((l) => l.requests));

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <BarChart3 className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">Quota, Cost &amp; Latency Analytics</h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Local token usage, per-lane failover counts, average latency, and soft BYOK budget alerts.
        </p>
      </div>

      {data?.budget_exceeded && (
        <div className="liquid-glass border-[#C83A32]/50 bg-[#C83A32]/10 px-5 py-3 text-xs font-semibold text-[#C83A32]">
          Soft daily budget exceeded (${data.estimated_spend_usd} / ${data.daily_budget_usd}).
        </div>
      )}

      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <div className="liquid-glass p-5">
          <p className="text-xs text-[#6B7280]">Total Requests</p>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">{data?.total_requests ?? 0}</p>
        </div>
        <div className="liquid-glass p-5">
          <p className="text-xs text-[#6B7280]">Total Tokens</p>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">{data?.total_tokens ?? 0}</p>
        </div>
        <div className="liquid-glass p-5">
          <p className="text-xs text-[#6B7280]">Failovers</p>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#C83A32]">{data?.failover_count ?? 0}</p>
        </div>
        <div className="liquid-glass p-5">
          <p className="text-xs text-[#6B7280]">Est. BYOK Spend</p>
          <p className="font-mono-tech mt-2 text-2xl font-semibold text-[#1D2129]">${data?.estimated_spend_usd ?? 0}</p>
        </div>
      </div>

      <div className="liquid-glass p-6 space-y-3">
        <h2 className="text-base font-semibold text-[#1D2129]">Requests &amp; Latency by Lane</h2>
        {(data?.by_lane ?? []).map((lane) => (
          <div key={lane.lane_id} className="space-y-1 text-xs">
            <div className="flex justify-between font-mono-tech">
              <span>{lane.lane_id}</span>
              <span className="text-[#6B7280]">{lane.requests} req · {lane.tokens} tok · {lane.avg_latency_ms} ms</span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-[#E5E7EB]">
              <div
                className="h-full bg-[#D9A44E]"
                style={{ width: `${Math.max(4, Math.round((lane.requests / maxReq) * 100))}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
