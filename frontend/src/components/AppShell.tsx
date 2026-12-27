"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  ChevronDown,
  Clock,
  Code2,
  FolderKanban,
  FolderSync,
  GitBranch,
  Mic,
  Plug,
  Route,
  Scale,
  Settings,
  ShieldAlert,
  Sparkles,
  Webhook,
  Workflow,
} from "lucide-react";
import { Locale, t } from "@/lib/i18n";

const PRIMARY_NAV = [
  { href: "/", key: "overview", icon: Activity },
  { href: "/chat", key: "chat", icon: Sparkles },
  { href: "/arena", key: "arena", icon: Scale },
  { href: "/workspaces", key: "workspaces", icon: FolderKanban },
  { href: "/lanes", key: "lanes", icon: GitBranch },
  { href: "/settings", key: "settings", icon: Settings },
];

const TOOLS_NAV = [
  { href: "/router", key: "router", icon: Route },
  { href: "/mcp", key: "mcp", icon: Plug },
  { href: "/flows", key: "flows", icon: Workflow },
  { href: "/meetings", key: "meetings", icon: Mic },
  { href: "/analytics", key: "analytics", icon: BarChart3 },
  { href: "/sync", key: "sync", icon: FolderSync },
  { href: "/jobs", key: "jobs", icon: Clock },
  { href: "/webhooks", key: "webhooks", icon: Webhook },
  { href: "/embed", key: "embed", icon: Code2 },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [locale, setLocale] = useState<Locale>("en");
  const [toolsOpen, setToolsOpen] = useState(false);

  const activeTool = TOOLS_NAV.find((item) => pathname?.startsWith(item.href));

  return (
    <div className="min-h-screen text-[#1D2129]">
      <header className="sticky top-0 z-30 px-4 pt-3 md:px-8">
        <div className="liquid-glass mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#D9A44E]/20 border border-[#D9A44E]/45">
              <ShieldAlert className="h-4 w-4 text-[#1D2129]" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold tracking-tight text-[#1D2129]">
                  Clearlane
                </span>
                <span className="font-mono-tech hidden sm:inline rounded-full bg-white/85 px-2 py-0.5 text-[10px] font-medium text-[#6B7280] border border-white">
                  127.0.0.1:18900
                </span>
              </div>
            </div>
          </div>

          <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-1">
            {PRIMARY_NAV.map((item) => {
              const isActive =
                item.href === "/"
                  ? pathname === "/"
                  : pathname?.startsWith(item.href);
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setToolsOpen(false)}
                  className={`flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs font-semibold transition-all ${
                    isActive
                      ? "bg-[#D9A44E] text-[#1D2129] shadow-sm"
                      : "text-[#6B7280] hover:bg-white/75 hover:text-[#1D2129]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{t(locale, item.key)}</span>
                </Link>
              );
            })}

            <div className="relative">
              <button
                type="button"
                aria-expanded={toolsOpen}
                aria-label="Open tools menu"
                onClick={() => setToolsOpen((v) => !v)}
                className={`flex items-center gap-1 rounded-xl px-2.5 py-1.5 text-xs font-semibold transition-all ${
                  activeTool
                    ? "bg-[#D9A44E] text-[#1D2129] shadow-sm"
                    : "text-[#6B7280] hover:bg-white/75 hover:text-[#1D2129]"
                }`}
              >
                <span>{activeTool ? t(locale, activeTool.key) : "Tools"}</span>
                <ChevronDown className="h-3.5 w-3.5" />
              </button>

              {toolsOpen && (
                <div className="liquid-glass absolute right-0 top-10 z-40 grid w-56 grid-cols-1 gap-1 p-2 shadow-lg">
                  {TOOLS_NAV.map((item) => {
                    const isActive = pathname?.startsWith(item.href);
                    const Icon = item.icon;
                    return (
                      <Link
                        key={item.href}
                        href={item.href}
                        onClick={() => setToolsOpen(false)}
                        className={`flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold transition-all ${
                          isActive
                            ? "bg-[#D9A44E] text-[#1D2129]"
                            : "text-[#6B7280] hover:bg-white/85 hover:text-[#1D2129]"
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5" />
                        <span>{t(locale, item.key)}</span>
                      </Link>
                    );
                  })}
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={() => setLocale((prev) => (prev === "en" ? "hi" : "en"))}
              aria-label="Switch UI language between English and Hindi"
              className="liquid-glass-subtle ml-1 px-2.5 py-1.5 text-[11px] font-semibold text-[#1D2129] hover:bg-white"
              title="Switch UI Language (English / Hindi)"
            >
              {locale === "en" ? "EN · हिं" : "हिं · EN"}
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 md:px-8">{children}</main>
    </div>
  );
}
