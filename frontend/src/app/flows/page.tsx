"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Play, Plus, Trash2, Workflow } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface FlowItem {
  id: string;
  name: string;
  description: string;
  nodes_json: string;
}

export default function FlowsPage() {
  const [flows, setFlows] = useState<FlowItem[]>([]);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [runOut, setRunOut] = useState<Record<string, unknown> | null>(null);

  const load = useCallback(async () => {
    setFlows(await apiFetch<FlowItem[]>("/api/flows"));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const createFlow = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    await apiFetch("/api/flows", {
      method: "POST",
      body: JSON.stringify({
        name: name.trim(),
        description: desc.trim(),
        nodes: [
          { id: "start", type: "start", config: {} },
          { id: "rag", type: "rag_search", config: { query: "{{input}}", output_var: "ctx" } },
          { id: "end", type: "end", config: { output: "RAG hits: {{ctx}}" } },
        ],
      }),
    });
    setName("");
    setDesc("");
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Workflow className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">Visual Flow Builder</h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Declarative JSON DAG workflows with {"{{var}}"} templates, RAG/LLM steps, and dry-run execution (zero eval/exec).
        </p>
      </div>

      <form onSubmit={createFlow} className="liquid-glass grid gap-3 p-5 md:grid-cols-3">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Flow name" className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" required />
        <input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Description" className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
        <button type="submit" className="inline-flex items-center justify-center gap-1 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
          <Plus className="h-3.5 w-3.5" /> Create Starter Flow
        </button>
      </form>

      <div className="space-y-3">
        {flows.map((f) => (
          <div key={f.id} className="liquid-glass flex flex-wrap items-center justify-between gap-3 p-5">
            <div>
              <strong className="text-sm text-[#1D2129]">{f.name}</strong>
              <p className="text-xs text-[#6B7280]">{f.description || "Declarative RAG/LLM DAG"}</p>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={async () => {
                  const res = await apiFetch<Record<string, unknown>>(`/api/flows/${f.id}/run`, {
                    method: "POST",
                    body: JSON.stringify({ input_vars: { input: "summary" } }),
                  });
                  setRunOut(res);
                }}
                className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-3 py-1.5 text-xs font-semibold text-[#1D2129]"
              >
                <Play className="h-3.5 w-3.5" /> Dry Run
              </button>
              <button onClick={async () => { await apiFetch(`/api/flows/${f.id}`, { method: "DELETE" }); await load(); }} className="p-1.5 text-[#C83A32]">
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          </div>
        ))}
      </div>

      {runOut && (
        <pre className="liquid-glass font-mono-tech overflow-x-auto p-4 text-xs text-[#1D2129]">
          {JSON.stringify(runOut, null, 2)}
        </pre>
      )}
    </div>
  );
}
