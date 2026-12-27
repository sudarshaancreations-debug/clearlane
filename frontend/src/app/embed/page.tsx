"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Code2, Plus, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface EmbedItem {
  id: string;
  workspace_id: string;
  title: string;
  allowed_origins_json: string;
  threads_enabled: number;
  rate_limit_rpm: number;
}

export default function EmbedPage() {
  const [embeds, setEmbeds] = useState<EmbedItem[]>([]);
  const [title, setTitle] = useState("Local Docs Widget");
  const [threads, setThreads] = useState(true);

  const load = useCallback(async () => {
    setEmbeds(await apiFetch<EmbedItem[]>("/api/embeds"));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const createEmbed = async (e: React.FormEvent) => {
    e.preventDefault();
    await apiFetch("/api/embeds", {
      method: "POST",
      body: JSON.stringify({
        workspace_id: "default",
        title: title.trim(),
        threads_enabled: threads,
      }),
    });
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Code2 className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">Embeddable Chat Widget</h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Generate origin-restricted, rate-limited frosted glass chat widget snippets for local web apps.
        </p>
      </div>

      <form onSubmit={createEmbed} className="liquid-glass flex flex-wrap items-center gap-3 p-5">
        <input value={title} onChange={(e) => setTitle(e.target.value)} className="flex-1 rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" />
        <label className="flex items-center gap-1.5 text-xs text-[#6B7280]">
          <input type="checkbox" checked={threads} onChange={(e) => setThreads(e.target.checked)} />
          Multiple threads
        </label>
        <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
          <Plus className="h-3.5 w-3.5" /> Create Embed
        </button>
      </form>

      <div className="space-y-3">
        {embeds.map((em) => (
          <div key={em.id} className="liquid-glass p-5 space-y-2">
            <div className="flex items-center justify-between">
              <strong className="text-sm text-[#1D2129]">{em.title}</strong>
              <button onClick={async () => { await apiFetch(`/api/embeds/${em.id}`, { method: "DELETE" }); await load(); }} className="text-[#C83A32]">
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
            <pre className="font-mono-tech overflow-x-auto rounded-xl bg-[#F0F2F5] p-3 text-xs text-[#1D2129]">
              {`<script src="http://127.0.0.1:18900/clearlane-embed.js" data-embed-id="${em.id}" data-threads="${em.threads_enabled ? "on" : "off"}"></script>`}
            </pre>
          </div>
        ))}
      </div>
    </div>
  );
}
