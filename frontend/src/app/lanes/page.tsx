"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Download,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { apiFetch, formatBytes } from "@/lib/api";

interface Lane {
  id: string;
  name: string;
  priority: number;
  enabled: number;
  provider_type: string;
  base_url: string;
  model_id: string;
  api_key_env_var: string | null;
  supports_reasoning_effort: number;
  timeout_seconds: number;
  cooldown_seconds: number;
  failure_count: number;
  circuit_state: string;
  last_error: string | null;
  last_probe_status: string | null;
  last_probe_latency_ms: number | null;
  effort_status?: string;
  is_public_free_pool?: number;
  last_synced_models_json?: string;
  last_models_sync_at?: string | null;
}

interface OllamaModelInfo {
  name: string;
  size_bytes: number;
  ram_fit: string;
}

export default function LanesPage() {
  const [lanes, setLanes] = useState<Lane[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [modelSearch, setModelSearch] = useState<Record<string, string>>({});
  const [ollamaOnline, setOllamaOnline] = useState(false);
  const [ollamaModels, setOllamaModels] = useState<OllamaModelInfo[]>([]);
  const [pullName, setPullName] = useState("");
  const [pullStatus, setPullStatus] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [providerType, setProviderType] = useState("generic_openai");
  const [baseUrl, setBaseUrl] = useState("http://127.0.0.1:11434/v1");
  const [modelId, setModelId] = useState("");
  const [apiKeyEnvVar, setApiKeyEnvVar] = useState("");
  const [timeoutSec, setTimeoutSec] = useState(30);
  const [cooldownSec, setCooldownSec] = useState(30);
  const [supportsReasoning, setSupportsReasoning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [data, ol] = await Promise.all([
        apiFetch<Lane[]>("/api/lanes"),
        apiFetch<{ online: boolean; models: OllamaModelInfo[] }>("/api/ollama/models").catch(
          () => ({ online: false, models: [] })
        ),
      ]);
      setLanes(data);
      setOllamaOnline(ol.online);
      setOllamaModels(ol.models);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load lanes");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !baseUrl.trim() || !modelId.trim()) return;
    setBusyId("add");
    try {
      await apiFetch("/api/lanes", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          priority: lanes.length + 1,
          enabled: true,
          provider_type: providerType,
          base_url: baseUrl.trim(),
          model_id: modelId.trim(),
          api_key_env_var: apiKeyEnvVar.trim() || null,
          supports_reasoning_effort: supportsReasoning,
          timeout_seconds: Number(timeoutSec),
          cooldown_seconds: Number(cooldownSec),
        }),
      });
      setName("");
      setModelId("");
      setApiKeyEnvVar("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add lane");
    } finally {
      setBusyId(null);
    }
  };

  const toggleEnabled = async (lane: Lane) => {
    setBusyId(lane.id);
    try {
      await apiFetch(`/api/lanes/${lane.id}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: lane.enabled !== 1 }),
      });
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const resetBreaker = async (laneId: string) => {
    setBusyId(laneId);
    try {
      await apiFetch(`/api/lanes/${laneId}/reset-breaker`, { method: "POST" });
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const probeLane = async (laneId: string) => {
    setBusyId(laneId);
    try {
      await apiFetch(`/api/lanes/${laneId}/probe`, { method: "POST" });
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const syncLaneModels = async (laneId: string) => {
    setBusyId(laneId);
    try {
      const res = await apiFetch<{ ok: boolean; error?: string }>(
        `/api/lanes/${laneId}/sync-models`,
        { method: "POST" }
      );
      if (!res.ok && res.error) {
        setError(`Model sync for ${laneId}: ${res.error}`);
      } else {
        setError(null);
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Model sync failed");
    } finally {
      setBusyId(null);
    }
  };

  const selectLaneModel = async (laneId: string, selectedModel: string) => {
    setBusyId(laneId);
    try {
      await apiFetch(`/api/lanes/${laneId}`, {
        method: "PUT",
        body: JSON.stringify({ model_id: selectedModel }),
      });
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const deleteLane = async (laneId: string) => {
    setBusyId(laneId);
    try {
      await apiFetch(`/api/lanes/${laneId}`, { method: "DELETE" });
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const moveLane = async (index: number, dir: -1 | 1) => {
    const target = index + dir;
    if (target < 0 || target >= lanes.length) return;
    const copy = [...lanes];
    const [item] = copy.splice(index, 1);
    copy.splice(target, 0, item);
    await apiFetch("/api/lanes/reorder", {
      method: "POST",
      body: JSON.stringify({ lane_ids: copy.map((l) => l.id) }),
    });
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <h1 className="text-2xl font-semibold text-[#1D2129]">
          Multi-Lane Router &amp; Failover
        </h1>
        <p className="mt-1 text-sm text-[#6B7280]">
          Configure priority-ordered upstream lanes, circuit-breaker cooldowns, and env-var key references.
        </p>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      {/* Lanes List */}
      <div className="space-y-3">
        {lanes.map((lane, idx) => {
          const isOpen = lane.circuit_state === "open";
          return (
            <div key={lane.id} className="liquid-glass p-5">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono-tech rounded-lg bg-white/80 px-2 py-0.5 text-xs font-semibold text-[#1D2129]">
                      #{lane.priority}
                    </span>
                    <h2 className="text-base font-semibold text-[#1D2129]">
                      {lane.name}
                    </h2>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        isOpen
                          ? "bg-[#C83A32]/15 text-[#C83A32]"
                          : lane.enabled === 1
                          ? "bg-[#D9A44E]/15 text-[#1D2129]"
                          : "bg-white/80 text-[#6B7280]"
                      }`}
                    >
                      {isOpen
                        ? `Breaker Open (${lane.failure_count})`
                        : lane.enabled === 1
                        ? "Enabled"
                        : "Paused"}
                    </span>
                    <span className="font-mono-tech rounded-full bg-white/75 px-2.5 py-0.5 text-[11px] text-[#6B7280]">
                      {lane.provider_type}
                    </span>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        lane.effort_status === "applied"
                          ? "bg-[#D9A44E]/15 text-[#1D2129]"
                          : "border border-[#6B7280]/30 bg-white/60 text-[#6B7280]"
                      }`}
                    >
                      effort: {lane.effort_status ?? "unsupported"}
                    </span>
                    {lane.is_public_free_pool === 1 && (
                      <span className="rounded-full border border-[#C83A32]/50 bg-[#C83A32]/10 px-2.5 py-0.5 text-[11px] font-semibold text-[#C83A32]">
                        Public Free Pool · No Secrets
                      </span>
                    )}
                  </div>
                  <div className="font-mono-tech flex flex-wrap gap-x-4 gap-y-1 text-xs text-[#6B7280]">
                    <span>model: {lane.model_id}</span>
                    <span>url: {lane.base_url}</span>
                    <span>key_env: {lane.api_key_env_var ?? "none"}</span>
                    <span>
                      timeout: {lane.timeout_seconds}s / cooldown: {lane.cooldown_seconds}s
                    </span>
                    {lane.last_probe_status && (
                      <span>
                        probe: {lane.last_probe_status} ({lane.last_probe_latency_ms}ms)
                      </span>
                    )}
                  </div>
                  {lane.last_error && (
                    <p className="font-mono-tech text-xs text-[#C83A32]">
                      Last error: {lane.last_error}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={() => moveLane(idx, -1)}
                    disabled={idx === 0}
                    className="liquid-glass-subtle p-2 text-[#6B7280] hover:text-[#1D2129] disabled:opacity-40"
                    title="Move Up"
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => moveLane(idx, 1)}
                    disabled={idx === lanes.length - 1}
                    className="liquid-glass-subtle p-2 text-[#6B7280] hover:text-[#1D2129] disabled:opacity-40"
                    title="Move Down"
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                  </button>
                  <button
                    disabled={busyId === lane.id}
                    onClick={() => probeLane(lane.id)}
                    className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#1D2129] hover:bg-white"
                  >
                    <Activity className="h-3.5 w-3.5 text-[#D9A44E]" />
                    Probe
                  </button>
                  <button
                    disabled={busyId === lane.id}
                    onClick={() => syncLaneModels(lane.id)}
                    className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#1D2129] hover:bg-white"
                  >
                    Sync Models
                  </button>
                  <button
                    disabled={busyId === lane.id}
                    onClick={() => resetBreaker(lane.id)}
                    className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#1D2129] hover:bg-white"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Reset Breaker
                  </button>
                  <button
                    disabled={busyId === lane.id}
                    onClick={() => toggleEnabled(lane)}
                    className={`rounded-xl px-3 py-1.5 text-xs font-semibold ${
                      lane.enabled === 1
                        ? "bg-[#C83A32]/15 text-[#C83A32]"
                        : "bg-[#D9A44E] text-[#1D2129]"
                    }`}
                  >
                    {lane.enabled === 1 ? "Disable" : "Enable"}
                  </button>
                  <button
                    disabled={busyId === lane.id}
                    onClick={() => deleteLane(lane.id)}
                    className="liquid-glass-subtle p-2 text-[#C83A32] hover:bg-[#C83A32]/10"
                    title="Delete Lane"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {(() => {
                let synced: string[] = [];
                try {
                  synced = JSON.parse(lane.last_synced_models_json || "[]");
                } catch {
                  synced = [];
                }
                if (synced.length === 0) return null;
                const q = (modelSearch[lane.id] || "").trim().toLowerCase();
                const filtered = q
                  ? synced.filter((m) => m.toLowerCase().includes(q))
                  : synced;
                return (
                  <div className="mt-4 border-t border-white/75 pt-3 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[#6B7280]">
                        Synced Models ({synced.length}) — click to set default
                      </span>
                      <input
                        value={modelSearch[lane.id] || ""}
                        onChange={(e) =>
                          setModelSearch((prev) => ({
                            ...prev,
                            [lane.id]: e.target.value,
                          }))
                        }
                        placeholder="Filter models..."
                        className="font-mono-tech rounded-lg border border-white bg-white/80 px-2.5 py-1 text-xs text-[#1D2129] outline-none focus:border-[#D9A44E]"
                      />
                    </div>
                    <div className="flex max-h-28 flex-wrap gap-1.5 overflow-y-auto">
                      {filtered.slice(0, 40).map((mid) => {
                        const selected = lane.model_id === mid;
                        return (
                          <button
                            key={mid}
                            type="button"
                            onClick={() => selectLaneModel(lane.id, mid)}
                            className={`font-mono-tech rounded-lg px-2.5 py-1 text-[11px] transition-all ${
                              selected
                                ? "bg-[#D9A44E] font-semibold text-[#1D2129]"
                                : "bg-white/80 text-[#1D2129] hover:bg-white"
                            }`}
                          >
                            {mid}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })()}
            </div>
          );
        })}
      </div>

      {/* Add Lane Form */}
      <form onSubmit={handleAdd} className="liquid-glass p-6 space-y-4">
        <h2 className="text-base font-semibold text-[#1D2129]">Add New Lane</h2>
        <div className="grid gap-4 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              Lane Name
            </label>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Local LM Studio"
              className="w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              Provider Type
            </label>
            <select
              value={providerType}
              onChange={(e) => setProviderType(e.target.value)}
              className="w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
            >
              <option value="ollama_think">ollama_think</option>
              <option value="openai_reasoning">openai_reasoning</option>
              <option value="generic_openai">generic_openai</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              Model ID
            </label>
            <input
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder="qwen2.5:14b"
              className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              Base URL
            </label>
            <input
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              API Key Env Var Name (Optional)
            </label>
            <input
              value={apiKeyEnvVar}
              onChange={(e) => setApiKeyEnvVar(e.target.value)}
              placeholder="OPENAI_API_KEY"
              className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-[#6B7280]">
                Timeout (s)
              </label>
              <input
                type="number"
                value={timeoutSec}
                onChange={(e) => setTimeoutSec(Number(e.target.value))}
                className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129]"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[#6B7280]">
                Cooldown (s)
              </label>
              <input
                type="number"
                value={cooldownSec}
                onChange={(e) => setCooldownSec(Number(e.target.value))}
                className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3 py-2 text-sm text-[#1D2129]"
              />
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-4 pt-2">
          <label className="flex items-center gap-2 text-xs text-[#6B7280]">
            <input
              type="checkbox"
              checked={supportsReasoning}
              onChange={(e) => setSupportsReasoning(e.target.checked)}
              className="rounded border-[#D9A44E]"
            />
            Forward <span className="font-mono-tech">reasoning_effort</span> for generic_openai
          </label>
          <button
            type="submit"
            disabled={busyId === "add"}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129] hover:opacity-90"
          >
            <Plus className="h-4 w-4" />
            Add Lane
          </button>
        </div>
      </form>

      {/* Ollama Local Model Manager */}
      <div className="liquid-glass p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-[#1D2129]">
              Ollama Local Model Manager (16 GB MacBook Air Hints)
            </h2>
            <p className="text-xs text-[#6B7280]">
              Status: {ollamaOnline ? "Connected (127.0.0.1:11434)" : "Ollama offline"}
            </p>
          </div>
          <button
            type="button"
            onClick={async () => {
              await apiFetch("/api/ollama/refresh", { method: "POST" });
              await load();
            }}
            className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#1D2129]"
          >
            <RefreshCw className="h-3.5 w-3.5 text-[#D9A44E]" />
            Refresh Lane Catalog
          </button>
        </div>

        <div className="flex gap-2">
          <input
            value={pullName}
            onChange={(e) => setPullName(e.target.value)}
            placeholder="Pull model (e.g. llama3.2:latest or qwen2.5:7b)"
            className="font-mono-tech flex-1 rounded-xl border border-white bg-white/80 px-3 py-2 text-xs text-[#1D2129]"
          />
          <button
            type="button"
            disabled={!pullName.trim()}
            onClick={async () => {
              setPullStatus(`Pulling ${pullName.trim()}...`);
              await fetch("/api/ollama/pull", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name: pullName.trim() }),
              });
              setPullStatus(`Finished pull for ${pullName.trim()}`);
              setPullName("");
              await load();
            }}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]"
          >
            <Download className="h-3.5 w-3.5" />
            Pull Model
          </button>
        </div>
        {pullStatus && <p className="font-mono-tech text-xs text-[#6B7280]">{pullStatus}</p>}

        <div className="space-y-2">
          {ollamaModels.map((om) => (
            <div key={om.name} className="liquid-glass-subtle flex items-center justify-between px-4 py-2.5 text-xs">
              <div>
                <span className="font-mono-tech font-semibold text-[#1D2129]">{om.name}</span>
                <span className="ml-2 text-[#6B7280]">
                  {formatBytes(om.size_bytes)} · {om.ram_fit}
                </span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  await apiFetch(`/api/ollama/models/${encodeURIComponent(om.name)}`, {
                    method: "DELETE",
                  });
                  await load();
                }}
                className="text-[#C83A32]"
                title="Delete Ollama Model"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
