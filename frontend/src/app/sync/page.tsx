"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  FolderPlus,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { apiFetch, formatBytes, formatTimestamp, shortHash } from "@/lib/api";

interface WatchedFolder {
  id: string;
  path: string;
  workspace_slug: string;
  enabled: number;
  created_at: string;
}

interface SyncFile {
  id: string;
  file_path: string;
  sha256: string;
  file_size: number;
  status: string;
  error_message: string | null;
  last_seen_at: string;
}

export default function SyncPage() {
  const [paused, setPaused] = useState(false);
  const [folders, setFolders] = useState<WatchedFolder[]>([]);
  const [files, setFiles] = useState<SyncFile[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [newPath, setNewPath] = useState("");
  const [workspaceSlug, setWorkspaceSlug] = useState("default");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [folderRes, fileRes] = await Promise.all([
        apiFetch<{ paused: boolean; folders: WatchedFolder[] }>("/api/sync/folders"),
        apiFetch<SyncFile[]>(
          statusFilter === "all"
            ? "/api/sync/files"
            : `/api/sync/files?status=${encodeURIComponent(statusFilter)}`
        ),
      ]);
      setPaused(folderRes.paused);
      setFolders(folderRes.folders);
      setFiles(fileRes);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sync state");
    }
  }, [statusFilter]);

  useEffect(() => {
    load();
  }, [load]);

  const handleAddFolder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newPath.trim()) return;
    setBusy(true);
    try {
      await apiFetch("/api/sync/folders", {
        method: "POST",
        body: JSON.stringify({
          path: newPath.trim(),
          workspace_slug: workspaceSlug.trim() || "default",
        }),
      });
      setNewPath("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add folder");
    } finally {
      setBusy(false);
    }
  };

  const togglePause = async () => {
    setBusy(true);
    try {
      await apiFetch(paused ? "/api/sync/resume" : "/api/sync/pause", {
        method: "POST",
      });
      await load();
    } finally {
      setBusy(false);
    }
  };

  const rescanNow = async () => {
    setBusy(true);
    try {
      await apiFetch("/api/sync/rescan", {
        method: "POST",
        body: JSON.stringify({ dry_run: false }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rescan failed");
    } finally {
      setBusy(false);
    }
  };

  const removeFolder = async (id: string) => {
    setBusy(true);
    try {
      await apiFetch(`/api/sync/folders/${id}`, { method: "DELETE" });
      await load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass flex flex-col gap-4 p-6 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-[#1D2129]">
            Folder Sync &amp; SHA-256 Dedupe
          </h1>
          <p className="mt-1 text-sm text-[#6B7280]">
            Watchdog observer with path canonicalization, 25 MB limit, and SHA-256 deduplication for AnythingLLM.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            disabled={busy}
            onClick={togglePause}
            className={`inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold ${
              paused
                ? "bg-[#D9A44E] text-[#1D2129]"
                : "bg-[#C83A32] text-white"
            }`}
          >
            {paused ? (
              <>
                <PlayCircle className="h-4 w-4" />
                Resume Sync
              </>
            ) : (
              <>
                <PauseCircle className="h-4 w-4" />
                Pause Sync
              </>
            )}
          </button>
          <button
            disabled={busy}
            onClick={rescanNow}
            className="liquid-glass-subtle inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-[#1D2129] hover:bg-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            Rescan Now
          </button>
        </div>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      {/* Add Watched Directory */}
      <form onSubmit={handleAddFolder} className="liquid-glass p-6">
        <h2 className="mb-3 text-base font-semibold text-[#1D2129]">
          Watched Directories
        </h2>
        <div className="grid gap-3 md:grid-cols-[1fr_200px_auto]">
          <input
            value={newPath}
            onChange={(e) => setNewPath(e.target.value)}
            placeholder="/Users/you/Documents/RAG-Notes"
            className="font-mono-tech rounded-xl border border-white bg-white/80 px-3.5 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
            required
          />
          <input
            value={workspaceSlug}
            onChange={(e) => setWorkspaceSlug(e.target.value)}
            placeholder="default"
            className="font-mono-tech rounded-xl border border-white bg-white/80 px-3.5 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
          />
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129] hover:opacity-90"
          >
            <FolderPlus className="h-4 w-4" />
            Add Folder
          </button>
        </div>

        <div className="mt-4 space-y-2">
          {folders.length === 0 ? (
            <p className="text-xs text-[#6B7280]">
              No watched directories configured yet.
            </p>
          ) : (
            folders.map((folder) => (
              <div
                key={folder.id}
                className="liquid-glass-subtle flex items-center justify-between px-4 py-3"
              >
                <div>
                  <p className="font-mono-tech text-xs font-medium text-[#1D2129]">
                    {folder.path}
                  </p>
                  <p className="text-[11px] text-[#6B7280]">
                    Workspace: <span className="font-mono-tech">{folder.workspace_slug}</span>
                  </p>
                </div>
                <button
                  onClick={() => removeFolder(folder.id)}
                  className="p-1.5 text-[#C83A32] hover:opacity-80"
                  title="Remove Watched Folder"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ))
          )}
        </div>
      </form>

      {/* Tracked Files Table */}
      <div className="liquid-glass p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-[#1D2129]">
            Tracked Files &amp; SHA-256 Registry
          </h2>
          <div className="flex flex-wrap gap-1.5">
            {["all", "synced", "deduplicated", "uploaded_pending_embed", "queued", "failed"].map((st) => (
              <button
                key={st}
                onClick={() => setStatusFilter(st)}
                className={`rounded-xl px-3 py-1 text-xs font-medium capitalize ${
                  statusFilter === st
                    ? "bg-[#D9A44E] text-[#1D2129]"
                    : "bg-white/75 text-[#6B7280] hover:text-[#1D2129]"
                }`}
              >
                {st}
              </button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/80 text-[#6B7280]">
                <th className="pb-2.5 font-medium">File Path</th>
                <th className="pb-2.5 font-medium">SHA-256</th>
                <th className="pb-2.5 font-medium">Status</th>
                <th className="pb-2.5 font-medium">Size</th>
                <th className="pb-2.5 font-medium">Last Seen</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/60">
              {files.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-[#6B7280]">
                    No tracked files match this filter.
                  </td>
                </tr>
              ) : (
                files.map((file) => {
                  const isErr = file.status === "failed";
                  return (
                    <tr key={file.id}>
                      <td className="font-mono-tech max-w-xs truncate py-2.5 pr-4 text-[#1D2129]">
                        {file.file_path}
                      </td>
                      <td className="font-mono-tech py-2.5 pr-4 text-[#6B7280]">
                        {shortHash(file.sha256)}
                      </td>
                      <td className="py-2.5 pr-4">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                            isErr
                              ? "bg-[#C83A32]/15 text-[#C83A32]"
                              : file.status === "synced" || file.status === "deduplicated"
                              ? "bg-[#D9A44E]/15 text-[#1D2129]"
                              : "bg-white/80 text-[#6B7280]"
                          }`}
                        >
                          {file.status}
                        </span>
                      </td>
                      <td className="font-mono-tech py-2.5 pr-4 text-[#6B7280]">
                        {formatBytes(file.file_size)}
                      </td>
                      <td className="font-mono-tech py-2.5 text-[#6B7280]">
                        {formatTimestamp(file.last_seen_at)}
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
