"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Bookmark, FolderKanban, Globe, Plus, Search, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface Workspace {
  id: string;
  slug: string;
  name: string;
  chat_mode: string;
  rag_top_k: number;
}

interface WorkspaceDoc {
  id: string;
  filename: string;
  source_type: string;
  pinned: number;
  chunk_count: number;
  encoding: string;
}

interface MemoryItem {
  id: string;
  workspace_id: string | null;
  content: string;
}

export default function WorkspacesPage() {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [selectedWs, setSelectedWs] = useState("default");
  const [docs, setDocs] = useState<WorkspaceDoc[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [wsName, setWsName] = useState("");
  const [scrapeUrl, setScrapeUrl] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [searchHits, setSearchHits] = useState<Array<{ filename: string; content: string; score: number }>>([]);
  const [memText, setMemText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const wsList = await apiFetch<Workspace[]>("/api/workspaces");
    setWorkspaces(wsList);
    const [dList, mList] = await Promise.all([
      apiFetch<WorkspaceDoc[]>(`/api/workspaces/${selectedWs}/documents`),
      apiFetch<MemoryItem[]>(`/api/memories?workspace_id=${selectedWs}`),
    ]);
    setDocs(dList);
    setMemories(mList);
  }, [selectedWs]);

  useEffect(() => {
    load().catch((e) => setError(e instanceof Error ? e.message : "Load error"));
  }, [load]);

  const createWs = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wsName.trim()) return;
    await apiFetch("/api/workspaces", {
      method: "POST",
      body: JSON.stringify({ name: wsName.trim() }),
    });
    setWsName("");
    await load();
  };

  const handleScrape = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scrapeUrl.trim()) return;
    try {
      await apiFetch(`/api/workspaces/${selectedWs}/scrape`, {
        method: "POST",
        body: JSON.stringify({ urls: [scrapeUrl.trim()] }),
      });
      setScrapeUrl("");
      setError(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scrape failed");
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQ.trim()) return;
    const hits = await apiFetch<Array<{ filename: string; content: string; score: number }>>(
      `/api/workspaces/${selectedWs}/search`,
      { method: "POST", body: JSON.stringify({ query: searchQ.trim(), top_k: 4 }) }
    );
    setSearchHits(hits);
  };

  const addMem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!memText.trim()) return;
    await apiFetch("/api/memories", {
      method: "POST",
      body: JSON.stringify({ content: memText.trim(), workspace_id: selectedWs }),
    });
    setMemText("");
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass flex flex-wrap items-center justify-between gap-4 p-6">
        <div>
          <div className="flex items-center gap-2">
            <FolderKanban className="h-5 w-5 text-[#D9A44E]" />
            <h1 className="text-2xl font-semibold text-[#1D2129]">
              Workspaces, Embedded RAG &amp; Memories
            </h1>
          </div>
          <p className="mt-1 text-sm text-[#6B7280]">
            Manage isolated RAG workspaces, pin key documents, scrape public URLs, and curate workspace memories.
          </p>
        </div>
        <select
          value={selectedWs}
          onChange={(e) => setSelectedWs(e.target.value)}
          className="font-mono-tech rounded-xl border border-white bg-white/85 px-3 py-2 text-xs font-semibold text-[#1D2129]"
        >
          {workspaces.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name} ({w.slug})
            </option>
          ))}
        </select>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-4 py-2.5 text-xs text-[#C83A32]">
          {error}
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <form onSubmit={createWs} className="liquid-glass p-5 space-y-3">
          <h2 className="text-sm font-semibold text-[#1D2129]">Create Workspace</h2>
          <div className="flex gap-2">
            <input
              value={wsName}
              onChange={(e) => setWsName(e.target.value)}
              placeholder="Project Alpha"
              className="flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs text-[#1D2129]"
            />
            <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-3 py-2 text-xs font-semibold text-[#1D2129]">
              <Plus className="h-3.5 w-3.5" /> Add
            </button>
          </div>
        </form>

        <form onSubmit={handleScrape} className="liquid-glass p-5 space-y-3">
          <h2 className="text-sm font-semibold text-[#1D2129]">SSRF-Safe URL Scrape</h2>
          <div className="flex gap-2">
            <input
              value={scrapeUrl}
              onChange={(e) => setScrapeUrl(e.target.value)}
              placeholder="https://example.com/docs"
              className="font-mono-tech flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs text-[#1D2129]"
            />
            <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-3 py-2 text-xs font-semibold text-[#1D2129]">
              <Globe className="h-3.5 w-3.5" /> Scrape
            </button>
          </div>
        </form>
      </div>

      {/* Documents & Search */}
      <div className="liquid-glass p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-[#1D2129]">Indexed Documents ({docs.length})</h2>
          <form onSubmit={handleSearch} className="flex gap-2">
            <input
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              placeholder="Test hybrid RAG search..."
              className="rounded-xl border border-white bg-white/85 px-3 py-1.5 text-xs text-[#1D2129]"
            />
            <button type="submit" className="liquid-glass-subtle inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold">
              <Search className="h-3.5 w-3.5 text-[#D9A44E]" /> Search
            </button>
          </form>
        </div>

        <div className="space-y-2">
          {docs.map((d) => (
            <div key={d.id} className="liquid-glass-subtle flex items-center justify-between px-4 py-2.5 text-xs">
              <div>
                <span className="font-mono-tech font-semibold text-[#1D2129]">{d.filename}</span>
                <span className="ml-2 text-[#6B7280]">
                  {d.chunk_count} chunks · {d.encoding} · {d.source_type}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={async () => {
                    await apiFetch(`/api/workspaces/${selectedWs}/documents/${d.id}/pin?pinned=${d.pinned === 0}`, { method: "PATCH" });
                    await load();
                  }}
                  className={`rounded-lg px-2 py-1 text-[11px] font-semibold ${
                    d.pinned === 1 ? "bg-[#D9A44E] text-[#1D2129]" : "bg-white text-[#6B7280]"
                  }`}
                >
                  <Bookmark className="inline h-3 w-3 mr-1" />
                  {d.pinned === 1 ? "Pinned" : "Pin"}
                </button>
                <button
                  onClick={async () => {
                    await apiFetch(`/api/workspaces/${selectedWs}/documents/${d.id}`, { method: "DELETE" });
                    await load();
                  }}
                  className="text-[#C83A32]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>

        {searchHits.length > 0 && (
          <div className="space-y-2 border-t border-white/80 pt-3">
            <p className="text-xs font-semibold text-[#6B7280]">Hybrid Search Citations</p>
            {searchHits.map((h, i) => (
              <div key={i} className="liquid-glass-subtle p-3 text-xs">
                <p className="font-mono-tech font-semibold text-[#D9A44E]">
                  [{i + 1}] {h.filename} (score: {h.score})
                </p>
                <p className="mt-1 text-[#1D2129]">{h.content.slice(0, 260)}</p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Memories */}
      <div className="liquid-glass p-6 space-y-3">
        <h2 className="text-base font-semibold text-[#1D2129]">Workspace &amp; Global Memories</h2>
        <form onSubmit={addMem} className="flex gap-2">
          <input
            value={memText}
            onChange={(e) => setMemText(e.target.value)}
            placeholder="Add a persistent memory for this workspace..."
            className="flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs text-[#1D2129]"
          />
          <button type="submit" className="rounded-xl bg-[#D9A44E] px-3.5 py-2 text-xs font-semibold text-[#1D2129]">
            Save Memory
          </button>
        </form>
        <div className="space-y-1.5">
          {memories.map((m) => (
            <div key={m.id} className="liquid-glass-subtle flex items-center justify-between px-3.5 py-2 text-xs">
              <span>{m.content}</span>
              <button
                onClick={async () => {
                  await apiFetch(`/api/memories/${m.id}`, { method: "DELETE" });
                  await load();
                }}
                className="text-[#C83A32]"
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
