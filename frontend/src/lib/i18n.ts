export type Locale = "en" | "hi";

export const DICT: Record<Locale, Record<string, string>> = {
  en: {
    overview: "Overview",
    chat: "Chat",
    arena: "Arena",
    workspaces: "Workspaces",
    router: "Router",
    lanes: "Lanes",
    mcp: "MCP",
    flows: "Flows",
    meetings: "Meetings",
    analytics: "Analytics",
    sync: "Sync",
    jobs: "Jobs",
    webhooks: "Webhooks",
    embed: "Embed",
    settings: "Settings",
  },
  hi: {
    overview: "अवलोकन",
    chat: "चैट",
    arena: "एरीना",
    workspaces: "वर्कस्पेस",
    router: "राउटर",
    lanes: "लेन",
    mcp: "एमसीपी",
    flows: "फ़्लो",
    meetings: "मीटिंग्स",
    analytics: "एनालिटिक्स",
    sync: "सिंक",
    jobs: "जॉब्स",
    webhooks: "वेबहुक्स",
    embed: "एम्बेड",
    settings: "सेटिंग्स",
  },
};

export function t(locale: Locale, key: string): string {
  return DICT[locale]?.[key] ?? DICT.en[key] ?? key;
}
