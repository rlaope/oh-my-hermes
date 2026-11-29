// After omher ended without an orderly quit (a crash, a kill, a power loss), the person chooses which saved TERMINALS
// rows come back instead of omher restoring every one of them (BOUNDARY rule 36). The shell tells the page how the
// last run ended before the page's first script runs (`window.__OMHER_LAST_END__`, src-tauri run_mark.rs): whether
// it was unclean, whether that was the second unclean end within ten minutes (a crash loop), the version that run was
// when an update came in between, and this run's start. These functions are pure; restoreAsk.ts holds the rows and
// applies the person's choice through the one restore path (sessions.ts `restore`), and RestorePicker.tsx draws it.
import type { SavedSession } from "./resume";
import { isGone, isShell, isTerminalRec, sessionMode, termCli, termFallbackName, type AgentId, type AgentInfo } from "../sessions/agents";
import { pickTitle } from "../sessions/titles";
import { restoreLine } from "../sessions/fgResume";
import { TERM_CONTINUES, termComesBack } from "../sessions/termConv";
import { pathKey } from "../sessions/folders";

/** How the last run ended, as the shell says it. */
export interface LastEnd {
  unclean: boolean;
  loop: boolean;
  /** The version the last run was, when it differs from this one. */
  from: string | null;
  /** This run's start (ms since the epoch): one question per run, not one per page load. */
  launch: number;
}

const VERSION = /^[0-9A-Za-z.+-]{1,32}$/;

/** The shell's answer, or null when there is none or it is out of shape (a clean end, then: no question on doubt). */
export function parseLastEnd(v: unknown): LastEnd | null {
  if (typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  if (typeof o.unclean !== "boolean" || typeof o.loop !== "boolean" || typeof o.launch !== "number" || !Number.isFinite(o.launch)) return null;
  const from = typeof o.from === "string" && VERSION.test(o.from) ? o.from : null;
  return { unclean: o.unclean, loop: o.unclean && o.loop, from: o.unclean ? from : null, launch: o.launch };
}

/** What the page read at its start (the main window's initialization script; e2e sets the same global). */
export function readLastEnd(): LastEnd | null {
  if (typeof window === "undefined") return null;
  return parseLastEnd((window as unknown as { __OMHER_LAST_END__?: unknown }).__OMHER_LAST_END__);
}

/** The question, kept in this computer's storage until the person answers it: `pending` while it waits (Decide later,
 *  a quit before the answer), so it is asked again at the next start, clean or not; answered, it keeps the run it
 *  was asked in so a reload of that run does not ask again. */
export const ASK_KEY = "omher.restore.ask";

export interface RestoreAsk {
  v: 1;
  launch: number;
  pending: boolean;
  loop: boolean;
  from: string | null;
  /** The rows it was about once asked: a question left for later is about those only, not about rows made since. */
  ids?: string[];
}

const SESSION_ID = /^s\d{1,9}$/;

export function parseAsk(raw: string | null | undefined): RestoreAsk | null {
  if (!raw) return null;
  let v: unknown;
  try {
    v = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  if (o.v !== 1 || typeof o.launch !== "number" || typeof o.pending !== "boolean" || typeof o.loop !== "boolean") return null;
  const ids = Array.isArray(o.ids) ? o.ids.filter((x): x is string => typeof x === "string" && SESSION_ID.test(x)) : undefined;
  return { v: 1, launch: o.launch, pending: o.pending, loop: o.loop, from: typeof o.from === "string" && VERSION.test(o.from) ? o.from : null, ...(ids ? { ids } : {}) };
}

/** The question this start asks, or null: a new unclean end (once per run), else one the person left for later. */
export function askAtBoot(last: LastEnd | null, stored: RestoreAsk | null): RestoreAsk | null {
  if (last?.unclean && stored?.launch !== last.launch) return { v: 1, launch: last.launch, pending: true, loop: last.loop, from: last.from };
  return stored?.pending ? stored : null;
}

/** What a row does when it comes back, as `restore` brings it back: continues its conversation (Claude Code, Codex,
 *  a Shell row with one of them in front and its id), starts its program again (oh-my-hermes), comes back paused (a
 *  Shell row and the rest that were running: Resume starts a fresh one) or as it ended. */
export type RowKind = "resume" | "again" | "paused" | "ended";

export interface PickRow {
  id: string;
  agent: AgentId;
  /** The CLI in front of a Shell row when it was saved. */
  fg?: string;
  title: string;
  /** `claude`, `codex`, `shell`, ... */
  program: string;
  cwd: string;
  kind: RowKind;
}

/** Whether saved row `s` is one TERMINALS lists after a restore (the rows the question is about); drafts, rows of an
 *  agent omher no longer offers and chat-mode rows start nothing and come back with any answer. */
export function asksAbout(s: SavedSession, agents: AgentInfo[] | null | undefined): boolean {
  if (s.draft || isGone(s.agent) || (s.agent === "dsh" && s.view === "terminal")) return false;
  return isTerminalRec(agents, { agent: s.agent, open: s.open, status: "exited" });
}

/** The same decision `restore` makes for a row, named. */
export function rowKind(s: SavedSession, agents: AgentInfo[] | null | undefined): RowKind {
  if (!s.running) return "ended";
  if (sessionMode(agents, s) !== "terminal") return "paused";
  const line = restoreLine(s);
  if (!termComesBack(s) && line === null) return "paused";
  const continues = line !== null ? !!s.fgSession : !!s.agentSession && TERM_CONTINUES.includes(s.agent);
  return continues ? "resume" : "again";
}

/** The rows the question lists, in the saved order (of `ids` only, when it names them). */
export function pickRows(saved: SavedSession[], agents: AgentInfo[] | null | undefined, ids?: readonly string[]): PickRow[] {
  return saved
    .filter((s) => asksAbout(s, agents) && (!ids || ids.includes(s.id)))
    .map((s) => {
      const fg = isShell(s.agent) ? s.fgCli : undefined;
      const rec = { agent: s.agent, ...(fg ? { fgAgent: fg } : {}) };
      return {
        id: s.id,
        agent: s.agent,
        ...(fg ? { fg } : {}),
        title: pickTitle(s, termFallbackName(rec, agents)).title,
        program: termCli(rec),
        cwd: s.cwd,
        kind: rowKind(s, agents),
      };
    });
}

/** The rows by folder (the same folder spelled two ways is one), each group in the order its first row was saved. */
export function byFolder(rows: PickRow[]): { cwd: string; rows: PickRow[] }[] {
  const groups = new Map<string, { cwd: string; rows: PickRow[] }>();
  for (const r of rows) {
    const k = pathKey(r.cwd);
    const g = groups.get(k);
    if (g) g.rows.push(r);
    else groups.set(k, { cwd: r.cwd, rows: [r] });
  }
  return [...groups.values()];
}

/** What is ticked when the question opens: every row, or none after a crash loop (one of them may be what keeps
 *  ending omher). */
export function firstTicks(rows: PickRow[], loop: boolean): Set<string> {
  return new Set(loop ? [] : rows.map((r) => r.id));
}

/** The saved list one answer restores: every row the question did not list, and of its rows the ones `keep` names.
 *  Restore all keeps them all, Start fresh none. */
export function chosen(saved: SavedSession[], rows: PickRow[], keep: ReadonlySet<string>): SavedSession[] {
  const asked = new Set(rows.map((r) => r.id));
  return saved.filter((s) => !asked.has(s.id) || keep.has(s.id));
}

/** The keyboard on the list: ↑ ↓ Home End move, Space ticks or unticks, Enter restores what is ticked, Esc leaves the
 *  question for later. `focus` is a row's index. */
export type PickKey = { focus: number; ticked: Set<string>; act?: "selected" | "later" };

export function pickKey(key: string, focus: number, ticked: ReadonlySet<string>, rows: PickRow[]): PickKey | null {
  const n = rows.length;
  const at = (i: number) => ({ focus: Math.max(0, Math.min(n - 1, i)), ticked: new Set(ticked) });
  switch (key) {
    case "ArrowDown":
      return at(focus + 1);
    case "ArrowUp":
      return at(focus - 1);
    case "Home":
      return at(0);
    case "End":
      return at(n - 1);
    case " ": {
      const id = rows[focus]?.id;
      const next = new Set(ticked);
      if (id) {
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      return { focus, ticked: next };
    }
    case "Enter":
      return { focus, ticked: new Set(ticked), act: "selected" };
    case "Escape":
      return { focus, ticked: new Set(ticked), act: "later" };
    default:
      return null;
  }
}
