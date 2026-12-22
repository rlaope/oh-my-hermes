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
import type { Terminal } from "@xterm/xterm";
import { onEndCleared, onEndSave, sessionEnding } from "../../app/sessionEnd";
import { locale, t } from "../../i18n";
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
  historyRead(key: string): Promise<{ text: string; at: number } | null>;
  historyRemove(key: string): Promise<void>;
  historyPrune(keep: string[]): Promise<void>;
  historyClear(): Promise<void>;
}

export const historyOn = (): boolean => readTermSettings().keepHistory;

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
export function serializeTail(term: Terminal, S: Serialize): string {
  const ser = new S();
  term.loadAddon(ser);
  try {
    const n = term.buffer.normal.length;
    const text = ser.serialize({ range: { start: Math.max(0, n - HISTORY_LINES), end: n - 1 }, excludeModes: true, excludeAltBuffer: true });
    return trimTail(text);
  } finally {
    ser.dispose();
  }
}

interface Tracked {
  /** the terminal now, or null while it cannot be read (parked, gone) */
  term: () => Terminal | null;
  dirty: boolean;
}

const tracked = new Map<string, Tracked>();
let host: HistoryHost | null = null;
/** When history was last turned on in this page (its load, or the switch): every save carries it. */
let onSince = Date.now();
let timer: ReturnType<typeof setInterval> | null = null;

/** Each terminal's saves the shell has not answered yet. */
const saving = new Map<string, Set<Promise<void>>>();
/** Each closed terminal's removal the shell has not answered yet. The shell runs saves and removals in any order, so a
 *  removal is asked for once the saves sent before it are done, and a terminal opened again under the same key is
 *  saved and read once that removal is. */
const removing = new Map<string, Promise<void>>();

/** Save terminal `key` if it changed; settles when the shell has it. */
function save(key: string, tr: Tracked): Promise<void> {
  if (!tr.dirty || !Ser || !host) return Promise.resolve();
  const term = tr.term();
  if (!term) return Promise.resolve();
  let text: string;
  try {
    text = serializeTail(term, Ser);
  } catch {
    return Promise.resolve();
  }
  tr.dirty = false;
  const [h, since] = [host, onSince];
  const send = () => h.historySave(key, text, since);
  const sent = saving.get(key) ?? new Set();
  saving.set(key, sent);
  try {
    const done: Promise<void> = (removing.get(key)?.then(send) ?? send())
      .catch(() => {
        tr.dirty = true;
      })
      .then(() => {
        sent.delete(done);
        if (!sent.size && saving.get(key) === sent) saving.delete(key);
      });
    sent.add(done);
    return done;
  } catch {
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
export async function flushHistoryNow(): Promise<void> {
  if (!historyOn()) return;
  if (!Ser) await loadSer();
  await Promise.all([...tracked].map(([key, tr]) => save(key, tr)));
}
onEndSave(flushHistoryNow);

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
      if (tracked.get(key) === tr) tracked.delete(key);
      tick();
    },
    /** save now if it changed (the terminal is about to be parked) */
    flush: () => {
      if (historyOn() && !sessionEnding()) void save(key, tr);
    },
  };
}

/** What terminal `key` showed before the restart, ready to write into its new terminal (dimmed, then the divider);
 *  "" when nothing was kept or history is off. */
export async function restoredText(h: HistoryHost, key: string): Promise<string> {
  if (!historyOn()) return "";
  try {
    if (removing.has(key)) await removing.get(key);
    const got = await h.historyRead(key);
    return got && got.text.trim() ? dimmed(got.text) + divider(got.at) : "";
  } catch {
    return "";
  }
}

function remove(h: HistoryHost, key: string): void {
  const send = () => h.historyRemove(key);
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

/** Settings turned history off: every kept file goes at once; turned on, the open terminals are saved from now. */
let wasOn: boolean | null = null;
export function watchHistorySetting(h: HistoryHost): void {
  if (wasOn !== null) return;
  wasOn = historyOn();
  onTermSettings((s) => {
    if (s.keepHistory === wasOn) return;
    wasOn = s.keepHistory;
    tick();
    if (s.keepHistory) {
      onSince = Date.now();
      void loadSer();
      for (const tr of tracked.values()) tr.dirty = true;
      return;
    }
    try {
      void h.historyClear().catch(() => undefined);
    } catch {
      /* an older shell */
    }
  });
}
