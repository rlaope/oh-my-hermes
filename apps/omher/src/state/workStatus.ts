// A bot's work state at a glance: finished (the done mark), stuck (stall detection) and how many bots work (the
// overview line and the tray). Pure selectors over the store; the store records `lastDone` at a turn's end and
// `lastEventAt` on each bridge event for a chat with a running turn.
import { askOpen, THINKING, WORKING, type AppState, type AskKind, type Chat, type Step, type Turn } from "./store";
import { failedSteps, headline, liveAction } from "../chat/activity/groups";
import { maskSecrets } from "../lib/secrets";
import { threadKey } from "../threads/types";

/** No event for this long while a turn runs, no tool step running and no ask open: the turn reads as quiet. */
export const STALL_MS = 180_000;
/** The sidebar's done mark shows at most this long after the end (and until the chat is opened). */
export const DONE_MARK_MS = 30 * 60_000;
/** The open chat's NowLine says "Done" this long after the end. */
export const DONE_NOW_MS = 6_000;
/** A turn shorter than this with no steps gets no done mark (a quick reply needs no ceremony). */
export const QUICK_MS = 3_000;

/** How a turn ended, as the done mark says it. */
export interface LastDone {
  /** When it ended (ms). */
  at: number;
  /** How long it ran (ms). */
  ms: number;
  outcome: NonNullable<Turn["outcome"]>;
  /** The response may have finished normally even though some steps failed. */
  failedSteps: number;
  /** The person opened the chat since (or had it open when it ended): no sidebar mark. */
  seen?: boolean;
}

/** The done mark a turn that ends now leaves: none for a quick reply without steps. */
export function doneOf(turn: Turn, now: number, outcome: NonNullable<Turn["outcome"]>): LastDone | undefined {
  if (turn.resumed) return undefined; // A restart tells us when we reattached, not how long the turn ran.
  const ms = Math.max(0, now - turn.startedAt);
  if (ms < QUICK_MS && turn.steps.length === 0) return undefined;
  return { at: now, ms, outcome, failedSteps: failedSteps(turn.steps) };
}

/** The step of the running turn still running (no end yet), the newest one. */
export function runningStep(chat: Chat | undefined): Step | undefined {
  const steps = chat?.turn?.steps ?? [];
  for (let i = steps.length - 1; i >= 0; i -= 1) if (steps[i].endedAt === undefined) return steps[i];
  return undefined;
}

/** When the chat's running turn last heard anything (ms): its newest event, else its start. */
export function lastHeard(chat: Chat): number {
  return Math.max(chat.lastEventAt ?? 0, chat.turn?.startedAt ?? 0);
}

/** The two live surfaces share the same priority after any open request.
 *  Only an independent status (e.g. a retry) can supersede a running action.
 *  A tool's stored status can include arguments and outlive its step. */
export function liveWorkStatus(turn: Turn): string {
  const status = !turn.toolStatus && turn.status ? headline(maskSecrets(turn.status)) : undefined;
  if (status && status !== WORKING && status !== THINKING) return status;
  return liveAction(turn.steps) ?? status ?? WORKING;
}

/** The first approval, question or secure prompt of this chat still waiting on the person. */
export function openAskKind(chat: Chat): AskKind | null {
  for (const item of chat.items) {
    if ((item.kind === "approval" || item.kind === "clarify" || item.kind === "secure") && askOpen(chat.items, item)) return item.kind;
  }
  return null;
}

/** Quiet: a turn runs, nothing waits on the person, no tool step runs (or may run: a turn found running on a reconnect,
 *  until its first event), and no event came for STALL_MS. */
export function isStalled(chat: Chat | undefined, now: number): boolean {
  if (!chat?.turn) return false;
  if (runningStep(chat) || chat.stepsUnknown) return false;
  if (now - lastHeard(chat) < STALL_MS) return false;
  return !openAskKind(chat);
}

/** The machine slept at least this long between two checks: every running turn's quiet clock starts again. */
export const SLEEP_MS = 60_000;

/** How long the machine slept between two checks `wallGap` (Date.now) and `monoGap` (performance.now) apart: the
 *  monotonic clock stands still during sleep on macOS, so the difference is the sleep. A timer slowed down in a hidden
 *  window moves both clocks alike and reads as no sleep. 0 below SLEEP_MS. */
export function sleptFor(wallGap: number, monoGap: number): number {
  const d = wallGap - monoGap;
  return d >= SLEEP_MS ? d : 0;
}

/** Whole minutes without news (for "quiet 3m"). */
export const quietMinutes = (chat: Chat, now: number) => Math.max(0, Math.floor((now - lastHeard(chat)) / 60_000));

/** The sidebar's done mark of a chat: its last end while not seen and not older than DONE_MARK_MS.
 *  Never shown while a notify/watch background process is still waiting to wake this chat (rule 100). */
export function doneMark(chat: Chat | undefined, now: number): LastDone | null {
  const d = chat?.lastDone;
  if (!d || d.seen || chat?.turn || (chat?.bgWaiting ?? 0) > 0) return null;
  return now - d.at < DONE_MARK_MS ? d : null;
}

/** When the sidebar's done mark of `d` lapses (ms), or null when it shows no more (seen, none, or past). */
export function markEnd(d: LastDone | undefined, now: number): number | null {
  if (!d || d.seen) return null;
  const end = d.at + DONE_MARK_MS;
  return end > now ? end : null;
}

/** The open chat's "Done" moment: its last end within DONE_NOW_MS (seen or not). */
export function doneNow(chat: Chat | undefined, now: number): LastDone | null {
  const d = chat?.lastDone;
  if (!d || chat?.turn || (chat?.bgWaiting ?? 0) > 0) return null;
  return now - d.at >= 0 && now - d.at < DONE_NOW_MS ? d : null;
}

/** One working bot: which of its chats run (its main chat key and thread keys) and whether all of them are quiet. */
export interface Working {
  bot: string;
  keys: string[];
  quiet: boolean;
}

/** The bots at work now, in `order` (the sidebar's): the main chat or any thread running (or the bot's own running
 *  flag). A bot is quiet when every chat of it that runs is stalled. */
export function workingBots(state: AppState, order: string[], now: number): Working[] {
  const out: Working[] = [];
  for (const name of order) {
    const bot = state.bots.find((b) => b.name === name);
    const keys: string[] = [];
    if (state.chats[name]?.turn) keys.push(name);
    for (const r of state.threads[name] ?? []) {
      const key = threadKey(name, r.thread);
      if (state.chats[key]?.turn) keys.push(key);
    }
    if (!keys.length && !bot?.running) continue;
    const quiet = keys.length > 0 && keys.every((k) => isStalled(state.chats[k], now));
    out.push({ bot: name, keys, quiet });
  }
  return out;
}

/** The overview's counts: bots working (not quiet) and quiet. */
export function workCounts(list: Working[]): { working: number; quiet: number } {
  const quiet = list.filter((w) => w.quiet).length;
  return { working: list.length - quiet, quiet };
}

/** The working bot the overview opens next after `current` (the chat on screen), in list order, wrapping. */
export function nextWorking(list: Working[], current: string | null): Working | null {
  if (!list.length) return null;
  const at = list.findIndex((w) => w.bot === current || w.keys.includes(current ?? "\u0000"));
  return list[(at + 1) % list.length];
}
