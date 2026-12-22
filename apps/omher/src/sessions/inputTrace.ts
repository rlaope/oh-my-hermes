// The input trace (BOUNDARY rule 65): when a person says "my keys went to the wrong place" there is otherwise nothing to
// look at. Off unless the person turns it on in Settings › General; off again at every launch (it lives in this page's
// memory only, so a quit or a reload ends it) and by itself TRACE_MS after it was turned on, and the row says so.
//
// Every write to a terminal's program, a TERMINALS row's or a bottom-panel shell's, goes through `writePty` (the one
// place: inputTrace.test.ts lists every writer in the source and fails on one that bypasses it). While the trace is
// on, each write leaves one entry: when (to the second), the row's kind (`agent`, `shell`, `panel`), its program by omher's allow-list
// name (`shell` otherwise, `custom` for an agent the person added), who wrote (the person's key, a paste, the
// terminal's own report, a bot prompt's delivery, a card's answer, a restore line, a held-key replay, a dropped
// file's path), the byte count and the kind of the bytes (text, Enter, an arrow, Esc, a control key, a bracketed
// paste, another escape sequence). Never the bytes and never any text: a password is typed too. For the same reason
// a run of the person's plain-text keys in one row (nothing else between them) is one entry, `key 9B text×9`, with the
// first key's time: the trace shows how many keys a run had, never their timing or which keys. The last TRACE_MAX
// entries are kept, nothing is written to disk and nothing is sent; Copy trace puts them on the clipboard as plain
// lines, and Report a problem offers them, unticked.
//
// Off, the trace costs a keystroke one flag check: the writer's facts are a function `writePty` calls only while it is
// on. On, it never costs one: a trace that fails records nothing and the write goes on.
//
// Sizes and the line's shape follow kasaterm's input trace (2rami/kasaterm, MIT: a ring in memory, a local
// time-of-day, counts and kinds instead of text); its 4000 entries are cut to 500 here, since omher keeps writers,
// not every step of a key, and it is always on there and off by default here. kasaterm stamps milliseconds; seconds
// here, with typed runs merged, so a password's rhythm is not kept. Code written fresh.
import { REPORT_CLIS } from "../settings/report";

/** The entries kept: the newest ones. */
export const TRACE_MAX = 500;
/** How long the trace stays on after the person turned it on. */
export const TRACE_MS = 30 * 60_000;

/** Who wrote to the terminal. */
export type Writer = "key" | "paste" | "report" | "prompt" | "answer" | "restore" | "held" | "drop";
/** The row the terminal belongs to: a TERMINALS agent row, a TERMINALS Shell row, or a bottom-panel shell. */
export type RowKind = "agent" | "shell" | "panel";
export type TraceMeta = { row: RowKind; program: string; by: Writer };

type Entry = { at: number; row: RowKind; program: string; by: Writer; bytes: number; kind: string; keys: number };

export type TraceState = {
  on: boolean;
  /** When an on trace turns itself off. */
  until: number | null;
  /** It turned itself off after TRACE_MS (the row says so until the person turns it on again). */
  expired: boolean;
  /** How many entries are kept. */
  count: number;
};

let entries: Entry[] = [];
let state: TraceState = { on: false, until: null, expired: false, count: 0 };
let timer: ReturnType<typeof setTimeout> | null = null;
const subs = new Set<() => void>();

const set = (next: Partial<TraceState>) => {
  state = { ...state, ...next, count: entries.length };
  for (const f of subs) f();
};

export const traceState = (): TraceState => state;
export function onTrace(f: () => void): () => void {
  subs.add(f);
  return () => subs.delete(f);
}

/** Turn the trace on (for TRACE_MS from `now`) or off. Turning it on again starts a new trace. */
export function setTrace(on: boolean, now = Date.now()): void {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  if (!on) return set({ on: false, until: null, expired: false });
  entries = [];
  timer = setTimeout(() => expire(), TRACE_MS);
  set({ on: true, until: now + TRACE_MS, expired: false });
}

function expire(): void {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  set({ on: false, until: null, expired: true });
}

/** A program name as the trace names it: an allow-listed id, `shell`, or `custom` for anything else (an agent the
 *  person added has an id of their own choosing). */
export function traceProgram(agent: string | null | undefined): string {
  if (!agent || agent === "shell") return "shell";
  return REPORT_CLIS.find((c) => c === agent) ?? "custom";
}

/** An arrow key in either cursor mode, with or without modifiers (`ESC [ A`, `ESC O B`, `ESC [ 1 ; 5 C`). */
const ARROW = /^\x1b(?:\[(?:1;\d{1,2})?|O)[ABCD]/;
/** Any other CSI sequence, SS3 key or OSC string (a function key, Home, a focus or colour report). */
const SEQ = /^\x1b(?:\[[0-?]*[ -/]*[@-~]|O.|\][^\x07\x1b]*(?:\x07|\x1b\\)|[ -~])/;

/** The kinds of the bytes in `d`, in order, with repeats counted (`text`, `enter`, `arrow×3`, `esc`, `ctrl`,
 *  `paste`, `seq`), at most six, joined by `+`. Reads only which kind each part is; nothing of the text is kept. */
export function byteKinds(d: string): string {
  if (d.startsWith("\x1b[200~") && d.endsWith("\x1b[201~")) return "paste";
  const kinds: string[] = [];
  const add = (k: string) => kinds.push(k);
  let i = 0;
  while (i < d.length) {
    const rest = d.slice(i);
    const c = d.charCodeAt(i);
    if (c === 0x1b) {
      if (rest.startsWith("\x1b[200~")) {
        const end = rest.indexOf("\x1b[201~");
        add("paste");
        i += end < 0 ? rest.length : end + 6;
        continue;
      }
      const arrow = ARROW.exec(rest);
      if (arrow) {
        add("arrow");
        i += arrow[0].length;
        continue;
      }
      const seq = rest.length > 1 ? SEQ.exec(rest) : null;
      if (seq) {
        add("seq");
        i += seq[0].length;
        continue;
      }
      add("esc");
      i += 1;
      continue;
    }
    if (c === 0x0d || c === 0x0a) add("enter");
    else if (c < 0x20 || c === 0x7f) add("ctrl");
    else add("text");
    i += c >= 0xd800 && c <= 0xdbff ? 2 : 1;
  }
  const runs: [string, number][] = [];
  for (const k of kinds) {
    const last = runs[runs.length - 1];
    if (last && last[0] === k) last[1]++;
    else runs.push([k, 1]);
  }
  const words = runs.map(([k, n]) => (n > 1 && k !== "text" ? `${k}×${n}` : k));
  return words.length > 6 ? `${words.slice(0, 6).join("+")}+…` : words.join("+");
}

const enc = new TextEncoder();

/** Record one write, when the trace is on. Only the facts above are kept; `data` is measured and classified, never
 *  stored. A plain-text key right after a run of them in the same row and program joins that run. Nothing here may
 *  stop a write: any failure records nothing. */
export function record(meta: () => TraceMeta, data: string, now = Date.now()): void {
  if (!state.on) return;
  try {
    if (state.until !== null && now >= state.until) return expire();
    const m = meta();
    const program = traceProgram(m.program);
    const bytes = enc.encode(data).length;
    const kind = byteKinds(data);
    const last = entries[entries.length - 1];
    if (m.by === "key" && kind === "text" && last && last.by === "key" && last.kind === "text" && last.row === m.row && last.program === program) {
      last.bytes += bytes;
      last.keys += 1;
      return set({});
    }
    entries.push({ at: now, row: m.row, program, by: m.by, bytes, kind, keys: 1 });
    if (entries.length > TRACE_MAX) entries = entries.slice(entries.length - TRACE_MAX);
    set({});
  } catch {
    // the trace never costs a keystroke
  }
}

/** Pastes from Cmd/Ctrl+V, the Edit menu and the right-click menu reach xterm's onData from inside `fn` (paste-guard.ts):
 *  the write they cause is the person's paste, not a key. */
let pasting = 0;
export function asPaste(fn: () => void): void {
  pasting++;
  try {
    fn();
  } finally {
    pasting--;
  }
}
/** The person's own input from xterm's onData: a paste while `asPaste` runs, otherwise a key. */
export const keyOrPaste = (): Writer => (pasting > 0 ? "paste" : "key");

// xterm calls onData synchronously inside term.input. Only that write bypasses tracing and mock echo.
const ordinaryWrite: [] = [];
const guardedWrite: [true] = [true];
let shielded = false;
export function asSecretInput(send: () => void): void {
  const previous = shielded;
  shielded = true;
  try {
    send();
  } finally {
    shielded = previous;
  }
}

/** The one way to write to a terminal's program: records the write (only while the trace is on: `meta` is called
 *  then and only then), then writes. A phone card claims the current output like a shielded key, but still records its kind. */
export function writePty<I>(io: { write(id: I, data: string, shield?: boolean): Promise<void> }, id: I, data: string, meta: () => TraceMeta, claimOutput = false): Promise<void> {
  if (state.on && !shielded) record(meta, data);
  return io.write(id, data, ...(shielded || claimOutput ? guardedWrite : ordinaryWrite));
}

const two = (n: number) => String(n).padStart(2, "0");
/** The trace as plain lines, oldest first: `HH:MM:SS <row> <program> <who> <bytes>B <kinds>`, a run of typed keys as
 *  `text×<keys>`. */
export function traceLines(): string[] {
  return entries.map((e) => {
    const d = new Date(e.at);
    const kind = e.keys > 1 ? `${e.kind}×${e.keys}` : e.kind;
    return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())} ${e.row} ${e.program} ${e.by} ${e.bytes}B ${kind}`;
  });
}

/** Tests only: forget everything. */
export function resetTraceForTest(): void {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  entries = [];
  state = { on: false, until: null, expired: false, count: 0 };
}
