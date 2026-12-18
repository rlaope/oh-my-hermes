// What a TERMINALS row's Claude Code or Codex is really doing: working, waiting for the person (and for what),
// finished, stopped by a limit (until when), signed out, or failed. Before this a row was "working" while its output
// meant work and otherwise "waiting", and after a bell it could not tell a finished turn from a question. omher puts
// no hook, script or variable into the CLI for this (rule 11); it reads what the CLI already says about itself
// (rule 58), in this order (ideas from 2rami/kasaterm (MIT), code written fresh):
//
// 1. Claude Code's own list of its sessions (`claude agents --json`, read by the shell: src-tauri/src/agent_state.rs):
//    `busy`, `waiting` with what it waits for (`permission`, ...), or `idle`. A bare `waiting` that names nothing is
//    not an approval.
// 2. The tail of the row's own conversation file (the shell again): the last conversation line says whether the turn
//    runs, completed or stopped, and Claude Code's API error lines say "limited until ..." or "signed out"; an open
//    `AskUserQuestion` (Claude Code) or `request_user_input` (Codex) is a question.
// 3. The screen (term/screenAsk.ts): its permission dialog or choice menu. It decides when 1 and 2 are silent or
//    disagree, and it is the only source for Codex's dialogs.
// 4. The work signal (workSignal.ts, OSC 9;4 progress: termActivity.ts `flowing`): it can raise a row to working,
//    never lower what a higher source said.
//
// On top of these, with Settings › Terminal "Claude Code hooks" on (rule 66), a Claude Code row omher started reports
// its own turn and approval boundaries through its hooks (src-tauri/src/claude_hooks.rs): the latest of a prompt
// submitted, a finished turn, an approval or a question opened, kept by omher's relay with its time. `hookState`
// lets it decide at the moment it happened only while nothing newer says otherwise; with no hook reading (the switch
// off, an older Claude Code, hooks disabled by a policy, Windows) the four sources above decide exactly as before.
//
// And three timing rules: for ENTER_OPEN_MS after the person presses Enter the turn counts as open before any source
// says so; an open turn with no work signal, no dialog and no growth of its file for QUIET_CLOSE_MS is closed (an API
// error can end a turn without a closing line); a completed turn is "done" only once its file stayed unchanged for
// DONE_SETTLE_MS and nothing of it still runs in the background.
//
// Last, a program's own OSC 7501 report (term/programStatus.ts, rule 79) fills in for a Claude Code or Codex row only
// while every source above is silent (`resolveAgentState` would say null); for every other row it is the only source,
// set when it arrives (`setReport`), and the row shows it as it shows these states.
//
// `resolveAgentState` is the one rule, pure, its inputs plain data; the poll below gathers them for every row with
// Claude Code or Codex in front, every POLL_MS, and keeps the answer per row for the sidebar, the split card, Needs
// you, the update prompt and the status file of rule 34.
import { useSyncExternalStore } from "react";
import { t } from "../i18n";
import type { ScreenAskKind } from "./term/screenAsk";
import { sessionEnding } from "../app/sessionEnd";
import { outputWorking, type Beat } from "./workSignal";

/** How long after Enter the turn counts as open with no source saying so yet. */
export const ENTER_OPEN_MS = 4_000;
/** An open turn with no work, no dialog and no growth for this long is closed. */
export const QUIET_CLOSE_MS = 6_000;
/** A completed turn is "done" once its file stayed unchanged this long. */
export const DONE_SETTLE_MS = 5_000;
/** How often the poll asks the shell (Claude Code's list is cached there for 4 s, per Claude home). */
export const POLL_MS = 2_000;
/** Characters of a reason line kept (the shell sends at most this many). */
export const REASON_MAX = 120;
/** How long a tick waits for the shell's answer before it goes on without it: one lost reply never stops the poll. */
export const ASK_TIMEOUT_MS = 8_000;
/** An ask still out this long is given up, and the next tick asks again; until then no second ask goes out. */
export const ASK_STALE_MS = 30_000;
/** Claude Code's list for a row is asked at most every LIST_BASE_MS; while its answer stays the same and the row has
 *  had no output or key, twice as long each time, up to LIST_MAX_MS; back to LIST_BASE_MS on activity. */
export const LIST_BASE_MS = 4_000;
export const LIST_MAX_MS = 60_000;

/** A key or a card answer at most this long before a hook's recorded time still answers its wait: the relay stamps
 *  an event only once `sh` and the omher binary have started, so its time trails the dialog on screen (rule 66).
 *  Measured by claude_hooks.rs `relay_lag_bench` (run: `OMHER_HOOK_LAG_BENCH=1 cargo test --lib relay_lag_bench --
 *  --ignored --nocapture`; macOS, 14 CPUs, debug build): median 8 to 18 ms, at most 37 to 44 ms with every CPU
 *  busy; 250 ms is over five times that. The first start of a binary macOS has not checked yet (a
 *  fresh copy, as after an update) took 1.3 to 2.2 s: an answer in that window is missed and the wait lasts until the
 *  next work output, a newer list or transcript reading, or the next key. */
export const HOOK_LAG_MS = 250;

/** The CLIs this reads. */
export const STATE_AGENTS: readonly string[] = ["claude", "codex"];

export type WaitKind = "permission" | "question";
export type AgentStateKind = "working" | "waiting" | "done" | "idle" | "limited" | "signedOut" | "error";

export interface AgentState {
  state: AgentStateKind;
  /** waiting: what for (the only waits that are "needs you") */
  wait?: WaitKind;
  /** limited, signed out, error: what the CLI said (one line, at most REASON_MAX) */
  reason?: string;
  /** an error that passes by itself (overloaded, unreachable, a dropped stream) or a request being retried: never
   *  rings */
  transient?: boolean;
  /** which source decided (tests and the e2e read it) */
  by: "list" | "transcript" | "screen" | "enter" | "work" | "hook" | "report";
}

/** What the shell reads of a conversation file's end (agent_state.rs `Tail`). */
export interface TailFacts {
  turn?: "open" | "done" | "stopped" | null;
  error?: { kind: "limit" | "auth" | "transient" | "other"; text: string } | null;
  retrying?: boolean;
  question?: boolean;
  model?: string | null;
  /** the file's mtime, ms since the epoch */
  changedAt: number;
  /** the files the CLI edited in the window read, only when asked (`edits`, rule 64): the path as the CLI wrote it and
   *  when the edit's result came, ms since the epoch; at most 32, the latest */
  edits?: { path: string; at: number }[] | null;
}

/** A Claude Code hook event as omher's relay kept it (claude_hooks.rs `Hook`, rule 66): a prompt submitted, the turn
 *  finished, an approval or a question opened; when (ms since the epoch); a permission request's tool name. */
export interface HookFacts {
  event: "prompt" | "stop" | "permission" | "question";
  at: number;
  tool?: string | null;
}

/** What the shell found for one row (agent_state.rs `Facts`). */
export interface ShellFacts {
  pty: number;
  status?: "busy" | "waiting" | "idle" | null;
  waitingFor?: string | null;
  /** when the list that gave `status` ran, ms since the epoch (it may be older than the ask: the shell keeps it 4 s) */
  listAt?: number | null;
  tail?: TailFacts | null;
  /** the row's conversation's latest hook event, only when asked (`hooks`, rule 66) */
  hook?: HookFacts | null;
}

export interface StateInput {
  now: number;
  /** source 1: Claude Code's list, when it answered for this row */
  list?: { status: "busy" | "waiting" | "idle"; waitingFor?: string | null } | null;
  /** source 2 */
  tail?: TailFacts | null;
  /** source 3: the dialog the screen shows now */
  screen?: ScreenAskKind | null;
  /** source 4: the output means work, or the program reports progress */
  working: boolean;
  /** ms since the epoch of the person's last Enter in this terminal */
  enterAt?: number;
  /** work the agent says still runs in the background */
  background?: number;
  /** rule 66: the latest hook event of the row's conversation, and when the list in `list` was read */
  hook?: HookFacts | null;
  listAt?: number | null;
  /** ms since the epoch of the person's last key in this terminal, or of an answer the Needs-you card sent there */
  keyAt?: number;
  /** its output's beats (workSignal.ts): for a hook's wait only those after the event count, as work by themselves
   *  (`outputWorking`: not a progress report, which a program may hold through a dialog) */
  beats?: readonly Beat[];
  /** when this run of the row's program started (ms since the epoch; a Restart or a restore starts a new one): a hook
   *  event from before it is of an earlier run */
  since?: number;
  /** the program's own latest OSC 7501 report as a state (term/programStatus.ts, rule 79): only when every other
   *  source is silent */
  report?: AgentState | null;
}

/** Claude Code's `waitingFor` as a wait the person must answer, else null (an idle prompt, a word omher does not know). */
export function waitOf(waitingFor: string | null | undefined): WaitKind | null {
  if (!waitingFor) return null;
  if (waitingFor === "permission" || waitingFor.startsWith("permission")) return "permission";
  if (/question|elicitation|input|answer/.test(waitingFor)) return "question";
  return null;
}

/** What the row's hook reading says, when it may decide (rule 66), else null and the other sources decide as without
 *  hooks. It may decide only while every reading newer than it agrees with it:
 *  - a newer transcript (its file changed after the event) agrees with a prompt when its turn is open with no error, with
 *    a finished turn when its turn is done with no error, and never with an approval or a question (the conversation
 *    moved on after the dialog opened);
 *  - a newer list (read after the event) agrees with a prompt when busy, with a finished turn when idle, and with an
 *    approval or a question when waiting; a list whose time is unknown counts as newer;
 *  - the person's own key or a card answer from HOOK_LAG_MS before an approval or a question was recorded on (they
 *    answered it, or at least met it; the relay's stamp trails the dialog), and output after the event that means
 *    work (a dialog does not animate; the spinner that ran up to it does not count), end a wait's say; an Enter or any work signal after a finished turn (the
 *    person's own Stop hook can make Claude Code go on) end a stop's; an event from before this run of the program,
 *    and a prompt with no work signal and nothing written for QUIET_CLOSE_MS (an interrupt sends no Stop), end any.
 *  Then a prompt is working unless the screen shows a dialog; a finished turn is done unless the screen shows a dialog or
 *  background work still runs; an approval is a wait for permission (an `AskUserQuestion` request, or a question
 *  event, a wait for an answer). Pure. */
export function hookState(i: StateInput): AgentState | null {
  const h = i.hook;
  if (!h || !Number.isFinite(h.at)) return null;
  if (i.since !== undefined && h.at < i.since) return null;
  const wait = h.event === "permission" || h.event === "question";
  if (wait && ((i.keyAt !== undefined && i.keyAt >= h.at - HOOK_LAG_MS) || outputWorking(i.beats?.filter((b) => b.at > h.at), i.keyAt, i.now))) return null;
  // a prompt that never became a turn (Esc while hooks still checked it: no Stop comes and the transcript may not move)
  // expires as rule 58's open turn does: no work signal and nothing written for QUIET_CLOSE_MS
  if (h.event === "prompt" && !i.working && i.now - Math.max(h.at, i.tail?.changedAt ?? 0) >= QUIET_CLOSE_MS) return null;
  if (h.event === "stop" && ((i.enterAt !== undefined && i.enterAt > h.at) || i.working)) return null;
  const { tail, list } = i;
  if (tail && tail.changedAt > h.at) {
    const agrees = !tail.error && ((h.event === "prompt" && tail.turn === "open") || (h.event === "stop" && tail.turn === "done"));
    if (!agrees) return null;
  }
  if (list && (i.listAt == null || i.listAt > h.at)) {
    const agrees = h.event === "prompt" ? list.status === "busy" : h.event === "stop" ? list.status === "idle" : list.status === "waiting";
    if (!agrees) return null;
  }
  if (h.event === "prompt") return i.screen ? null : { state: "working", by: "hook" };
  if (h.event === "stop") return i.screen || (i.background ?? 0) > 0 ? null : { state: "done", by: "hook" };
  return { state: "waiting", wait: h.event === "question" || h.tool === "AskUserQuestion" ? "question" : "permission", by: "hook" };
}

const ERROR_STATE: Record<NonNullable<TailFacts["error"]>["kind"], AgentStateKind> = { limit: "limited", auth: "signedOut", transient: "error", other: "error" };

/** The row's state from its four sources at `now`, else the program's own report (rule 79); null when the CLI's own
 *  sources (1 and 2) know nothing, its screen shows no dialog and it reported nothing (the row keeps what it showed
 *  before this, from its output alone). Pure. */
export function resolveAgentState(i: StateInput): AgentState | null {
  return fromCli(i) ?? i.report ?? null;
}

function fromCli(i: StateInput): AgentState | null {
  const hooked = hookState(i);
  if (hooked) return hooked;
  const { list, tail } = i;
  // a wait for the person: the list naming it, the transcript's open question, else the screen's dialog
  const listWait = list?.status === "waiting" ? waitOf(list.waitingFor) : null;
  if (listWait) return { state: "waiting", wait: listWait, by: "list" };
  if (tail?.question && tail.turn === "open") return { state: "waiting", wait: "question", by: "transcript" };
  if (i.screen) return { state: "waiting", wait: i.screen === "approve" ? "permission" : "question", by: "screen" };
  // with neither of the CLI's own sources the row keeps what its output alone shows (an Enter, a key's echo say
  // nothing of a turn when the CLI says nothing)
  if (!list && !tail) return null;
  const retry = tail?.retrying ? { transient: true } : {};
  if (i.enterAt !== undefined && i.now - i.enterAt >= 0 && i.now - i.enterAt < ENTER_OPEN_MS) return { state: "working", by: "enter" };
  if (list?.status === "busy") return { state: "working", ...retry, by: "list" };
  // the transcript's open turn, closed when nothing has moved for a while (or the list says it is not busy)
  let open = tail?.turn === "open";
  if (open && !i.working && (i.now - tail!.changedAt >= QUIET_CLOSE_MS || !!list)) open = false;
  if (open) return { state: "working", ...retry, by: "transcript" };
  if (tail?.error) {
    const e = tail.error;
    return { state: ERROR_STATE[e.kind], reason: e.text.slice(0, REASON_MAX), ...(e.kind === "transient" ? { transient: true } : {}), by: "transcript" };
  }
  if (i.working) return { state: "working", by: "work" };
  if (tail?.turn === "done" && i.now - tail.changedAt >= DONE_SETTLE_MS && !(i.background && i.background > 0)) return { state: "done", by: "transcript" };
  if (tail?.turn || list) return { state: "idle", by: list ? "list" : "transcript" };
  return null;
}

/** Whether `s` waits for the person (the amber "needs you"): a permission or a question, never a plain idle prompt. */
export const needsYou = (s: AgentState | null | undefined): boolean => s?.state === "waiting" && !!s.wait;

/** Whether `s` says the CLI stopped on something wrong (a limit, a login, an error). */
export const stoppedWrong = (s: AgentState | null | undefined): boolean => s?.state === "limited" || s?.state === "signedOut" || s?.state === "error";

/** The row's second line for `s`, when its state has something to say ("" when it has not): "Limited until Nov 30 at
 *  5pm (Asia/Seoul)", "Signed out: sign in again", an error in the CLI's own words, "Retrying…". */
export function stateLine(s: AgentState | null | undefined): string {
  if (!s) return "";
  if (s.state === "limited") {
    const until = /\bresets?\s+(?:at\s+)?(.+)$/i.exec(s.reason ?? "")?.[1]?.trim();
    return until ? t("astate.limitedUntil", { when: until }) : t("astate.limited");
  }
  if (s.state === "signedOut") return t("astate.signedOut");
  if (s.state === "error") return s.reason || t("astate.error");
  if (s.state === "working" && s.transient) return t("astate.retrying");
  return "";
}

/** Two states that read the same (the poll tells the row only when this changes). */
const keyOf = (s: AgentState | null): string => (s ? `${s.state}|${s.wait ?? ""}|${s.reason ?? ""}|${s.transient ? 1 : 0}` : "");

// ---- the store --------------------------------------------------------------------------------------------------

const states = new Map<string, AgentState>();
/** Each row's latest OSC 7501 report as a state (rule 79), in memory only, until the row's Enter, prompt or exit ends
 *  it or the program reports again. */
const reports = new Map<string, AgentState>();
/** The poll runs: a Claude Code or Codex row's report waits for its next tick, which decides with it. */
let polling = false;
const subs = new Set<() => void>();
/** Bumped on every change: a reader of many rows (a folder's summary) re-renders on it. */
let version = 0;
const emit = () => {
  version++;
  for (const fn of [...subs]) fn();
};

/** Row `id`'s resolved state, if one is known. */
export const agentStateOf = (id: string): AgentState | undefined => states.get(id);

/** Set (or with null, forget) row `id`'s state; readers hear only of a change. */
export function setAgentState(id: string, s: AgentState | null): boolean {
  if (keyOf(states.get(id) ?? null) === keyOf(s)) {
    if (s) states.set(id, s); // the same face; `by` may differ
    return false;
  }
  if (s) states.set(id, s);
  else states.delete(id);
  emit();
  return true;
}

function subscribe(fn: () => void) {
  subs.add(fn);
  return () => subs.delete(fn);
}

/** Row `id`'s resolved state: its own re-render only when what it shows changes. */
export function useAgentState(id: string): AgentState | undefined {
  const get = () => states.get(id);
  return useSyncExternalStore(subscribe, get, get);
}

/** A number that changes whenever any row's state does (the TERMINALS list's folder summaries read every row). */
export function useAgentStatesVersion(): number {
  const get = () => version;
  return useSyncExternalStore(subscribe, get, get);
}

/** Row `id`'s latest report as a state (rule 79), if one stands. */
export const reportOf = (id: string): AgentState | undefined => reports.get(id);

/** Whether the poll runs (a row with Claude Code or Codex in front leaves its report to it then). */
export const agentPollRuns = (): boolean => polling;

/** Keep (or with null, forget) row `id`'s latest report (rule 79). `deferred` (a row with Claude Code or Codex in
 *  front while the poll runs): only kept, and the poll's next tick lets it fill in where the CLI's own sources are
 *  silent. Otherwise the row shows it now. True when the row's shown state changed here. */
export function setReport(id: string, s: AgentState | null, deferred: boolean): boolean {
  if (s) reports.set(id, s);
  else reports.delete(id);
  if (deferred) return false;
  return setAgentState(id, s);
}

/** Tests: forget every state. */
export function clearAgentStates(): void {
  reports.clear();
  if (!states.size) return;
  states.clear();
  emit();
}

// ---- the poll ---------------------------------------------------------------------------------------------------

/** One row the poll looks at. */
export interface PollRow {
  id: string;
  pty: number;
  /** the CLI in front: `claude` or `codex` */
  agent: string;
  conversation?: string;
  /** omher started this row's Claude Code itself, so its hooks may report (rule 66) */
  hooks?: boolean;
  /** when the row started, ms since the epoch */
  since?: number;
}

export interface PollDeps {
  /** the rows with Claude Code or Codex in front, running */
  rows(): PollRow[];
  /** the shell's read (absent in an older shell or the mock without it) */
  ask?(asks: { pty: number; agent: string; conversation?: string; list: boolean; edits?: boolean; hooks?: boolean }[]): Promise<ShellFacts[]>;
  /** whether Claude Code's list may be run now (not while omher is hidden with nothing to show) */
  listOk(): boolean;
  /** the rest of a row's input: its screen's dialog, its work signal, its last Enter and key, its background work */
  local(id: string, now: number): Omit<StateInput, "now" | "list" | "tail" | "hook" | "listAt" | "since">;
  /** when the row last printed or took a key (ms since the epoch); absent: always counts as active (no back-off) */
  activity?(id: string): number;
  /** a row's state changed (`prev` what it was) */
  changed(id: string, s: AgentState | null, prev: AgentState | null, facts: ShellFacts | null): void;
  /** the model its transcript names */
  model(id: string, model: string): void;
  /** whether the tails should also give the files edited (Settings › Terminal, rule 64); absent: never */
  editsOk?(): boolean;
  /** whether Claude Code rows' hook records are read (Settings › Terminal "Claude Code hooks", rule 66); absent: never */
  hooksOk?(): boolean;
  /** every row looked at this tick with the edits the shell sent for it (none when it sent none or did not answer);
   *  an empty list when no row is left (editOverlap.ts `noteEdits`) */
  edits?(seen: { row: PollRow; edits: { path: string; at: number }[] }[], now: number): void;
}

/** Start the poll: every POLL_MS while some row has Claude Code or Codex in front; nothing runs otherwise. Returns
 *  what stops it. While the session ends (app/sessionEnd.ts) it asks nothing and changes nothing: the CLIs dying as
 *  the desktop goes away are not "stopped" or "failed" turns, and the shell starts no `claude agents` then anyway.
 *  A tick waits at most ASK_TIMEOUT_MS for the shell's answer and then goes on with what the page itself sees; no
 *  second ask goes out while one is (for up to ASK_STALE_MS). Claude Code's list is asked per row on the back-off of
 *  LIST_BASE_MS / LIST_MAX_MS, not while the row's screen shows a dialog (the screen decides then), and its last
 *  answer stands for the ticks between. */
export function startAgentStatePoll(d: PollDeps, every = POLL_MS): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let busy = false;
  let cancelWait: (() => void) | undefined;
  /** the ask out now, and since when */
  let out: { at: number; p: Promise<ShellFacts[] | null> } | null = null;
  /** per row: when its list was last asked, the back-off now, what it said */
  const lists = new Map<string, { at: number; every: number; got: StateInput["list"]; listAt: number | null }>();
  const listKey = (l: StateInput["list"]) => (l ? `${l.status}|${l.waitingFor ?? ""}` : "");
  const tick = async () => {
    timer = null;
    if (stopped || busy) return;
    busy = true;
    try {
      if (sessionEnding()) return;
      const rows = d.rows().filter((r) => STATE_AGENTS.includes(r.agent));
      const ids = new Set(rows.map((r) => r.id));
      if (!rows.length || !d.ask) d.edits?.([], Date.now());
      // a row no longer looked at keeps only what its program itself reported (rule 79)
      for (const id of [...states.keys()]) if (!ids.has(id)) change(id, reports.get(id) ?? null, null);
      for (const id of [...lists.keys()]) if (!ids.has(id)) lists.delete(id);
      if (rows.length && d.ask) {
        const listOk = d.listOk();
        const t0 = Date.now();
        const local = new Map(rows.map((r) => [r.id, d.local(r.id, t0)] as const));
        const due = (r: PollRow) => {
          if (!listOk || r.agent !== "claude" || local.get(r.id)?.screen) return false;
          const m = lists.get(r.id);
          if (!m || !d.activity) return true;
          return t0 - m.at >= (d.activity(r.id) > m.at ? LIST_BASE_MS : m.every);
        };
        const edits = !!d.editsOk?.();
        const hooks = !!d.hooksOk?.();
        const asks = rows.map((r) => ({ pty: r.pty, agent: r.agent, ...(r.conversation ? { conversation: r.conversation } : {}), list: due(r), ...(hooks && r.hooks && r.agent === "claude" ? { hooks: true } : {}), ...(edits ? { edits } : {}) }));
        if (out && t0 - out.at >= ASK_STALE_MS) out = null;
        let got: ShellFacts[] | null = null;
        if (!out) {
          const mine = { at: t0, p: d.ask(asks).catch(() => null) };
          out = mine;
          void mine.p.finally(() => {
            if (out === mine) out = null;
          });
          // End this tick's wait on stop even if the shell never replies. Only the shell or staleness retires the ask.
          const deadline = new Promise<null>((resolve) => {
            const id = setTimeout(() => resolve(null), ASK_TIMEOUT_MS);
            cancelWait = () => {
              clearTimeout(id);
              resolve(null);
            };
          });
          got = await Promise.race([mine.p, deadline]);
          cancelWait?.();
          cancelWait = undefined;
          if (stopped || sessionEnding()) return;
        }
        const now = Date.now();
        const seen: { row: PollRow; edits: { path: string; at: number }[] }[] = [];
        for (const r of d.rows().filter((x) => ids.has(x.id))) {
          const f = got?.find((x) => x.pty === r.pty) ?? null;
          const asked = asks.find((a) => a.pty === r.pty)?.list;
          let listed: StateInput["list"] = f?.status ? { status: f.status, waitingFor: f.waitingFor ?? null } : null;
          let listAt = listed ? (f?.listAt ?? null) : null;
          const m = lists.get(r.id);
          if (asked && got) {
            const quiet = !!m && !!d.activity && listKey(m.got) === listKey(listed) && d.activity(r.id) <= m.at;
            lists.set(r.id, { at: t0, every: quiet ? Math.min(m!.every * 2, LIST_MAX_MS) : LIST_BASE_MS, got: listed, listAt });
          } else if (!asked && got && m) {
            listed = m.got;
            listAt = m.listAt;
          }
          const hook = hooks && r.hooks ? (f?.hook ?? null) : null;
          const s = resolveAgentState({ now, list: listed, listAt, tail: f?.tail ?? null, hook, report: reports.get(r.id) ?? null, ...(r.since !== undefined ? { since: r.since } : {}), ...(local.get(r.id) ?? d.local(r.id, now)) });
          change(r.id, s, f);
          const model = f?.tail?.model;
          if (model) d.model(r.id, model);
          seen.push({ row: r, edits: (edits && f?.tail?.edits) || [] });
        }
        d.edits?.(seen, now);
      }
    } finally {
      busy = false;
      if (!stopped) timer = setTimeout(() => void tick(), every);
    }
  };
  const change = (id: string, s: AgentState | null, f: ShellFacts | null) => {
    const prev = states.get(id) ?? null;
    if (setAgentState(id, s)) d.changed(id, s, prev, f);
  };
  timer = setTimeout(() => void tick(), every);
  polling = true;
  return () => {
    stopped = true;
    polling = false;
    cancelWait?.();
    if (timer !== null) clearTimeout(timer);
  };
}
