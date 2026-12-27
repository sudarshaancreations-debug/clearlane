"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Play, Plus, Route, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface RouterCfg {
  id: string;
  name: string;
  sticky_thread: number;
}

interface RouterRule {
  id: string;
  name: string;
  priority: number;
  match_mode: string;
  target_lane_id: string;
  target_model_id: string;
}

export default function RouterRulesPage() {
  const [routers, setRouters] = useState<RouterCfg[]>([]);
  const [selectedRouter, setSelectedRouter] = useState<string>("");
  const [rules, setRules] = useState<RouterRule[]>([]);
  const [rName, setRName] = useState("");
  const [ruleName, setRuleName] = useState("");
  const [keyword, setKeyword] = useState("");
  const [targetLane, setTargetLane] = useState("ollama-local");
  const [targetModel, setTargetModel] = useState("llama3.2:latest");
  const [simPrompt, setSimPrompt] = useState("");
  const [simResult, setSimResult] = useState<Record<string, unknown> | null>(null);

  const load = useCallback(async () => {
    const list = await apiFetch<RouterCfg[]>("/api/routers");
    setRouters(list);
    const activeId = selectedRouter || list[0]?.id || "";
    if (activeId) {
      setSelectedRouter(activeId);
      const rls = await apiFetch<RouterRule[]>(`/api/routers/${activeId}/rules`);
      setRules(rls);
    }
  }, [selectedRouter]);

  useEffect(() => {
    load();
  }, [load]);

  const createRouter = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rName.trim()) return;
    const created = await apiFetch<RouterCfg>("/api/routers", {
      method: "POST",
      body: JSON.stringify({ name: rName.trim(), sticky_thread: true }),
    });
    setRName("");
    setSelectedRouter(created.id);
    await load();
  };

  const addRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRouter || !ruleName.trim()) return;
    await apiFetch(`/api/routers/${selectedRouter}/rules`, {
      method: "POST",
      body: JSON.stringify({
        name: ruleName.trim(),
        priority: rules.length + 1,
        match_mode: "ALL",
        conditions: keyword.trim()
          ? [{ type: "keyword", op: "contains", value: keyword.trim() }]
          : [],
        target_lane_id: targetLane,
        target_model_id: targetModel,
      }),
    });
    setRuleName("");
    setKeyword("");
    await load();
  };

  const simulate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRouter) return;
    const res = await apiFetch<Record<string, unknown>>(
      `/api/routers/${selectedRouter}/simulate`,
      { method: "POST", body: JSON.stringify({ prompt: simPrompt }) }
    );
    setSimResult(res);
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Route className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">
            Rule-Based Model Router &amp; Simulator
          </h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Route prompts deterministically with ALL/ANY conditions, sticky thread routing, and dry-run simulation.
        </p>
      </div>

      <form onSubmit={createRouter} className="liquid-glass flex flex-wrap gap-2 p-5">
        <input
          value={rName}
          onChange={(e) => setRName(e.target.value)}
          placeholder="New Router Name (e.g. Coding Router)"
          className="flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs"
        />
        <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
          <Plus className="h-3.5 w-3.5" /> Create Router
        </button>
        {routers.length > 0 && (
          <select
            value={selectedRouter}
            onChange={(e) => setSelectedRouter(e.target.value)}
            className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs"
          >
            {routers.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        )}
      </form>

      {selectedRouter && (
        <>
          <form onSubmit={addRule} className="liquid-glass p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1D2129]">Add Routing Rule</h2>
            <div className="grid gap-3 md:grid-cols-4">
              <input value={ruleName} onChange={(e) => setRuleName(e.target.value)} placeholder="Rule name" className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" required />
              <input value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="Keyword (e.g. python)" className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
              <input value={targetLane} onChange={(e) => setTargetLane(e.target.value)} placeholder="Target lane" className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
              <input value={targetModel} onChange={(e) => setTargetModel(e.target.value)} placeholder="Target model" className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
            </div>
            <button type="submit" className="rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
              Add Rule
            </button>
          </form>

          <div className="liquid-glass p-5 space-y-2">
            <h2 className="text-sm font-semibold text-[#1D2129]">Rules ({rules.length})</h2>
            {rules.map((r) => (
              <div key={r.id} className="liquid-glass-subtle flex items-center justify-between px-4 py-2.5 text-xs">
                <span>
                  <strong>P{r.priority} · {r.name}</strong> ({r.match_mode}) →{" "}
                  <span className="font-mono-tech">{r.target_lane_id}/{r.target_model_id}</span>
                </span>
                <button
                  onClick={async () => {
                    await apiFetch(`/api/routers/rules/${r.id}`, { method: "DELETE" });
                    await load();
                  }}
                  className="text-[#C83A32]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>

          <form onSubmit={simulate} className="liquid-glass p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1D2129]">Rule Simulator (Dry Run)</h2>
            <div className="flex gap-2">
              <input
                value={simPrompt}
                onChange={(e) => setSimPrompt(e.target.value)}
                placeholder="Paste a sample prompt to test which rule fires..."
                className="flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs"
              />
              <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
                <Play className="h-3.5 w-3.5" /> Simulate
              </button>
            </div>
            {simResult && (
              <pre className="font-mono-tech rounded-xl bg-[#F0F2F5] p-3 text-xs text-[#1D2129] overflow-x-auto">
                {JSON.stringify(simResult, null, 2)}
              </pre>
            )}
          </form>
        </>
      )}
    </div>
  );
}
