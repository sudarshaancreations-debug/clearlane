"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Check, Copy, Database, Download, KeyRound, Lock, Save, Trash2, Upload } from "lucide-react";
import { apiFetch, formatBytes } from "@/lib/api";

interface SettingsPayload {
  bind: string;
  openai_base_url: string;
  cors_origins: string[];
  anythingllm_base_url: string;
  anythingllm_workspace_slug: string;
  anythingllm_upload_endpoint: string;
  ofm_base_url?: string;
  ofm_is_loopback?: boolean;
  max_sync_file_size_mb: number;
  db_path: string;
  db_size_bytes: number;
  db_wal: boolean;
  secrets: Record<string, { configured: boolean; prefix: string | null }>;
}

interface ApiKeyInfo {
  id: string;
  name: string;
  key_prefix: string;
  scopes_json: string;
}

interface RoleInfo {
  id: string;
  name: string;
  permissions_json: string;
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<SettingsPayload | null>(null);
  const [apiKeys, setApiKeys] = useState<ApiKeyInfo[]>([]);
  const [roles, setRoles] = useState<RoleInfo[]>([]);
  const [newKeyName, setNewKeyName] = useState("");
  const [createdKeyOnce, setCreatedKeyOnce] = useState<string | null>(null);
  const [backupStatus, setBackupStatus] = useState<string | null>(null);
  const [anythingUrl, setAnythingUrl] = useState("");
  const [workspaceSlug, setWorkspaceSlug] = useState("");
  const [copied, setCopied] = useState(false);
  const [copiedOfmCmd, setCopiedOfmCmd] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [data, keys, roleList] = await Promise.all([
        apiFetch<SettingsPayload>("/api/settings"),
        apiFetch<ApiKeyInfo[]>("/api/api-keys"),
        apiFetch<RoleInfo[]>("/api/roles"),
      ]);
      setSettings(data);
      setApiKeys(keys);
      setRoles(roleList);
      setAnythingUrl(data.anythingllm_base_url);
      setWorkspaceSlug(data.anythingllm_workspace_slug);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load settings");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const copyBaseUrl = async () => {
    const url = settings?.openai_base_url ?? "http://127.0.0.1:18900/v1";
    await navigator.clipboard.writeText(url);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const copyOfmCommand = async () => {
    await navigator.clipboard.writeText(
      "npm run start:standalone -- --port 18902 --no-lan"
    );
    setCopiedOfmCmd(true);
    setTimeout(() => setCopiedOfmCmd(false), 1800);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          anythingllm_base_url: anythingUrl.trim(),
          anythingllm_workspace_slug: workspaceSlug.trim(),
        }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="liquid-glass flex flex-col gap-4 p-6 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-[#1D2129]">
            Connections &amp; Diagnostics
          </h1>
          <p className="mt-1 text-sm text-[#6B7280]">
            AnythingLLM companion URL, env-var presence checklist, loopback bind verification, and SQLite WAL stats.
          </p>
        </div>
        <button
          onClick={copyBaseUrl}
          className="inline-flex items-center gap-2 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129] hover:opacity-90"
        >
          {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
          {copied ? "Copied Base URL" : "Copy OpenAI Base URL"}
        </button>
      </div>

      {error && (
        <div className="liquid-glass border-[#C83A32]/40 bg-[#C83A32]/10 px-5 py-3 text-sm text-[#C83A32]">
          {error}
        </div>
      )}

      {/* AnythingLLM Connection */}
      <form onSubmit={handleSave} className="liquid-glass p-6 space-y-4">
        <h2 className="text-base font-semibold text-[#1D2129]">
          AnythingLLM Companion Target
        </h2>
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              AnythingLLM Base URL
            </label>
            <input
              value={anythingUrl}
              onChange={(e) => setAnythingUrl(e.target.value)}
              className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3.5 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#6B7280]">
              Default Workspace Slug
            </label>
            <input
              value={workspaceSlug}
              onChange={(e) => setWorkspaceSlug(e.target.value)}
              className="font-mono-tech w-full rounded-xl border border-white bg-white/80 px-3.5 py-2 text-sm text-[#1D2129] outline-none focus:border-[#D9A44E]"
            />
          </div>
        </div>
        <div className="flex items-center justify-between pt-1">
          <span className="font-mono-tech text-xs text-[#6B7280]">
            Upload endpoint: {settings?.anythingllm_upload_endpoint ?? "/api/v1/document/upload"}
          </span>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129] hover:opacity-90"
          >
            <Save className="h-3.5 w-3.5" />
            Save Settings
          </button>
        </div>
      </form>

      {/* Env-var Presence Checklist (Never raw secrets) */}
      <div className="liquid-glass p-6 space-y-4">
        <div className="flex items-center gap-2">
          <Lock className="h-4 w-4 text-[#D9A44E]" />
          <h2 className="text-base font-semibold text-[#1D2129]">
            Environment Secret Presence
          </h2>
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          {Object.entries(settings?.secrets ?? {}).map(([name, info]) => (
            <div
              key={name}
              className="liquid-glass-subtle flex items-center justify-between px-4 py-3"
            >
              <div>
                <p className="font-mono-tech text-xs font-semibold text-[#1D2129]">
                  {name}
                </p>
                <p className="font-mono-tech text-[11px] text-[#6B7280]">
                  {info.configured ? `Prefix: ${info.prefix ?? "***"}` : "Not configured"}
                </p>
              </div>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  info.configured
                    ? "bg-[#D9A44E]/15 text-[#1D2129]"
                    : "bg-white/80 text-[#6B7280]"
                }`}
              >
                {info.configured ? "Configured" : "Unset"}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* Loopback & SQLite Diagnostics */}
      <div className="liquid-glass p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-[#1D2129]">
            Our Free Model (OFM) External Sidecar
          </h2>
          <button
            type="button"
            onClick={copyOfmCommand}
            className="liquid-glass-subtle inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#1D2129] hover:bg-white"
          >
            {copiedOfmCmd ? <Check className="h-3.5 w-3.5 text-[#D9A44E]" /> : <Copy className="h-3.5 w-3.5" />}
            {copiedOfmCmd ? "Copied OFM Command" : "Copy OFM Start Command"}
          </button>
        </div>
        <div className="grid gap-3 md:grid-cols-2 text-xs">
          <div className="liquid-glass-subtle p-4">
            <p className="text-[#6B7280]">OFM_BASE_URL</p>
            <p className="font-mono-tech mt-1 font-semibold text-[#1D2129]">
              {settings?.ofm_base_url ?? "http://127.0.0.1:18902/v1"}
            </p>
            {settings && settings.ofm_is_loopback === false && (
              <p className="mt-1 text-[11px] font-semibold text-[#C83A32]">
                Warning: non-loopback OFM_BASE_URL configured
              </p>
            )}
          </div>
          <div className="liquid-glass-subtle p-4">
            <p className="text-[#6B7280]">Port Allocation &amp; Launch</p>
            <p className="font-mono-tech mt-1 text-[#1D2129]">
              OFM: 18902 · Clearlane: 18900
            </p>
            <p className="font-mono-tech mt-1 text-[11px] text-[#6B7280]">
              npm run start:standalone -- --port 18902 --no-lan
            </p>
          </div>
        </div>
      </div>

      <div className="liquid-glass p-6 space-y-3">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-[#D9A44E]" />
          <h2 className="text-base font-semibold text-[#1D2129]">
            Runtime &amp; Storage Diagnostics
          </h2>
        </div>
        <div className="grid gap-3 md:grid-cols-3 text-xs">
          <div className="liquid-glass-subtle p-4">
            <p className="text-[#6B7280]">Loopback Bind</p>
            <p className="font-mono-tech mt-1 font-semibold text-[#1D2129]">
              {settings?.bind ?? "127.0.0.1:18900"}
            </p>
          </div>
          <div className="liquid-glass-subtle p-4">
            <p className="text-[#6B7280]">SQLite WAL Mode</p>
            <p className="font-mono-tech mt-1 font-semibold text-[#1D2129]">
              {settings?.db_wal ? "Enabled (WAL)" : "Disabled"}
            </p>
          </div>
          <div className="liquid-glass-subtle p-4">
            <p className="text-[#6B7280]">Database Footprint</p>
            <p className="font-mono-tech mt-1 font-semibold text-[#1D2129]">
              {formatBytes(settings?.db_size_bytes ?? 0)}
            </p>
          </div>
        </div>
        <p className="font-mono-tech text-[11px] text-[#6B7280]">
          DB Path: {settings?.db_path ?? "data/clearlane.db"} · Max Sync Size:{" "}
          {settings?.max_sync_file_size_mb ?? 25} MB
        </p>
      </div>

      {/* Scoped API Keys & RBAC Roles */}
      <div className="liquid-glass p-6 space-y-4">
        <div className="flex items-center gap-2">
          <KeyRound className="h-4 w-4 text-[#D9A44E]" />
          <h2 className="text-base font-semibold text-[#1D2129]">
            Scoped Developer API Keys &amp; RBAC Roles
          </h2>
        </div>
        <div className="flex gap-2">
          <input
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
            placeholder="Key name (e.g. AnythingLLM Client)"
            className="flex-1 rounded-xl border border-white bg-white/80 px-3 py-2 text-xs text-[#1D2129]"
          />
          <button
            type="button"
            onClick={async () => {
              if (!newKeyName.trim()) return;
              const res = await apiFetch<{ key: string }>("/api/api-keys", {
                method: "POST",
                body: JSON.stringify({
                  name: newKeyName.trim(),
                  scopes: ["chat", "openai", "workspaces", "documents"],
                }),
              });
              setCreatedKeyOnce(res.key);
              setNewKeyName("");
              await load();
            }}
            className="rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]"
          >
            Generate Scoped Key
          </button>
        </div>
        {createdKeyOnce && (
          <div className="liquid-glass-subtle border-[#D9A44E]/50 p-3 text-xs">
            <p className="font-semibold text-[#1D2129]">Copy this key now (shown once):</p>
            <p className="font-mono-tech mt-1 break-all text-[#1D2129]">{createdKeyOnce}</p>
          </div>
        )}
        <div className="space-y-1.5">
          {apiKeys.map((k) => (
            <div key={k.id} className="liquid-glass-subtle flex items-center justify-between px-4 py-2 text-xs">
              <div>
                <span className="font-semibold text-[#1D2129]">{k.name}</span>
                <span className="font-mono-tech ml-2 text-[#6B7280]">{k.key_prefix}***</span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  await apiFetch(`/api/api-keys/${k.id}`, { method: "DELETE" });
                  await load();
                }}
                className="text-[#C83A32]"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
        <div className="border-t border-white/80 pt-3">
          <p className="mb-2 text-xs font-semibold text-[#6B7280]">Configured RBAC Roles ({roles.length})</p>
          <div className="flex flex-wrap gap-2">
            {roles.map((r) => (
              <span key={r.id} className="liquid-glass-subtle px-3 py-1 text-xs font-medium text-[#1D2129]">
                {r.name}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* Secret-Free Backup & Restore */}
      <div className="liquid-glass p-6 space-y-3">
        <h2 className="text-base font-semibold text-[#1D2129]">
          Secret-Free Backup &amp; Restore (.zip)
        </h2>
        <p className="text-xs text-[#6B7280]">
          Exports workspaces, memories, router rules, flows, jobs, and lanes while strictly stripping all API keys, webhook secrets, and password hashes.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <a
            href="/api/backup/export"
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#D9A44E] px-4 py-2 text-xs font-semibold text-[#1D2129]"
          >
            <Download className="h-3.5 w-3.5" />
            Download Backup (.zip)
          </a>
          <label className="liquid-glass-subtle inline-flex cursor-pointer items-center gap-1.5 px-4 py-2 text-xs font-semibold text-[#1D2129]">
            <Upload className="h-3.5 w-3.5 text-[#D9A44E]" />
            Restore Backup (.zip)
            <input
              type="file"
              accept=".zip"
              className="hidden"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const fd = new FormData();
                fd.append("file", file);
                const res = await fetch("/api/backup/import", { method: "POST", body: fd });
                setBackupStatus(res.ok ? "Backup restored cleanly." : "Backup restore failed.");
              }}
            />
          </label>
          {backupStatus && <span className="text-xs text-[#6B7280]">{backupStatus}</span>}
        </div>
      </div>
    </div>
  );
}
