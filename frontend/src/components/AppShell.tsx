"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Clock,
  FolderSync,
  GitBranch,
  Settings,
  ShieldAlert,
  Sparkles,
  Webhook,
} from "lucide-react";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: Activity },
  { href: "/chat", label: "Chat", icon: Sparkles },
  { href: "/lanes", label: "Lanes", icon: GitBranch },
  { href: "/sync", label: "Folder Sync", icon: FolderSync },
  { href: "/jobs", label: "Jobs", icon: Clock },
  { href: "/webhooks", label: "Webhooks & DLQ", icon: Webhook },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="min-h-screen text-[#1D2129]">
      <header className="sticky top-0 z-30 px-4 pt-4 md:px-8">
        <div className="liquid-glass mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#D9A44E]/15 border border-[#D9A44E]/40">
              <ShieldAlert className="h-5 w-5 text-[#D9A44E]" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-base font-semibold tracking-tight text-[#1D2129]">
                  AnythingRouter
                </span>
                <span className="font-mono-tech rounded-full bg-white/80 px-2.5 py-0.5 text-[11px] font-medium text-[#6B7280] border border-white">
                  127.0.0.1:18900
                </span>
              </div>
              <p className="text-xs text-[#6B7280]">
                Local-First Multi-Lane AI Gateway &amp; RAG Companion
              </p>
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-1.5">
            {NAV_ITEMS.map((item) => {
              const isActive =
                item.href === "/"
                  ? pathname === "/"
                  : pathname?.startsWith(item.href);
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition-all ${
                    isActive
                      ? "bg-[#D9A44E] text-white shadow-sm"
                      : "text-[#6B7280] hover:bg-white/75 hover:text-[#1D2129]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 md:px-8">{children}</main>
    </div>
  );
}
