"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Scale, Send, ThumbsUp } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface ChatModel {
  model_id: string;
  lane_id: string;
  lane_name: string;
}

interface ArenaSide {
  ok: boolean;
  lane_id: string;
  model_id: string;
  content?: string;
  error?: string;
  latency_ms: number;
  effort_status?: string;
}

export default function ArenaPage() {
  const [models, setModels] = useState<ChatModel[]>([]);
  const [selA, setSelA] = useState(0);
  const [selB, setSelB] = useState(1);
  const [prompt, setPrompt] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<{ a: ArenaSide; b: ArenaSide } | null>(null);
  const [voted, setVoted] = useState<string | null>(null);

  const load = useCallback(async () => {
    const m = await apiFetch<ChatModel[]>("/api/chat/models");
    setModels(m);
    if (m.length > 1) setSelB(1);
    else setSelB(0);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const runArena = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || models.length === 0) return;
    const mA = models[selA] ?? models[0];
    const mB = models[selB] ?? models[0];
    setRunning(true);
    setVoted(null);
    try {
      const res = await apiFetch<{ a: ArenaSide; b: ArenaSide }>("/api/arena/run", {
        method: "POST",
        body: JSON.stringify({
          prompt: prompt.trim(),
          model_a: mA.model_id,
          lane_a: mA.lane_id,
          model_b: mB.model_id,
          lane_b: mB.lane_id,
        }),
      });
      setResult(res);
    } finally {
      setRunning(false);
    }
  };

  const castVote = async (winner: "a" | "b" | "tie") => {
    if (!result) return;
    await apiFetch("/api/arena/vote", {
      method: "POST",
      body: JSON.stringify({
        prompt,
        model_a: result.a.model_id,
        lane_a: result.a.lane_id,
        model_b: result.b.model_id,
        lane_b: result.b.lane_id,
        winner,
        latency_a_ms: result.a.latency_ms,
        latency_b_ms: result.b.latency_ms,
      }),
    });
    setVoted(winner);
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Scale className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">
            Side-by-Side Model Arena
          </h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Send one prompt to two synced models in parallel, compare latency and effort status, and record local votes.
        </p>
      </div>

      <form onSubmit={runArena} className="liquid-glass p-6 space-y-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">Model A</label>
            <select
              value={selA}
              onChange={(e) => setSelA(Number(e.target.value))}
              className="font-mono-tech w-full rounded-xl border border-white bg-white/85 px-3 py-2 text-xs text-[#1D2129]"
            >
              {models.map((m, idx) => (
                <option key={`a-${m.lane_id}-${m.model_id}`} value={idx}>
                  {m.model_id} ({m.lane_id})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">Model B</label>
            <select
              value={selB}
              onChange={(e) => setSelB(Number(e.target.value))}
              className="font-mono-tech w-full rounded-xl border border-white bg-white/85 px-3 py-2 text-xs text-[#1D2129]"
            >
              {models.map((m, idx) => (
                <option key={`b-${m.lane_id}-${m.model_id}`} value={idx}>
                  {m.model_id} ({m.lane_id})
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="flex gap-2">
          <input
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Enter a prompt to compare both models..."
            className="flex-1 rounded-xl border border-white bg-white/85 px-3.5 py-2.5 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
          />
          <button
            type="submit"
            disabled={running}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]"
          >
            <Send className="h-3.5 w-3.5" />
            {running ? "Running..." : "Compare"}
          </button>
        </div>
      </form>

      {result && (
        <div className="grid gap-4 md:grid-cols-2">
          {(["a", "b"] as const).map((side) => {
            const item = result[side];
            return (
              <div key={side} className="liquid-glass flex flex-col justify-between p-5 space-y-3">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-tech text-xs font-semibold text-[#1D2129]">
                      {item.model_id} · {item.lane_id}
                    </span>
                    <span className="font-mono-tech rounded-full bg-white/80 px-2.5 py-0.5 text-[11px] text-[#6B7280]">
                      {item.latency_ms} ms
                    </span>
                  </div>
                  <p className="mt-3 whitespace-pre-wrap text-sm text-[#1D2129]">
                    {item.ok ? item.content : item.error}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => castVote(side)}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold ${
                    voted === side
                      ? "bg-[#D9A44E] text-[#1D2129]"
                      : "liquid-glass-subtle text-[#1D2129]"
                  }`}
                >
                  <ThumbsUp className="h-3.5 w-3.5" />
                  {voted === side ? "Voted Winner" : `Vote Model ${side.toUpperCase()}`}
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
