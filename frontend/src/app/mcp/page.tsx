"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Plug, Plus, RefreshCw, Square, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface McpServer {
  id: string;
  name: string;
  transport: string;
  command: string | null;
  url: string | null;
  timeout_s: number;
  forward_identity: number;
  status: string;
  last_error: string | null;
}

export default function McpPage() {
  const [servers, setServers] = useState<McpServer[]>([]);
  const [name, setName] = useState("");
  const [transport, setTransport] = useState("stdio");
  const [command, setCommand] = useState("npx");
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setServers(await apiFetch<McpServer[]>("/api/v1/mcp-servers"));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const addServer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      await apiFetch("/api/v1/mcp-servers", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          transport,
          command: transport === "stdio" ? command.trim() : null,
          url: transport !== "stdio" ? url.trim() : null,
        }),
      });
      setName("");
      setError(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add MCP server");
    }
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Plug className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">MCP Client Manager</h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Connect stdio, SSE, or Streamable HTTP MCP servers with allowlist command validation and tool toggles.
        </p>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-4 py-2.5 text-xs text-[#C83A32]">
          {error}
        </div>
      )}

      <form onSubmit={addServer} className="liquid-glass grid gap-3 p-5 md:grid-cols-4">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Server name" className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" required />
        <select value={transport} onChange={(e) => setTransport(e.target.value)} className="rounded-xl border border-white bg-white/85 px-3 py-2 text-xs">
          <option value="stdio">stdio</option>
          <option value="sse">sse</option>
          <option value="streamable_http">streamable_http</option>
        </select>
        {transport === "stdio" ? (
          <input value={command} onChange={(e) => setCommand(e.target.value)} placeholder="Command (npx/uvx/python3)" className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
        ) : (
          <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="http://127.0.0.1:..." className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
        )}
        <button type="submit" className="inline-flex items-center justify-center gap-1 rounded-xl bg-[#D9A44E] px-3 py-2 text-xs font-semibold text-[#1D2129]">
          <Plus className="h-3.5 w-3.5" /> Add Server
        </button>
      </form>

      <div className="space-y-3">
        {servers.map((s) => (
          <div key={s.id} className="liquid-glass flex flex-wrap items-center justify-between gap-3 p-5">
            <div>
              <div className="flex items-center gap-2">
                <strong className="text-sm text-[#1D2129]">{s.name}</strong>
                <span className="font-mono-tech rounded-full bg-white/80 px-2 py-0.5 text-[11px] text-[#6B7280]">{s.transport}</span>
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${s.status === "connected" ? "bg-[#D9A44E]/15 text-[#1D2129]" : "bg-[#C83A32]/15 text-[#C83A32]"}`}>
                  {s.status}
                </span>
              </div>
              {s.last_error && <p className="mt-1 text-xs text-[#C83A32]">{s.last_error}</p>}
            </div>
            <div className="flex items-center gap-2">
              <button onClick={async () => { await apiFetch(`/api/v1/mcp-servers/${s.id}/reload`, { method: "POST" }); await load(); }} className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium">
                <RefreshCw className="h-3.5 w-3.5 text-[#D9A44E]" /> Reload
              </button>
              <button onClick={async () => { await apiFetch(`/api/v1/mcp-servers/${s.id}/stop`, { method: "POST" }); await load(); }} className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium">
                <Square className="h-3.5 w-3.5" /> Stop
              </button>
              <button onClick={async () => { await apiFetch(`/api/v1/mcp-servers/${s.id}`, { method: "DELETE" }); await load(); }} className="p-1.5 text-[#C83A32]">
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
