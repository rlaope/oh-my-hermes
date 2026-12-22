// Terminal history across restarts: what each TERMINALS session and bottom-panel tab showed is kept by the desktop
// shell in omher's own folder (`~/.omher/term-history/<key>.txt`, src-tauri/src/term_history.rs) and written back,
// dimmed, into the new terminal after omher restarts, under a one-line divider, before the program's own output.
// The text is the terminal's buffer serialized with `@xterm/addon-serialize` (its last HISTORY_LINES lines, no modes
// and no full-screen program's alternate screen), saved every HISTORY_EVERY_MS while it changed and when the page
// goes away. Settings › Terminal › History "Keep history across restarts" (`keepHistory`) turns all of it off, and
// turning it off removes every kept file at once. While the session ends (app/sessionEnd.ts) only the shell's own
// save request writes: the tick, the unload and park saves and a closed terminal's removal keep what was there. An end
// that is called off (a cancelled logoff, a failed Restart to update) removes the history of each terminal closed
// meanwhile, as its close would have.
import type { IMarker, Terminal } from "@xterm/xterm";
import { phonePage } from "../../app/remote";
import { onEndCleared, onEndSave, sessionEnding } from "../../app/sessionEnd";
import { locale, t } from "../../i18n";
import { terminalStorageReady } from "../storageKeys";
import { onTermSettings, readTermSettings } from "./settings";

/** Lines kept of one terminal (the shell keeps at most this many, and 1 MB). */
export const HISTORY_LINES = 2000;
/** A terminal whose buffer changed is saved this often. */
export const HISTORY_EVERY_MS = 30_000;

/** The shell's history calls (SessionHost implements them). */
export interface HistoryHost {
  /** `since`: when history was last turned on in this page (ms since the epoch); the shell drops a write from
   *  before its last clear, so a save still on its way when the person turns history off never makes a file again. */
  historySave(key: string, text: string, since: number): Promise<void>;
  historyRead(key: string, since?: number): Promise<{ text: string; at: number } | null>;
  historyRemove(key: string, since?: number): Promise<void>;
  historyPrune(keep: string[]): Promise<void>;
  historyClear(through?: number): Promise<void>;
}

export const historyOn = (): boolean => terminalStorageReady() && readTermSettings().keepHistory;

/** `text` drawn dim: faint from the start and again after every colour change (a reset would end it). */
export function dimmed(text: string): string {
  return `\x1b[0m\x1b[2m${text.replace(/\x1b\[[0-9;:]*m/g, "$&\x1b[2m")}\x1b[0m`;
}

/** The line between what was kept and the new program's output. */
export function divider(at: number): string {
  const time = new Date(at * 1000).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
  return `\r\n\x1b[0m\x1b[2m--- ${t("term.restored", { time })} ---\x1b[0m\r\n`;
}

type Serialize = typeof import("@xterm/addon-serialize").SerializeAddon;
let Ser: Serialize | null = null;
let serLoad: Promise<Serialize | null> | null = null;
const loadSer = () =>
  (serLoad ??= import("@xterm/addon-serialize").then(
    (m) => (Ser = m.SerializeAddon),
    () => (serLoad = null),
  ));

/** `text` without the whitespace and colour escapes (`ESC [ digits ; m`) it ends with. Walked from the end: the
 *  regex /(?:\s|\x1b\[[0-9;]*m)+$/ it replaces backtracked from every whitespace run, quadratic in the run's length
 *  (79 ms on 2000 lines with one 200-space run each, as a full-width TUI footer prints). */
export function trimTail(text: string): string {
  let end = text.length;
  while (end > 0) {
    const c = text[end - 1];
    if (/\s/.test(c)) {
      end--;
      continue;
    }
    if (c !== "m") break;
    let i = end - 2;
    while (i >= 0 && /[0-9;]/.test(text[i])) i--;
    if (i < 1 || text[i] !== "[" || text[i - 1] !== "\x1b") break;
    end = i - 1;
  }
  return text.slice(0, end);
}

/** The newest HISTORY_LINES lines of `term`'s main buffer, as text that redraws them: no modes, no full-screen
 *  program's alternate screen, no final cursor move, and no blank rows after the last line with text. */
export function serializeTail(term: Terminal, S: Serialize, from = 0): string {
  if (from >= term.buffer.normal.length) return "";
  const ser = new S();
  term.loadAddon(ser);
  try {
    const n = term.buffer.normal.length;
    const text = ser.serialize({ range: { start: Math.max(from, n - HISTORY_LINES), end: n - 1 }, excludeModes: true, excludeAltBuffer: true });
    return trimTail(text);
  } finally {
    ser.dispose();
  }
}

interface Tracked {
  /** the terminal now, or null while it cannot be read (parked, gone) */
  term: () => Terminal | null;
  dirty: boolean;
  failed?: boolean;
  boundary?: IMarker | null;
}

const tracked = new Map<string, Tracked>();
let host: HistoryHost | null = null;
/** When history was last turned on in this page (its load, or the switch): every save carries it. */
let onSince = Date.now();
let timer: ReturnType<typeof setInterval> | null = null;
const writing = new Map<string, Promise<void>>();
let clearing: Promise<void> | null = null;
let clearFailed = false;
let epoch = 0;

function markPast(tr: Tracked): void {
  tr.boundary?.dispose();
  tr.boundary = null;
  const term = tr.term();
  if (!term || term.buffer.active.type !== "normal") return;
  const b = term.buffer.normal;
  const cursor = b.baseY + b.cursorY;
  let last = b.length - 1;
  while (last > cursor && !b.getLine(last)?.translateToString(true).trim()) last--;
  tr.boundary = term.registerMarker(last - cursor) ?? null;
}

function firstAllowed(tr: Tracked, term: Terminal): number {
  if (tr.boundary === undefined) return 0;
  if (!tr.boundary || tr.boundary.isDisposed) markPast(tr);
  if (!tr.boundary) return term.buffer.normal.length;
  let y = tr.boundary.line + 1;
  while (term.buffer.normal.getLine(y)?.isWrapped) y++;
  return y;
}

export const historyEpoch = () => epoch;
export function historyParsed(term: Terminal, received: number): void {
  if (received === epoch || !historyOn()) return;
  for (const tr of tracked.values()) if (tr.term() === term) markPast(tr);
}

/** Each terminal's saves the shell has not answered yet. */
const saving = new Map<string, Set<Promise<void>>>();
/** Each closed terminal's removal the shell has not answered yet. The shell runs saves and removals in any order, so a
 *  removal is asked for once the saves sent before it are done, and a terminal opened again under the same key is
 *  saved and read once that removal is. */
const removing = new Map<string, Promise<void>>();

/** Save terminal `key` if it changed; settles when the shell has it. */
function save(key: string, tr: Tracked): Promise<void> {
  if (!Ser || !host || !historyOn() || tracked.get(key) !== tr || clearFailed) return Promise.resolve();
  const prior = clearing ?? writing.get(key);
  if (prior) return tr.dirty ? prior.then(() => save(key, tr)) : prior;
  if (!tr.dirty) return Promise.resolve();
  const term = tr.term();
  if (!term) return Promise.resolve();
  let text: string;
  try {
    text = serializeTail(term, Ser, firstAllowed(tr, term));
  } catch {
    tr.failed = true;
    return Promise.resolve();
  }
  tr.dirty = false;
  const [h, since] = [host, onSince];
  const send = () => h.historySave(key, text, since);
  const sent = saving.get(key) ?? new Set();
  saving.set(key, sent);
  try {
    const done: Promise<void> = (removing.get(key)?.then(send) ?? send())
      .then(
        () => {
          tr.failed = false;
        },
        () => {
          tr.failed = true;
          tr.dirty = true;
        },
      )
      .finally(() => {
        if (writing.get(key) === done) writing.delete(key);
        sent.delete(done);
        if (!sent.size && saving.get(key) === sent) saving.delete(key);
      });
    writing.set(key, done);
    sent.add(done);
    return done;
  } catch {
    tr.failed = true;
    tr.dirty = true;
    return Promise.resolve();
  }
}

/** Save every terminal that changed since it was last saved (the page going away); none while the session ends. */
export function flushHistory(): void {
  if (!historyOn() || sessionEnding()) return;
  for (const [key, tr] of tracked) void save(key, tr);
}

/** The shell's save request as the session ends (and the one save when it resumes): every terminal that changed,
 *  settled once the shell has them all. */
export async function flushHistoryNow(): Promise<boolean> {
  const started = epoch;
  if (clearing) await clearing;
  if (!historyOn()) return !clearFailed;
  if (started !== epoch || clearFailed) return false;
  if (!Ser && tracked.size) await loadSer();
  if (started !== epoch || (!Ser && tracked.size)) return false;
  await Promise.all([...writing.values(), ...[...tracked].map(([key, tr]) => save(key, tr))]);
  return started === epoch && !clearFailed && ![...tracked.values()].some((tr) => tr.failed);
}
onEndSave(() => flushHistoryNow().then(() => undefined));

/** `term`'s screen changed without its program printing (the person cleared or reset it): it is saved again, so a
 *  restart does not bring back what was cleared. */
export function historyChanged(term: Terminal): void {
  for (const tr of tracked.values()) if (tr.term() === term) tr.dirty = true;
}

/** Between two terminals' saves on the 30-s tick. */
export const HISTORY_SPREAD_MS = 50;

/** The 30-s tick: each terminal that changed is saved in a task of its own, HISTORY_SPREAD_MS apart. Serializing one
 *  full terminal takes about 10 ms; all of them in one task held the page for 52 to 61 ms with six sessions that
 *  printed and 86 to 99 ms with ten (Playwright WebKit): a dropped frame every 30 s while agents stream. The page
 *  going away still saves all at once. */
function flushSpread(): void {
  if (!historyOn() || sessionEnding()) return;
  let n = 0;
  for (const [key, tr] of tracked)
    if (tr.dirty)
      setTimeout(() => {
        if (tracked.get(key) === tr && historyOn() && !sessionEnding()) void save(key, tr);
      }, n++ * HISTORY_SPREAD_MS);
}

function tick(): void {
  const need = tracked.size > 0 && historyOn();
  if (need && !timer) timer = setInterval(flushSpread, HISTORY_EVERY_MS);
  else if (!need && timer) {
    clearInterval(timer);
    timer = null;
  }
}

let wired = false;
function wire(): void {
  if (wired || typeof window === "undefined") return;
  wired = true;
  window.addEventListener("pagehide", flushHistory);
  window.addEventListener("beforeunload", flushHistory);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flushHistory();
  });
}

/** Keep terminal `key`'s history from now on; `touch` marks it changed (its program printed). */
export function trackHistory(h: HistoryHost, key: string, term: () => Terminal | null): { touch: () => void; stop: () => void; flush: () => void } {
  host = h;
  const tr: Tracked = { term, dirty: false };
  tracked.set(key, tr);
  if (historyOn()) void loadSer();
  wire();
  tick();
  return {
    touch: () => {
      tr.dirty = true;
    },
    stop: () => {
      tr.boundary?.dispose();
      if (tracked.get(key) === tr) tracked.delete(key);
      tick();
    },
    /** save now if it changed (the terminal is about to be parked) */
    flush: () => {
      if (historyOn() && !sessionEnding()) void save(key, tr);
    },
  };
}

export async function keptHistory(h: HistoryHost, key: string) {
  if (!key || !historyOn()) return null;
  try {
    const started = epoch;
    if (clearing) await clearing;
    if (removing.has(key)) await removing.get(key);
    if (started !== epoch || clearFailed || !historyOn()) return null;
    const got = await h.historyRead(key, onSince);
    return started === epoch && historyOn() ? got : null;
  } catch {
    return null;
  }
}

/** What terminal `key` showed before the restart, ready to write into its new terminal (dimmed, then the divider);
 *  "" when nothing was kept or history is off. */
export async function restoredText(h: HistoryHost, key: string): Promise<string> {
  const got = await keptHistory(h, key);
  return got && got.text.trim() ? dimmed(got.text) + divider(got.at) : "";
}

function remove(h: HistoryHost, key: string): void {
  const since = onSince;
  const send = () => h.historyRemove(key, since);
  const before = [...(saving.get(key) ?? []), ...(removing.has(key) ? [removing.get(key)] : [])];
  try {
    const done: Promise<void> = (before.length ? Promise.all(before).then(send) : send())
      .catch(() => undefined)
      .then(() => {
        if (removing.get(key) === done) removing.delete(key);
      });
    removing.set(key, done);
  } catch {
    /* an older shell */
  }
}

/** Terminals closed while the session was ending, whose history stays unless the end is called off. */
const closedInEnd = new Map<string, HistoryHost>();

/** Terminal `key` was closed: its history goes. */
export function forgetHistory(h: HistoryHost, key: string): void {
  tracked.get(key)?.boundary?.dispose();
  tracked.delete(key);
  tick();
  if (!historyOn()) return;
  // a terminal whose program the session's end killed comes back with the rest: its history stays, unless that end
  // is called off and omher carries on without the row
  if (sessionEnding()) {
    closedInEnd.set(key, h);
    return;
  }
  remove(h, key);
}

onEndCleared(() => {
  const closed = [...closedInEnd];
  closedInEnd.clear();
  if (!historyOn()) return;
  // a terminal opened again under the same key meanwhile keeps its file
  for (const [key, h] of closed) if (!tracked.has(key)) remove(h, key);
});

/** omher started: the history of every terminal not in `keep` goes. */
export function pruneHistory(h: HistoryHost, keep: string[]): void {
  if (!historyOn()) return;
  try {
    void h.historyPrune(keep).catch(() => undefined);
  } catch {
    /* an older shell */
  }
}

const clearListeners = new Set<() => void>();
let retryClear: (() => void) | null = null;
export const historyClearStatus = () => (!clearFailed ? "ok" : clearing ? "retrying" : "failed");
export function onHistoryClearStatus(fn: () => void) {
  clearListeners.add(fn);
  return () => {
    clearListeners.delete(fn);
  };
}
export function retryHistoryClear() {
  if (clearFailed && !clearing && terminalStorageReady()) retryClear?.();
}

function clearHistory(h: HistoryHost, through?: number) {
  const request = async () => {
    await h.historyClear(through);
  };
  const clear = clearing ? clearing.then(request) : request();
  const pending = clear
    .then(
      () => {
        if (clearing !== pending) return;
        clearFailed = false;
        retryClear = null;
        if (through === undefined && historyOn()) onSince = Date.now();
      },
      () => {
        if (clearing !== pending) return;
        clearFailed = true;
        retryClear = () => clearHistory(h, through);
      },
    )
    .finally(() => {
      if (clearing === pending) {
        clearing = null;
        for (const fn of clearListeners) fn();
      }
    });
  clearing = pending;
  if (clearFailed) for (const fn of clearListeners) fn();
}

/** Settings turned history off: every kept file goes at once; turned on, the open terminals are saved from now. */
let wasOn: boolean | null = null;
export function watchHistorySetting(h: HistoryHost): void {
  if (wasOn !== null) return;
  const web = phonePage();
  let through = web ? (readTermSettings().historyThrough ?? 0) : 0;
  wasOn = historyOn();
  if (web && terminalStorageReady()) {
    onSince = through + 1;
    if (through) clearHistory(h, through);
    window.addEventListener("online", retryHistoryClear);
    window.addEventListener("omher-relay-restored", retryHistoryClear);
  }
  onTermSettings((s) => {
    if (!terminalStorageReady()) return;
    const changed = web && (s.historyThrough ?? 0) > through;
    if (s.keepHistory === wasOn && !changed) return;
    wasOn = s.keepHistory;
    epoch++;
    tick();
    if (changed || !s.keepHistory) {
      if (web) through = changed ? s.historyThrough! : Math.max(Date.now(), through + 1);
      clearHistory(h, web ? through : undefined);
    }
    if (s.keepHistory) {
      onSince = web ? through + 1 : Date.now();
      void loadSer();
      for (const tr of tracked.values()) {
        markPast(tr);
        tr.dirty = true;
      }
    }
  });
}
