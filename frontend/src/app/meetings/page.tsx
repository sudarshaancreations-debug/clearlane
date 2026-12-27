"use client";

import React, { useCallback, useEffect, useState } from "react";
import { CheckSquare, Mic, Plus, Square } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface Meeting {
  id: string;
  title: string;
  summary: string;
  created_at: string;
}

interface ActionItem {
  id: string;
  description: string;
  completed: number;
}

interface MeetingDetail extends Meeting {
  decisions: string[];
  action_items: ActionItem[];
}

export default function MeetingsPage() {
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [detail, setDetail] = useState<MeetingDetail | null>(null);
  const [title, setTitle] = useState("");
  const [transcript, setTranscript] = useState("");

  const load = useCallback(async () => {
    const list = await apiFetch<Meeting[]>("/api/meetings");
    setMeetings(list);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const createMeeting = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !transcript.trim()) return;
    const created = await apiFetch<MeetingDetail>("/api/meetings", {
      method: "POST",
      body: JSON.stringify({ title: title.trim(), transcript: transcript.trim() }),
    });
    setTitle("");
    setTranscript("");
    setDetail(created);
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass p-6">
        <div className="flex items-center gap-2">
          <Mic className="h-5 w-5 text-[#D9A44E]" />
          <h1 className="text-2xl font-semibold text-[#1D2129]">Meeting Notes &amp; Action Items</h1>
        </div>
        <p className="mt-1 text-sm text-[#6B7280]">
          Paste meeting transcripts or upload audio (with optional Whisper/proxy STT) to extract decisions and action items.
        </p>
      </div>

      <form onSubmit={createMeeting} className="liquid-glass p-5 space-y-3">
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Meeting title" className="w-full rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" required />
        <textarea rows={4} value={transcript} onChange={(e) => setTranscript(e.target.value)} placeholder="Paste transcript... Lines with 'Decided:' or 'TODO:' / 'Action:' are extracted automatically." className="w-full rounded-xl border border-white bg-white/85 px-3 py-2 text-xs" required />
        <button type="submit" className="inline-flex items-center gap-1 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]">
          <Plus className="h-3.5 w-3.5" /> Extract Notes &amp; Actions
        </button>
      </form>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="liquid-glass p-5 space-y-2">
          <h2 className="text-sm font-semibold text-[#1D2129]">Saved Meetings ({meetings.length})</h2>
          {meetings.map((m) => (
            <button
              key={m.id}
              onClick={async () => setDetail(await apiFetch<MeetingDetail>(`/api/meetings/${m.id}`))}
              className="liquid-glass-subtle block w-full p-3 text-left text-xs hover:bg-white"
            >
              <strong className="text-[#1D2129]">{m.title}</strong>
              <p className="mt-0.5 truncate text-[#6B7280]">{m.summary}</p>
            </button>
          ))}
        </div>

        {detail && (
          <div className="liquid-glass p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1D2129]">{detail.title}</h2>
            <p className="text-xs text-[#6B7280]">{detail.summary}</p>
            <div className="space-y-1.5">
              <p className="text-xs font-semibold text-[#1D2129]">Action Item Inbox</p>
              {detail.action_items.map((a) => (
                <button
                  key={a.id}
                  onClick={async () => {
                    await apiFetch(`/api/meetings/action-items/${a.id}`, {
                      method: "PATCH",
                      body: JSON.stringify({ completed: a.completed === 0 }),
                    });
                    setDetail(await apiFetch<MeetingDetail>(`/api/meetings/${detail.id}`));
                  }}
                  className="liquid-glass-subtle flex w-full items-center gap-2 px-3 py-2 text-left text-xs"
                >
                  {a.completed === 1 ? (
                    <CheckSquare className="h-4 w-4 text-[#D9A44E]" />
                  ) : (
                    <Square className="h-4 w-4 text-[#6B7280]" />
                  )}
                  <span className={a.completed === 1 ? "line-through text-[#6B7280]" : "text-[#1D2129]"}>
                    {a.description}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
