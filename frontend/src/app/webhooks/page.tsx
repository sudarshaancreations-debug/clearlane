"use client";

import React, { useCallback, useEffect, useState } from "react";
import { RotateCcw, ShieldCheck, ShieldOff } from "lucide-react";
import { apiFetch, formatTimestamp } from "@/lib/api";

interface DlqEntry {
  id: string;
  event_type: string | null;
  status: string;
  http_status: number;
  reason: string;
  replay_count: number;
  created_at: string;
  last_replayed_at: string | null;
}

interface SettingsSummary {
  secrets: Record<string, { configured: boolean; prefix: string | null }>;
}

export default function WebhooksPage() {
  const [dlq, setDlq] = useState<DlqEntry[]>([]);
  const [secretConfigured, setSecretConfigured] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [dlqRes, settingsRes] = await Promise.all([
        apiFetch<DlqEntry[]>("/api/webhooks/dlq"),
        apiFetch<SettingsSummary>("/api/settings"),
      ]);
      setDlq(dlqRes);
      setSecretConfigured(Boolean(settingsRes.secrets?.WEBHOOK_SIGNING_SECRET?.configured));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load webhooks");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const replay = async (id: string) => {
    setBusyId(id);
    try {
      await apiFetch(`/api/webhooks/dlq/${id}/replay`, { method: "POST" });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Replay failed");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass flex flex-col gap-4 p-6 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-[#1D2129]">
            HMAC Webhooks &amp; Dead-Letter Queue
          </h1>
          <p className="mt-1 text-sm text-[#6B7280]">
            Constant-time HMAC-SHA256 verification with 300s replay-window protection and one-click DLQ replay.
          </p>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-semibold ${
            secretConfigured
              ? "bg-[#D9A44E]/15 text-[#1D2129]"
              : "bg-[#C83A32]/15 text-[#C83A32]"
          }`}
        >
          {secretConfigured ? (
            <>
              <ShieldCheck className="h-4 w-4 text-[#D9A44E]" />
              WEBHOOK_SIGNING_SECRET Configured
            </>
          ) : (
            <>
              <ShieldOff className="h-4 w-4 text-[#C83A32]" />
              WEBHOOK_SIGNING_SECRET Not Set
            </>
          )}
        </span>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      {/* Header Format Guide */}
      <div className="liquid-glass p-6 space-y-3">
        <h2 className="text-base font-semibold text-[#1D2129]">
          Inbound Webhook Contract
        </h2>
        <div className="liquid-glass-subtle font-mono-tech space-y-1.5 p-4 text-xs text-[#1D2129]">
          <p>POST http://127.0.0.1:18900/api/webhooks/trigger</p>
          <p className="text-[#6B7280]">
            X-Timestamp: &lt;unix-epoch-seconds&gt; (must be within ±300s)
          </p>
          <p className="text-[#6B7280]">
            X-Signature-256: sha256=&lt;hmac-sha256-hex-of-raw-body&gt;
          </p>
          <p className="text-[#6B7280]">
            Events: sync.rescan | lane.probe | reasoning.set
          </p>
        </div>
      </div>

      {/* DLQ Table */}
      <div className="liquid-glass p-6">
        <h2 className="mb-4 text-base font-semibold text-[#1D2129]">
          Dead-Letter Queue &amp; Rejected Deliveries
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/80 text-[#6B7280]">
                <th className="pb-2.5 font-medium">Event</th>
                <th className="pb-2.5 font-medium">Status</th>
                <th className="pb-2.5 font-medium">HTTP</th>
                <th className="pb-2.5 font-medium">Reason</th>
                <th className="pb-2.5 font-medium">Created</th>
                <th className="pb-2.5 font-medium">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/60">
              {dlq.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-[#6B7280]">
                    No rejected or failed webhook deliveries in DLQ.
                  </td>
                </tr>
              ) : (
                dlq.map((item) => {
                  const isBad = item.status === "rejected" || item.status === "failed";
                  return (
                    <tr key={item.id}>
                      <td className="font-mono-tech py-2.5 pr-4 text-[#1D2129]">
                        {item.event_type ?? "unknown"}
                      </td>
                      <td className="py-2.5 pr-4">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                            isBad
                              ? "bg-[#C83A32]/15 text-[#C83A32]"
                              : "bg-[#D9A44E]/15 text-[#1D2129]"
                          }`}
                        >
                          {item.status}
                        </span>
                      </td>
                      <td className="font-mono-tech py-2.5 pr-4 text-[#6B7280]">
                        {item.http_status}
                      </td>
                      <td className="max-w-xs truncate py-2.5 pr-4 text-[#1D2129]">
                        {item.reason}
                      </td>
                      <td className="font-mono-tech py-2.5 pr-4 text-[#6B7280]">
                        {formatTimestamp(item.created_at)}
                      </td>
                      <td className="py-2.5">
                        <button
                          disabled={busyId === item.id}
                          onClick={() => replay(item.id)}
                          className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1 text-xs font-medium text-[#1D2129] hover:bg-white"
                        >
                          <RotateCcw className="h-3 w-3 text-[#D9A44E]" />
                          Replay ({item.replay_count})
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
