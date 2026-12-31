// Pure view-model for the Goto quick switcher (⌘P / Ctrl+Shift+P): zero DOM dependencies so it can be unit-tested
// directly. Ranks items across 5 sections: needs -> recent -> spaces -> agents -> actions.
import { matchesSearch, searchKey } from "../lib/textMatch";
import { folderName } from "../sessions/agents";
import { spaceBadge } from "../sessions/folders";
import { threadKey } from "../threads/types";
import type { MruEntry } from "./mru";

export type GotoSection = "needs" | "recent" | "spaces" | "agents" | "actions";

export const GOTO_SECTIONS: readonly GotoSection[] = ["needs", "recent", "spaces", "agents", "actions"];

export type GotoActionId =
  | "auto-split"
  | "equalize"
  | "toggle-sidebar"
  | "toggle-rail"
  | "mode-spaces"
  | "mode-agents"
  | "mode-classic"
  | "open-rooms";

export type GotoTarget =
  | { kind: "ask"; bot: string; askId: string }
  | { kind: "bot"; bot: string; thread?: string | null }
  | { kind: "session"; session: string }
  | { kind: "space"; cwd: string; index: number }
  | { kind: "action"; action: GotoActionId };

export interface GotoItem {
  id: string;
  section: GotoSection;
  title: string;
  subtitle?: string;
  keywords?: string[];
  shortcut?: string;
  status?: "needs" | "busy" | "ok" | "err" | "idle";
  badge?: { initials: string; tone: number };
  target: GotoTarget;
}

export interface GotoAskInput {
  bot: string;
  id: string;
  title: string;
  subtitle?: string;
  /** The loaded thread's full folder: searched, never shown (`subtitle` has the short one). */
  cwd?: string;
  ts: number;
}

export interface GotoBotInput {
  name: string;
  displayName?: string;
  online?: boolean;
  working?: boolean;
  subtitle?: string;
}

/** A bot's thread the app has loaded. */
export interface GotoThreadInput {
  bot: string;
  thread: string;
  title: string;
  cwd: string;
  displayCwd?: string;
}

export interface GotoSessionInput {
  id: string;
  title: string;
  cwd: string;
  displayCwd?: string;
  agent: string;
  /** True when the session runs an AI agent CLI (directly or in the foreground); defaults to `agent !== "shell"`. */
  isAgent?: boolean;
  status: "starting" | "running" | "exited" | "failed" | "ended" | "paused" | "draft";
  busy?: boolean;
  needs?: boolean;
}

export interface GotoSpaceInput {
  cwd: string;
  displayCwd?: string;
  count: number;
  index: number;
  needs?: boolean;
  busy?: boolean;
}

export interface GotoActionLabels {
  autoSplit: string;
  equalize: string;
  toggleSidebar: string;
  toggleRail: string;
  modeSpaces: string;
  modeAgents: string;
  modeClassic: string;
  openRooms?: string;
}

export interface GotoBuildInput {
  asks: readonly GotoAskInput[];
  mru: readonly MruEntry[];
  spaces: readonly GotoSpaceInput[];
  bots: readonly GotoBotInput[];
  threads: readonly GotoThreadInput[];
  sessions: readonly GotoSessionInput[];
  actionLabels: GotoActionLabels;
  mac?: boolean;
  canSplit?: boolean;
  canEqualize?: boolean;
}

const MAX_RECENT = 6;

/** Whose thread it is and where it works: "Kami · ~/work" (no folder: the bot alone). */
export const threadSubtitle = (bot: string, folder: string) => [bot, folder].filter(Boolean).join(" · ");

/** Build the ranked Goto switcher item list in section order: needs -> recent -> spaces -> agents -> actions. */
export function buildGotoItems(input: GotoBuildInput): GotoItem[] {
  const mac = input.mac ?? true;
  const out: GotoItem[] = [];
  const botsByName = new Map(input.bots.map((b) => [b.name, b]));
  const threadsByKey = new Map(input.threads.map((th) => [threadKey(th.bot, th.thread), th]));
  const sessionsById = new Map(input.sessions.map((s) => [s.id, s]));

  // 1. Needs you: open asks (oldest first) + blocked terminals not already listed
  const sortedAsks = [...input.asks].sort((a, b) => a.ts - b.ts);
  const askTargets = new Set<string>();
  for (const a of sortedAsks) {
    askTargets.add(a.bot);
    out.push({
      id: `needs:ask:${a.bot}:${a.id}`,
      section: "needs",
      title: a.title,
      subtitle: a.subtitle,
      keywords: [a.bot, a.id, a.cwd ?? ""],
      status: "needs",
      target: { kind: "ask", bot: a.bot, askId: a.id },
    });
  }
  for (const s of input.sessions) {
    if (!s.needs) continue;
    if (askTargets.has(`term:${s.id}`)) continue;
    out.push({
      id: `needs:session:${s.id}`,
      section: "needs",
      title: s.title,
      subtitle: s.displayCwd ?? s.cwd,
      keywords: [s.agent, s.cwd, s.id],
      status: "needs",
      target: { kind: "session", session: s.id },
    });
  }

  // 2. Recent (MRU): live bots/threads and sessions, newest first
  let recentCount = 0;
  for (const entry of input.mru) {
    if (recentCount >= MAX_RECENT) break;
    if (entry.kind === "bot") {
      const bot = botsByName.get(entry.bot);
      if (!bot) continue;
      recentCount++;
      const botTitle = bot.displayName || bot.name;
      const thread = entry.thread ? threadsByKey.get(threadKey(bot.name, entry.thread)) : undefined;
      out.push({
        id: `recent:bot:${entry.bot}:${entry.thread ?? ""}`,
        section: "recent",
        title: thread?.title.trim() || botTitle,
        subtitle: thread ? threadSubtitle(botTitle, thread.displayCwd ?? thread.cwd) : (entry.thread ?? bot.subtitle),
        keywords: [bot.name, bot.displayName ?? "", entry.thread ?? "", thread?.cwd ?? ""],
        status: bot.working ? "busy" : bot.online ? "ok" : "idle",
        target: { kind: "bot", bot: bot.name, thread: entry.thread ?? null },
      });
    } else {
      const ses = sessionsById.get(entry.session);
      if (!ses) continue;
      recentCount++;
      out.push({
        id: `recent:session:${ses.id}`,
        section: "recent",
        title: ses.title,
        subtitle: ses.displayCwd ?? ses.cwd,
        keywords: [ses.agent, ses.cwd, ses.id],
        status: ses.needs ? "needs" : ses.status === "failed" ? "err" : ses.busy ? "busy" : ses.status === "running" || ses.status === "starting" ? "ok" : "idle",
        target: { kind: "session", session: ses.id },
      });
    }
  }

  // 3. Spaces (ordered Space groups)
  for (const sp of input.spaces) {
    const shortcut = sp.index < 9 ? (mac ? `⌘⌥${sp.index + 1}` : `Ctrl+Alt+${sp.index + 1}`) : undefined;
    out.push({
      id: `space:${sp.index}:${sp.cwd}`,
      section: "spaces",
      title: folderName(sp.displayCwd ?? sp.cwd),
      subtitle: sp.displayCwd ?? sp.cwd,
      keywords: [sp.cwd, String(sp.index + 1)],
      shortcut,
      badge: spaceBadge(sp.cwd),
      status: sp.needs ? "needs" : sp.busy ? "busy" : undefined,
      target: { kind: "space", cwd: sp.cwd, index: sp.index },
    });
  }

  // 4. Agents: bots + AI agent CLI sessions (bare shells stay in Spaces and Recent)
  for (const bot of input.bots) {
    out.push({
      id: `agent:bot:${bot.name}`,
      section: "agents",
      title: bot.displayName || bot.name,
      subtitle: bot.subtitle,
      keywords: [bot.name, bot.displayName ?? ""],
      status: bot.working ? "busy" : bot.online ? "ok" : "idle",
      target: { kind: "bot", bot: bot.name },
    });
  }
  for (const ses of input.sessions) {
    const isAgent = ses.isAgent ?? ses.agent !== "shell";
    if (!isAgent) continue;
    out.push({
      id: `agent:session:${ses.id}`,
      section: "agents",
      title: ses.title,
      subtitle: ses.displayCwd ?? ses.cwd,
      keywords: [ses.agent, ses.cwd, ses.id],
      status: ses.needs ? "needs" : ses.status === "failed" ? "err" : ses.busy ? "busy" : ses.status === "running" || ses.status === "starting" ? "ok" : "idle",
      target: { kind: "session", session: ses.id },
    });
  }

  // 5. Actions
  const L = input.actionLabels;
  if (input.canSplit !== false) {
    out.push({
      id: "action:auto-split",
      section: "actions",
      title: L.autoSplit,
      shortcut: mac ? "⌘⇧\\" : "Ctrl+Shift+\\",
      keywords: ["split", "tile", "pane", "auto"],
      target: { kind: "action", action: "auto-split" },
    });
  }
  if (input.canEqualize !== false) {
    out.push({
      id: "action:equalize",
      section: "actions",
      title: L.equalize,
      shortcut: mac ? "⌘⌃=" : "Ctrl+Alt+=",
      keywords: ["equalize", "even", "panes", "balance"],
      target: { kind: "action", action: "equalize" },
    });
  }
  out.push(
    {
      id: "action:toggle-sidebar",
      section: "actions",
      title: L.toggleSidebar,
      shortcut: mac ? "⌘B" : "Ctrl+Shift+B",
      keywords: ["sidebar", "hide", "show"],
      target: { kind: "action", action: "toggle-sidebar" },
    },
    {
      id: "action:toggle-rail",
      section: "actions",
      title: L.toggleRail,
      keywords: ["rail", "space", "spaces"],
      target: { kind: "action", action: "toggle-rail" },
    },
    {
      id: "action:mode-spaces",
      section: "actions",
      title: L.modeSpaces,
      keywords: ["sidebar", "spaces", "mode"],
      target: { kind: "action", action: "mode-spaces" },
    },
    {
      id: "action:mode-agents",
      section: "actions",
      title: L.modeAgents,
      keywords: ["sidebar", "agents", "mode"],
      target: { kind: "action", action: "mode-agents" },
    },
    {
      id: "action:mode-classic",
      section: "actions",
      title: L.modeClassic,
      keywords: ["sidebar", "classic", "mode"],
      target: { kind: "action", action: "mode-classic" },
    },
  );
  if (L.openRooms) {
    out.push({
      id: "action:open-rooms",
      section: "actions",
      title: L.openRooms,
      keywords: ["rooms", "group", "multi-bot", "discussion"],
      target: { kind: "action", action: "open-rooms" },
    });
  }

  return out;
}

/** Korean/NFC-safe substring filtering using `searchKey` + `matchesSearch` from `lib/textMatch.ts`. */
export function filterGotoItems(items: readonly GotoItem[], query: string): GotoItem[] {
  const tokens = query
    .trim()
    .split(/\s+/)
    .map(searchKey)
    .filter(Boolean);
  if (!tokens.length) return [...items];
  return items.filter((item) => {
    const fields = [item.title, item.subtitle, ...(item.keywords ?? [])];
    return tokens.every((tok) => matchesSearch(tok, ...fields));
  });
}

/** Group items into non-empty sections preserving `GOTO_SECTIONS` order. */
export function groupGotoItems(items: readonly GotoItem[]): { section: GotoSection; items: GotoItem[] }[] {
  const by = new Map<GotoSection, GotoItem[]>();
  for (const it of items) {
    const list = by.get(it.section);
    if (list) list.push(it);
    else by.set(it.section, [it]);
  }
  const out: { section: GotoSection; items: GotoItem[] }[] = [];
  for (const sec of GOTO_SECTIONS) {
    const list = by.get(sec);
    if (list?.length) out.push({ section: sec, items: list });
  }
  return out;
}
