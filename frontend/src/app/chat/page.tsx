"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftRight,
  Check,
  ChevronDown,
  Copy,
  Download,
  GitFork,
  ImagePlus,
  Mic,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Send,
  Shield,
  Square,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Volume2,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  MASCOTS,
  MascotAvatar,
  MascotId,
  MascotState,
  MascotSwitcherBar,
} from "@/components/MascotCompanion";

interface ChatModel {
  model_id: string;
  lane_id: string;
  lane_name: string;
  lane_priority: number;
  tier: number;
  tier_label: string;
  approx_score: number;
  estimated_context_window: number;
  tags: string[];
  is_public_free_pool: boolean;
  cooldown_remaining_s: number;
  available: boolean;
  match_confidence: string;
  match_label?: string;
  why?: string;
}

interface ChatSession {
  id: string;
  title: string;
  selected_model: string;
  selected_lane: string;
  mascot_id: MascotId;
  reasoning_effort: "low" | "medium" | "high";
  max_tokens: number;
  privacy_mode: number;
  updated_at: string;
}

interface ChatMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  model_used?: string | null;
  lane_used?: string | null;
  is_free_pool?: number;
  effort_status?: string | null;
  finish_reason?: string | null;
  rating?: number;
  status?: string;
}

interface LimitState {
  reason: "rate_limit" | "context_overflow" | "output_length" | "lane_down";
  message: string;
  current_model: string;
  current_lane: string;
  alternatives: ChatModel[];
}

const STARTER_PROMPTS = [
  "Explain this repo architecture",
  "Debug a FastAPI route",
  "Compare synced Tier 1 models",
];

function RenderMessageContent({ text }: { text: string }) {
  const parts = text.split(/(```[\s\S]*?```)/g);
  return (
    <div className="space-y-2 text-sm leading-relaxed text-[#1D2129]">
      {parts.map((part, idx) => {
        if (part.startsWith("```") && part.endsWith("```")) {
          const inner = part.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\n/, "");
          return (
            <pre
              key={idx}
              className="font-mono-tech overflow-x-auto rounded-xl border border-[#E5E7EB] bg-[#F0F2F5] p-3 text-xs text-[#1D2129]"
            >
              <code>{inner}</code>
            </pre>
          );
        }
        return (
          <p key={idx} className="whitespace-pre-wrap break-words">
            {part}
          </p>
        );
      })}
    </div>
  );
}

export default function ChatPage() {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSession, setActiveSession] = useState<ChatSession | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [models, setModels] = useState<ChatModel[]>([]);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState("");
  const [input, setInput] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [mascotState, setMascotState] = useState<MascotState>("idle");
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [limitState, setLimitState] = useState<LimitState | null>(null);
  const [syncingModels, setSyncingModels] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [exportFmt, setExportFmt] = useState<"md" | "csv" | "pdf" | "pptx">("md");
  const [attachedImage, setAttachedImage] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadModels = useCallback(async () => {
    const data = await apiFetch<ChatModel[]>("/api/chat/models");
    setModels(data);
    return data;
  }, []);

  const loadSessions = useCallback(async () => {
    const list = await apiFetch<ChatSession[]>("/api/chat/sessions");
    setSessions(list);
    return list;
  }, []);

  const loadMessages = useCallback(async (sid: string) => {
    const msgs = await apiFetch<ChatMessage[]>(`/api/chat/sessions/${sid}/messages`);
    setMessages(msgs);
  }, []);

  const createNewSession = useCallback(
    async (overrideModel?: string, overrideLane?: string) => {
      const created = await apiFetch<ChatSession>("/api/chat/sessions", {
        method: "POST",
        body: JSON.stringify({
          title: "New Chat",
          mascot_id: "orin",
          selected_model: overrideModel,
          selected_lane: overrideLane,
        }),
      });
      await loadSessions();
      setActiveSession(created);
      setMessages([]);
      setLimitState(null);
      setMascotState("idle");
      return created;
    },
    [loadSessions]
  );

  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const [, sessList] = await Promise.all([loadModels(), loadSessions()]);
        if (!mounted) return;
        if (sessList.length > 0) {
          setActiveSession(sessList[0]);
          await loadMessages(sessList[0].id);
        } else {
          await createNewSession();
        }
      } catch (err) {
        if (mounted) {
          setError(err instanceof Error ? err.message : "Failed to initialize chat");
        }
      }
    })();
    return () => {
      mounted = false;
    };
  }, [createNewSession, loadMessages, loadModels, loadSessions]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streamingText, limitState]);

  const currentModelMeta = useMemo(() => {
    if (!activeSession) return null;
    return (
      models.find(
        (m) =>
          m.model_id === activeSession.selected_model &&
          m.lane_id === activeSession.selected_lane
      ) ??
      models.find((m) => m.model_id === activeSession.selected_model) ??
      null
    );
  }, [activeSession, models]);

  const estTokens = useMemo(() => {
    const msgChars = messages.reduce((acc, m) => acc + m.content.length + 16, 0);
    return Math.round((msgChars + input.length) / 4);
  }, [messages, input]);

  const contextLimit = currentModelMeta?.estimated_context_window ?? 32768;
  const usageRatio = Math.min(1, estTokens / Math.max(contextLimit, 1));

  const patchSession = async (patch: Partial<ChatSession>) => {
    if (!activeSession) return;
    const updated = await apiFetch<ChatSession>(
      `/api/chat/sessions/${activeSession.id}`,
      {
        method: "PATCH",
        body: JSON.stringify(patch),
      }
    );
    setActiveSession(updated);
    setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
  };

  const syncAllLaneModels = async () => {
    setSyncingModels(true);
    try {
      await apiFetch("/api/lanes/ofm-free/sync-models", { method: "POST" }).catch(() => null);
      await loadModels();
    } finally {
      setSyncingModels(false);
    }
  };

  const openManualSwap = async () => {
    if (!activeSession) return;
    const alts = await apiFetch<ChatModel[]>("/api/chat/recommend-alternatives", {
      method: "POST",
      body: JSON.stringify({
        current_model: activeSession.selected_model,
        current_lane: activeSession.selected_lane,
        reason: usageRatio >= 0.8 ? "context_overflow" : "rate_limit",
        estimated_tokens: estTokens,
        privacy_mode: activeSession.privacy_mode === 1,
      }),
    });
    setLimitState({
      reason: usageRatio >= 0.8 ? "context_overflow" : "rate_limit",
      message: `Choose a same-power replacement for ${activeSession.selected_model}:`,
      current_model: activeSession.selected_model,
      current_lane: activeSession.selected_lane,
      alternatives: alts,
    });
  };

  const sendTurn = async (
    textToSend: string,
    action: "normal" | "continue_truncated" | "compact_and_send" = "normal",
    sessionOverride?: ChatSession
  ) => {
    const sess = sessionOverride ?? activeSession;
    if (!sess) return;
    if (action === "normal" && !textToSend.trim()) return;

    if (action === "normal" && textToSend.trim().startsWith("@agent ")) {
      const agentQuery = textToSend.trim().slice(7).trim();
      setIsStreaming(true);
      setMascotState("thinking");
      setInput("");
      try {
        const res = await apiFetch<{
          answer: string;
          tools_loaded: number;
          tools_total: number;
        }>("/api/agents/run", {
          method: "POST",
          body: JSON.stringify({
            query: agentQuery,
            lane_id: sess.selected_lane,
            model_id: sess.selected_model,
            privacy_mode: sess.privacy_mode === 1,
          }),
        });
        setMessages((prev) => [
          ...prev,
          { id: `u-${Date.now()}`, session_id: sess.id, role: "user", content: textToSend.trim() },
          {
            id: `a-${Date.now()}`,
            session_id: sess.id,
            role: "assistant",
            content: `${res.answer}\n\n_(Agent tools loaded: ${res.tools_loaded}/${res.tools_total})_`,
            model_used: sess.selected_model,
            lane_used: sess.selected_lane,
          },
        ]);
        setMascotState("idle");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Agent run failed");
        setMascotState("offline");
      } finally {
        setIsStreaming(false);
      }
      return;
    }

    setError(null);
    setLimitState(null);
    setIsStreaming(true);
    setMascotState("thinking");
    setStreamingText("");

    if (action === "normal") {
      const optimistic: ChatMessage = {
        id: `tmp-${Date.now()}`,
        session_id: sess.id,
        role: "user",
        content: textToSend.trim(),
      };
      setMessages((prev) => [...prev, optimistic]);
      setInput("");
    }

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      const res = await fetch(`/api/chat/sessions/${sess.id}/send`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: textToSend, action }),
        signal: ctrl.signal,
      });

      if (!res.ok || !res.body) {
        throw new Error(`Chat request failed (HTTP ${res.status})`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const raw of lines) {
          const line = raw.trim();
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (payload === "[DONE]") continue;
          let evt: Record<string, unknown>;
          try {
            evt = JSON.parse(payload);
          } catch {
            continue;
          }

          if (evt.type === "delta" && typeof evt.content === "string") {
            setMascotState("streaming");
            setStreamingText((prev) => prev + evt.content);
          } else if (evt.type === "done") {
            setStreamingText("");
            setMascotState("idle");
            await loadMessages(sess.id);
            await loadSessions();
          } else if (evt.type === "limit_reached") {
            setStreamingText("");
            setMascotState("limit_reached");
            await loadMessages(sess.id);
            setLimitState({
              reason: (evt.reason as LimitState["reason"]) || "rate_limit",
              message: String(evt.message || "Model limit reached."),
              current_model: String(evt.current_model || sess.selected_model),
              current_lane: String(evt.current_lane || sess.selected_lane),
              alternatives: (evt.alternatives as ChatModel[]) || [],
            });
          }
        }
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError(err instanceof Error ? err.message : "Streaming error");
        setMascotState("offline");
      } else {
        setMascotState("idle");
      }
    } finally {
      setIsStreaming(false);
      abortRef.current = null;
    }
  };

  const handleSwitchAndResume = async (
    alt: ChatModel,
    mode: "retry" | "continue" | "compact"
  ) => {
    if (!activeSession) return;
    const updated = await apiFetch<ChatSession>(
      `/api/chat/sessions/${activeSession.id}/switch-model`,
      {
        method: "POST",
        body: JSON.stringify({ model_id: alt.model_id, lane_id: alt.lane_id }),
      }
    );
    setActiveSession(updated);
    setLimitState(null);
    setMascotState("switched");
    setToastMsg(`Handed off smoothly to ${alt.model_id}!`);
    setTimeout(() => setToastMsg(null), 3000);

    if (mode === "continue") {
      await sendTurn("", "continue_truncated", updated);
    } else if (mode === "compact") {
      await sendTurn("", "compact_and_send", updated);
    } else {
      await sendTurn("", "continue_truncated", updated);
    }
  };

  const handleRaiseMaxTokens = async () => {
    if (!activeSession) return;
    const nextMax = Math.min(32768, (activeSession.max_tokens || 2048) * 2);
    const updated = await apiFetch<ChatSession>(
      `/api/chat/sessions/${activeSession.id}`,
      {
        method: "PATCH",
        body: JSON.stringify({ max_tokens: nextMax }),
      }
    );
    setActiveSession(updated);
    setLimitState(null);
    await sendTurn("", "continue_truncated", updated);
  };

  const deleteSession = async (sid: string) => {
    await apiFetch(`/api/chat/sessions/${sid}`, { method: "DELETE" });
    const remaining = await loadSessions();
    if (activeSession?.id === sid) {
      if (remaining.length > 0) {
        setActiveSession(remaining[0]);
        await loadMessages(remaining[0].id);
      } else {
        await createNewSession();
      }
    }
  };

  const groupedModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase();
    const priv = activeSession?.privacy_mode === 1;
    const filtered = models.filter((m) => {
      if (priv && m.is_public_free_pool) return false;
      if (!q) return true;
      return (
        m.model_id.toLowerCase().includes(q) ||
        m.lane_name.toLowerCase().includes(q)
      );
    });
    return {
      1: filtered.filter((m) => m.tier === 1),
      2: filtered.filter((m) => m.tier === 2),
      3: filtered.filter((m) => m.tier === 3),
    };
  }, [models, modelSearch, activeSession?.privacy_mode]);

  const activeMascot = MASCOTS[activeSession?.mascot_id ?? "orin"] ?? MASCOTS.orin;

  return (
    <div className="flex flex-col gap-4 lg:flex-row">
      {/* Left Collapsible Sidebar */}
      {sidebarOpen && (
        <aside className="liquid-glass flex w-full shrink-0 flex-col gap-3 p-4 lg:w-64">
          <div className="flex items-center justify-between">
            <button
              onClick={() => createNewSession()}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[#D9A44E] px-3 py-2 text-xs font-semibold text-[#1D2129] shadow-sm hover:opacity-90"
            >
              <Plus className="h-4 w-4" />
              New Chat
            </button>
            <button
              type="button"
              onClick={() => setSidebarOpen(false)}
              aria-label="Collapse sidebar"
              className="ml-2 rounded-xl p-2 text-[#6B7280] hover:bg-white/80 hover:text-[#1D2129]"
              title="Collapse sidebar"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          </div>

          <div className="max-h-[62vh] space-y-1.5 overflow-y-auto pr-1">
            {sessions.map((s) => {
              const isAct = s.id === activeSession?.id;
              return (
                <div
                  key={s.id}
                  className={`group flex items-center justify-between gap-1 rounded-xl px-2 py-1.5 transition-all ${
                    isAct
                      ? "bg-white/90 shadow-sm border border-white"
                      : "hover:bg-white/60"
                  }`}
                >
                  <button
                    type="button"
                    onClick={async () => {
                      setActiveSession(s);
                      setLimitState(null);
                      await loadMessages(s.id);
                    }}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                  >
                    <MascotAvatar mascotId={s.mascot_id || "orin"} size="sm" />
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-[#1D2129]">
                        {s.title}
                      </p>
                      <p className="font-mono-tech truncate text-[10px] text-[#6B7280]">
                        {s.selected_model}
                      </p>
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteSession(s.id)}
                    aria-label={`Delete chat ${s.title}`}
                    className="opacity-0 group-hover:opacity-100 focus:opacity-100 p-1 text-[#C83A32]"
                    title="Delete chat"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        </aside>
      )}

      {/* Main Chat Column */}
      <div className="flex min-w-0 flex-1 flex-col gap-4">
        {/* Top Frosted Chat Bar */}
        <div className="liquid-glass relative z-20 flex flex-wrap items-center justify-between gap-3 p-4">
          <div className="flex flex-wrap items-center gap-2">
            {!sidebarOpen && (
              <button
                type="button"
                onClick={() => setSidebarOpen(true)}
                aria-label="Open sidebar"
                className="liquid-glass-subtle p-2 text-[#6B7280] hover:text-[#1D2129]"
                title="Open sidebar"
              >
                <PanelLeftOpen className="h-4 w-4" />
              </button>
            )}

            {/* Model Picker Dropdown */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setPickerOpen((v) => !v)}
                className="liquid-glass-subtle flex items-center gap-2 px-3 py-2 text-xs font-semibold text-[#1D2129] hover:bg-white"
              >
                <span className="font-mono-tech max-w-[180px] truncate">
                  {activeSession?.selected_model ?? "Select model"}
                </span>
                {currentModelMeta?.is_public_free_pool && (
                  <span className="rounded-full border border-[#C83A32]/50 bg-[#C83A32]/10 px-2 py-0.5 text-[10px] font-semibold text-[#C83A32]">
                    Free Pool
                  </span>
                )}
                <ChevronDown className="h-3.5 w-3.5 text-[#6B7280]" />
              </button>

              {pickerOpen && (
                <div className="liquid-glass absolute left-0 top-12 z-40 w-80 space-y-3 p-3 shadow-lg">
                  <div className="flex items-center gap-2">
                    <input
                      value={modelSearch}
                      onChange={(e) => setModelSearch(e.target.value)}
                      placeholder="Search synced models..."
                      className="font-mono-tech flex-1 rounded-xl border border-white bg-white/85 px-2.5 py-1.5 text-xs text-[#1D2129] outline-none focus:border-[#D9A44E]"
                    />
                    <button
                      type="button"
                      onClick={syncAllLaneModels}
                      disabled={syncingModels}
                      aria-label="Sync models"
                      className="rounded-xl bg-[#D9A44E] px-2.5 py-1.5 text-[11px] font-semibold text-[#1D2129]"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${syncingModels ? "animate-spin" : ""}`}
                      />
                    </button>
                  </div>

                  <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                    {([1, 2, 3] as const).map((tier) => {
                      const list = groupedModels[tier];
                      if (!list || list.length === 0) return null;
                      return (
                        <div key={tier} className="space-y-1">
                          <p className="px-1 text-[10px] font-semibold uppercase tracking-wider text-[#6B7280]">
                            {tier === 1
                              ? "Tier 1 · Flagship"
                              : tier === 2
                              ? "Tier 2 · Strong Mid"
                              : "Tier 3 · Fast / Local"}
                          </p>
                          {list.map((m) => (
                            <button
                              key={`${m.lane_id}:${m.model_id}`}
                              type="button"
                              onClick={async () => {
                                await patchSession({
                                  selected_model: m.model_id,
                                  selected_lane: m.lane_id,
                                });
                                setPickerOpen(false);
                              }}
                              className="flex w-full items-center justify-between rounded-xl px-2.5 py-1.5 text-left text-xs hover:bg-white/85"
                            >
                              <div className="min-w-0">
                                <p className="font-mono-tech truncate font-medium text-[#1D2129]">
                                  {m.model_id}
                                </p>
                                <p className="text-[10px] text-[#6B7280]">
                                  {m.lane_name}
                                  {!m.available && ` · cooldown ${m.cooldown_remaining_s}s`}
                                </p>
                              </div>
                              {m.is_public_free_pool && (
                                <span className="shrink-0 rounded-full border border-[#C83A32]/40 px-1.5 py-0.5 text-[9px] text-[#C83A32]">
                                  No Secrets
                                </span>
                              )}
                            </button>
                          ))}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* Privacy Mode Toggle */}
            <button
              type="button"
              onClick={() =>
                patchSession({
                  privacy_mode: activeSession?.privacy_mode === 1 ? 0 : 1,
                })
              }
              className={`inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold transition-all ${
                activeSession?.privacy_mode === 1
                  ? "bg-[#D9A44E] text-[#1D2129]"
                  : "liquid-glass-subtle text-[#6B7280] hover:text-[#1D2129]"
              }`}
            >
              <Shield className="h-3.5 w-3.5" />
              {activeSession?.privacy_mode === 1 ? "Local Only" : "Privacy Off"}
            </button>

            {/* Reasoning Effort */}
            <div className="liquid-glass-subtle flex items-center gap-0.5 p-0.5">
              {(["low", "medium", "high"] as const).map((eff) => (
                <button
                  key={eff}
                  type="button"
                  onClick={() => patchSession({ reasoning_effort: eff })}
                  className={`rounded-lg px-2 py-1 text-[11px] font-semibold capitalize ${
                    activeSession?.reasoning_effort === eff
                      ? "bg-[#D9A44E] text-[#1D2129]"
                      : "text-[#6B7280]"
                  }`}
                >
                  {eff}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {/* Token Budget Meter */}
            <div className="liquid-glass-subtle flex items-center gap-2 px-3 py-1.5">
              <div className="h-1.5 w-20 overflow-hidden rounded-full bg-[#E5E7EB]">
                <div
                  className={`h-full transition-all ${
                    usageRatio >= 0.95
                      ? "bg-[#C83A32]"
                      : usageRatio >= 0.8
                      ? "bg-[#D9A44E]"
                      : "bg-[#6B7280]"
                  }`}
                  style={{ width: `${Math.max(4, Math.round(usageRatio * 100))}%` }}
                />
              </div>
              <span className="font-mono-tech text-[11px] text-[#6B7280]">
                ~{estTokens}/{Math.round(contextLimit / 1000)}k
              </span>
              {usageRatio >= 0.8 && (
                <button
                  type="button"
                  onClick={openManualSwap}
                  className="text-[11px] font-semibold text-[#C83A32] underline"
                >
                  Near limit
                </button>
              )}
            </div>

            <MascotSwitcherBar
              selected={activeSession?.mascot_id ?? "orin"}
              onSelect={(id) => patchSession({ mascot_id: id })}
            />

            {activeSession && (
              <div className="liquid-glass-subtle flex items-center gap-1 px-2 py-1">
                <select
                  value={exportFmt}
                  onChange={(e) => setExportFmt(e.target.value as "md" | "csv" | "pdf" | "pptx")}
                  className="bg-transparent text-[11px] font-medium text-[#1D2129] outline-none"
                >
                  <option value="md">MD</option>
                  <option value="csv">CSV</option>
                  <option value="pdf">PDF</option>
                  <option value="pptx">PPTX</option>
                </select>
                <a
                  href={`/api/chat/sessions/${activeSession.id}/export?format=${exportFmt}`}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#D9A44E] px-2 py-1 text-[10px] font-semibold text-[#1D2129]"
                  title="Export Chat"
                >
                  <Download className="h-3 w-3" />
                  Export
                </a>
              </div>
            )}
          </div>
        </div>

        {toastMsg && (
          <div className="liquid-glass border-[#D9A44E]/50 px-4 py-2 text-xs font-medium text-[#1D2129]">
            {toastMsg}
          </div>
        )}

        {error && (
          <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-4 py-2.5 text-xs text-[#C83A32]">
            {error}
          </div>
        )}

        {/* Message Stream */}
        <div className="liquid-glass flex min-h-[52vh] max-h-[62vh] flex-col gap-4 overflow-y-auto p-5">
          {messages.length === 0 && !streamingText ? (
            <div className="my-auto flex flex-col items-center gap-4 py-8 text-center">
              <div className="liquid-glass-subtle p-4">
                <MascotAvatar
                  mascotId={activeSession?.mascot_id ?? "orin"}
                  size="lg"
                  state={mascotState}
                />
              </div>
              <div className="max-w-md space-y-1">
                <h2 className="text-lg font-semibold text-[#1D2129]">
                  {activeMascot.name} · {activeMascot.species}
                </h2>
                <p className="text-xs text-[#6B7280]">{activeMascot.greeting}</p>
              </div>
              <div className="flex flex-wrap justify-center gap-2">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => sendTurn(prompt, "normal")}
                    className="liquid-glass-subtle px-3.5 py-2 text-xs font-medium text-[#1D2129] hover:bg-white"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <>
              {messages.map((m) => (
                <div
                  key={m.id}
                  className={`flex gap-3 ${
                    m.role === "user" ? "justify-end" : "justify-start"
                  }`}
                >
                  {m.role !== "user" && (
                    <MascotAvatar
                      mascotId={activeSession?.mascot_id ?? "orin"}
                      size="sm"
                      state="idle"
                    />
                  )}
                  <div
                    className={`max-w-[82%] space-y-2 rounded-2xl px-4 py-3 ${
                      m.role === "user"
                        ? "bg-[#D9A44E]/15 border border-[#D9A44E]/35"
                        : "liquid-glass-subtle"
                    }`}
                  >
                    <RenderMessageContent text={m.content} />
                    {m.role !== "user" && (
                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/70 pt-2 text-[10px] text-[#6B7280]">
                        <span className="font-mono-tech">
                          {m.model_used ?? activeSession?.selected_model} ·{" "}
                          {m.lane_used ?? activeSession?.selected_lane} ·{" "}
                          {m.effort_status ?? "applied"}
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={async () => {
                              const next = m.rating === 1 ? 0 : 1;
                              await apiFetch(`/api/chat/messages/${m.id}/rate`, {
                                method: "POST",
                                body: JSON.stringify({ rating: next }),
                              }).catch(() => null);
                              setMessages((prev) =>
                                prev.map((x) => (x.id === m.id ? { ...x, rating: next } : x))
                              );
                            }}
                            className={`hover:text-[#1D2129] ${m.rating === 1 ? "text-[#D9A44E]" : ""}`}
                            aria-label="Thumbs Up"
                            title="Thumbs Up"
                          >
                            <ThumbsUp className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              const next = m.rating === -1 ? 0 : -1;
                              await apiFetch(`/api/chat/messages/${m.id}/rate`, {
                                method: "POST",
                                body: JSON.stringify({ rating: next }),
                              }).catch(() => null);
                              setMessages((prev) =>
                                prev.map((x) => (x.id === m.id ? { ...x, rating: next } : x))
                              );
                            }}
                            className={`hover:text-[#C83A32] ${m.rating === -1 ? "text-[#C83A32]" : ""}`}
                            aria-label="Thumbs Down"
                            title="Thumbs Down"
                          >
                            <ThumbsDown className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              if (!activeSession) return;
                              const forked = await apiFetch<ChatSession>(
                                `/api/chat/sessions/${activeSession.id}/fork`,
                                {
                                  method: "POST",
                                  body: JSON.stringify({ up_to_message_id: m.id }),
                                }
                              );
                              await loadSessions();
                              setActiveSession(forked);
                              await loadMessages(forked.id);
                            }}
                            className="inline-flex items-center gap-0.5 hover:text-[#1D2129]"
                            aria-label="Fork Thread Here"
                            title="Fork Thread Here"
                          >
                            <GitFork className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              if (typeof window !== "undefined" && "speechSynthesis" in window) {
                                window.speechSynthesis.cancel();
                                const clean = m.content.replace(/[*_`#>]/g, " ");
                                window.speechSynthesis.speak(new SpeechSynthesisUtterance(clean));
                              }
                            }}
                            className="hover:text-[#1D2129]"
                            aria-label="Read Aloud"
                            title="Read Aloud (TTS)"
                          >
                            <Volume2 className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              await navigator.clipboard.writeText(m.content);
                              setCopiedId(m.id);
                              setTimeout(() => setCopiedId(null), 1500);
                            }}
                            className="inline-flex items-center gap-1 hover:text-[#1D2129]"
                          >
                            {copiedId === m.id ? (
                              <Check className="h-3 w-3 text-[#D9A44E]" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            Copy
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              ))}

              {streamingText && (
                <div className="flex gap-3">
                  <MascotAvatar
                    mascotId={activeSession?.mascot_id ?? "orin"}
                    size="sm"
                    state="streaming"
                  />
                  <div className="liquid-glass-subtle max-w-[82%] rounded-2xl px-4 py-3">
                    <RenderMessageContent text={streamingText} />
                  </div>
                </div>
              )}
            </>
          )}

          {/* Inline Same-Power Model Switcher Card */}
          {limitState && (
            <div className="liquid-glass border-[#C83A32]/40 p-4 space-y-3">
              <div className="flex items-start gap-3">
                <MascotAvatar
                  mascotId={activeSession?.mascot_id ?? "orin"}
                  size="md"
                  state="limit_reached"
                />
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="rounded-full bg-[#C83A32]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#C83A32]">
                      {limitState.reason.replace("_", " ")}
                    </span>
                    <span className="font-mono-tech text-xs text-[#6B7280]">
                      {limitState.current_model}
                    </span>
                  </div>
                  <p className="text-xs text-[#1D2129]">{limitState.message}</p>
                </div>
              </div>

              <div className="grid gap-2.5 md:grid-cols-2">
                {limitState.alternatives.length === 0 ? (
                  <p className="text-xs text-[#6B7280]">
                    No healthy alternative models found. Sync models on /lanes or disable Privacy Mode.
                  </p>
                ) : (
                  limitState.alternatives.map((alt) => (
                    <div
                      key={`${alt.lane_id}:${alt.model_id}`}
                      className="liquid-glass-subtle flex flex-col justify-between gap-2 p-3"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono-tech truncate text-xs font-semibold text-[#1D2129]">
                            {alt.model_id}
                          </span>
                          <span className="shrink-0 rounded-full bg-[#D9A44E]/15 px-2 py-0.5 text-[10px] font-semibold text-[#1D2129]">
                            {alt.match_label ?? "~Same Power"}
                          </span>
                        </div>
                        <p className="mt-0.5 text-[11px] text-[#6B7280]">
                          {alt.lane_name} · {alt.why}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {limitState.reason === "context_overflow" ? (
                          <button
                            type="button"
                            onClick={() => handleSwitchAndResume(alt, "compact")}
                            className="rounded-lg bg-[#D9A44E] px-2.5 py-1 text-[11px] font-semibold text-[#1D2129]"
                          >
                            Compact History &amp; Switch
                          </button>
                        ) : limitState.reason === "output_length" ? (
                          <button
                            type="button"
                            onClick={() => handleSwitchAndResume(alt, "continue")}
                            className="rounded-lg bg-[#D9A44E] px-2.5 py-1 text-[11px] font-semibold text-[#1D2129]"
                          >
                            Switch &amp; Continue
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => handleSwitchAndResume(alt, "retry")}
                            className="rounded-lg bg-[#D9A44E] px-2.5 py-1 text-[11px] font-semibold text-[#1D2129]"
                          >
                            Switch &amp; Retry
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>

              {limitState.reason === "output_length" && (
                <div className="pt-1">
                  <button
                    type="button"
                    onClick={handleRaiseMaxTokens}
                    className="liquid-glass-subtle px-3 py-1.5 text-xs font-medium text-[#6B7280] hover:text-[#1D2129]"
                  >
                    Raise Output Limit (max_tokens) &amp; Continue
                  </button>
                </div>
              )}
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        {/* Composer */}
        {attachedImage && (
          <div className="liquid-glass-subtle flex items-center justify-between px-3 py-1.5 text-xs">
            <span className="text-[#6B7280]">Image attached for vision-capable lanes</span>
            <button type="button" onClick={() => setAttachedImage(null)} className="text-[#C83A32]">
              Remove
            </button>
          </div>
        )}
        <div className="liquid-glass flex items-end gap-2 p-3">
          <label className="liquid-glass-subtle cursor-pointer p-2.5 text-[#6B7280] hover:text-[#1D2129]" title="Attach Image">
            <ImagePlus className="h-4 w-4" />
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const reader = new FileReader();
                reader.onload = () => setAttachedImage(String(reader.result || ""));
                reader.readAsDataURL(file);
              }}
            />
          </label>
          <button
            type="button"
            onClick={() => {
              const SR =
                (window as unknown as { SpeechRecognition?: new () => unknown; webkitSpeechRecognition?: new () => unknown })
                  .SpeechRecognition ||
                (window as unknown as { webkitSpeechRecognition?: new () => unknown })
                  .webkitSpeechRecognition;
              if (!SR) {
                setError("Browser speech dictation unavailable in this browser.");
                return;
              }
              const rec = new (SR as new () => {
                lang: string;
                onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
                onend: () => void;
                start: () => void;
              })();
              rec.lang = "en-US";
              setListening(true);
              rec.onresult = (ev) => {
                const txt = ev.results?.[0]?.[0]?.transcript || "";
                if (txt) setInput((prev) => (prev ? `${prev} ${txt}` : txt));
              };
              rec.onend = () => setListening(false);
              rec.start();
            }}
            className={`liquid-glass-subtle p-2.5 ${listening ? "text-[#C83A32]" : "text-[#6B7280] hover:text-[#1D2129]"}`}
            aria-label="Voice Dictation"
            title="Voice Dictation"
          >
            <Mic className="h-4 w-4" />
          </button>
          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (!isStreaming) sendTurn(input, "normal");
              }
            }}
            placeholder={`Message ${activeSession?.selected_model ?? "model"} (prefix @agent to run tools)...`}
            className="flex-1 resize-none rounded-xl border border-white bg-white/80 px-3.5 py-2.5 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
          />

          <button
            type="button"
            onClick={openManualSwap}
            className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-2.5 text-xs font-medium text-[#1D2129] hover:bg-white"
            title="Swap to a same-power model"
          >
            <ArrowLeftRight className="h-4 w-4 text-[#D9A44E]" />
            <span className="hidden sm:inline">Swap</span>
          </button>

          {isStreaming ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#C83A32] px-4 py-2.5 text-xs font-semibold text-white hover:opacity-90"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
              Stop
            </button>
          ) : (
            <button
              type="button"
              onClick={() => sendTurn(input, "normal")}
              disabled={!input.trim()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2.5 text-xs font-semibold text-[#1D2129] hover:opacity-90 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              Send
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
