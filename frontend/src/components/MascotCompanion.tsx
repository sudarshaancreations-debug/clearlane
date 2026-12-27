"use client";

import React, { useState } from "react";

export type MascotId = "pip" | "mochi" | "sol" | "orin";
export type MascotState =
  | "idle"
  | "thinking"
  | "streaming"
  | "limit_reached"
  | "switched"
  | "offline";

export const MASCOTS: Record<
  MascotId,
  {
    id: MascotId;
    name: string;
    species: string;
    role: string;
    greeting: string;
    imageSrc: string;
  }
> = {
  orin: {
    id: "orin",
    name: "Orin",
    species: "Snowy Owl",
    role: "Wise Switcher",
    greeting: "Ready to route reasoning and coding turns across your healthiest lanes.",
    imageSrc: "/mascots/orin.jpg",
  },
  pip: {
    id: "pip",
    name: "Pip",
    species: "Sea Otter",
    role: "Warm Messenger",
    greeting: "Holding your message capsule steady—say the word and I will stream!",
    imageSrc: "/mascots/pip.jpg",
  },
  mochi: {
    id: "mochi",
    name: "Mochi",
    species: "Lop-Eared Bunny",
    role: "Calm Guide",
    greeting: "Settled in for focused reading, writing, and private local-only chats.",
    imageSrc: "/mascots/mochi.jpg",
  },
  sol: {
    id: "sol",
    name: "Sol",
    species: "Fennec Fox",
    role: "Quick Scout",
    greeting: "Ears up! Listening across lanes to spot rate limits and swap fast.",
    imageSrc: "/mascots/sol.jpg",
  },
};

function SoftClayEmblem({ id }: { id: MascotId }) {
  if (id === "pip") {
    return (
      <svg viewBox="0 0 40 40" className="h-full w-full" aria-hidden="true">
        <circle cx="11" cy="12" r="4.5" fill="#D9C8B4" />
        <circle cx="29" cy="12" r="4.5" fill="#D9C8B4" />
        <circle cx="20" cy="21" r="12" fill="#E8DDD0" />
        <ellipse cx="20" cy="24" rx="7" ry="5" fill="#F5EFE6" />
        <circle cx="15.5" cy="19" r="1.8" fill="#1D2129" />
        <circle cx="24.5" cy="19" r="1.8" fill="#1D2129" />
        <ellipse cx="20" cy="22.5" rx="2.4" ry="1.6" fill="#6B7280" />
      </svg>
    );
  }
  if (id === "mochi") {
    return (
      <svg viewBox="0 0 40 40" className="h-full w-full" aria-hidden="true">
        <ellipse cx="11" cy="21" rx="4" ry="10" transform="rotate(-14 11 21)" fill="#E5E7EB" />
        <ellipse cx="29" cy="21" rx="4" ry="10" transform="rotate(14 29 21)" fill="#E5E7EB" />
        <circle cx="20" cy="21" r="11" fill="#F8FAFC" />
        <rect x="12" y="29" width="16" height="4" rx="2" fill="#D9A44E" />
        <circle cx="16" cy="19.5" r="1.7" fill="#1D2129" />
        <circle cx="24" cy="19.5" r="1.7" fill="#1D2129" />
      </svg>
    );
  }
  if (id === "sol") {
    return (
      <svg viewBox="0 0 40 40" className="h-full w-full" aria-hidden="true">
        <polygon points="8,8 17,15 10,22" fill="#F3D9B1" />
        <polygon points="32,8 23,15 30,22" fill="#F3D9B1" />
        <circle cx="20" cy="23" r="10.5" fill="#FBF5EC" />
        <circle cx="16" cy="21.5" r="1.7" fill="#1D2129" />
        <circle cx="24" cy="21.5" r="1.7" fill="#1D2129" />
        <circle cx="20" cy="31.5" r="2.2" fill="#C83A32" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 40 40" className="h-full w-full" aria-hidden="true">
      <polygon points="10,12 15,15 11,18" fill="#D9A44E" />
      <polygon points="30,12 25,15 29,18" fill="#D9A44E" />
      <circle cx="20" cy="22" r="12" fill="#F8FAFC" />
      <circle cx="15.5" cy="20" r="2.3" fill="#1D2129" />
      <circle cx="24.5" cy="20" r="2.3" fill="#1D2129" />
      <polygon points="20,21.5 18.2,24.5 21.8,24.5" fill="#D9A44E" />
      <circle cx="20" cy="31" r="2" fill="#C83A32" />
    </svg>
  );
}

export function MascotAvatar({
  mascotId,
  state = "idle",
  size = "md",
}: {
  mascotId: MascotId;
  state?: MascotState;
  size?: "sm" | "md" | "lg";
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const info = MASCOTS[mascotId] ?? MASCOTS.orin;

  const sizeClass =
    size === "sm"
      ? "h-7 w-7 rounded-xl"
      : size === "lg"
      ? "h-20 w-20 rounded-3xl"
      : "h-10 w-10 rounded-2xl";

  const ringClass =
    state === "limit_reached"
      ? "ring-2 ring-[#C83A32]/70"
      : state === "thinking" || state === "switched"
      ? "ring-2 ring-[#D9A44E]/75"
      : state === "offline"
      ? "opacity-65 ring-1 ring-[#6B7280]/30"
      : "ring-1 ring-white/90";

  const motionClass =
    state === "streaming"
      ? "mascot-streaming"
      : state === "idle"
      ? "mascot-idle"
      : "";

  return (
    <div
      className={`relative shrink-0 overflow-hidden bg-white/85 shadow-sm transition-all ${sizeClass} ${ringClass} ${motionClass}`}
      title={`${info.name} (${info.species}) — ${info.role}`}
    >
      {!imgFailed ? (
        <img
          src={info.imageSrc}
          alt={`${info.name} the ${info.species}`}
          onError={() => setImgFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : (
        <SoftClayEmblem id={mascotId} />
      )}
    </div>
  );
}

export function MascotSwitcherBar({
  selected,
  onSelect,
}: {
  selected: MascotId;
  onSelect: (id: MascotId) => void;
}) {
  return (
    <div className="flex items-center gap-1 rounded-2xl bg-white/60 p-1 border border-white/85">
      {(Object.keys(MASCOTS) as MascotId[]).map((id) => {
        const m = MASCOTS[id];
        const active = selected === id;
        return (
          <button
            key={id}
            type="button"
            onClick={() => onSelect(id)}
            className={`flex items-center gap-1.5 rounded-xl px-2 py-1 text-[11px] font-medium transition-all ${
              active
                ? "bg-[#D9A44E] text-[#1D2129] shadow-sm"
                : "text-[#6B7280] hover:bg-white/80 hover:text-[#1D2129]"
            }`}
            title={`${m.name} (${m.species}) — ${m.role}`}
          >
            <MascotAvatar mascotId={id} size="sm" state="idle" />
            <span className="hidden sm:inline">{m.name}</span>
          </button>
        );
      })}
    </div>
  );
}
