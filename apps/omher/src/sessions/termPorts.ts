// The TCP ports the programs of a TERMINALS row listen on (BOUNDARY rule 61): a dev server's `:3000` as a small chip
// on the row's second line, opened in the browser on a click, and stopped from the row's menu after a confirm.
// Ideas from 2rami/kasaterm (MIT), code written fresh.
//
// The shell does the reading (src-tauri/src/ports.rs): it walks each asked terminal's process tree, runs the system's
// own listing tool only when those processes changed (and 2 s and 10 s after that), and hands back per row only each
// port, whether other computers can reach it and the program's name. This side decides when to ask: every
// PORTS_POLL_MS while Settings › Terminal › Listening ports is on, at least one row is drawn in the sidebar and
// omher's window is in front, with the pty ids of the drawn rows that run and nothing else; never a second ask while
// one is out (for up to PORTS_ASK_TIMEOUT_MS); nothing while the session ends (app/sessionEnd.ts). With the setting
// off every row's ports are forgotten and the shell is never asked.
import { useEffect, useSyncExternalStore } from "react";
import { sessionEnding } from "../app/sessionEnd";

/** One port of a row, as the shell gives it. */
export interface TermPort {
  port: number;
  /** other computers can reach it (bound to all interfaces or an address that is not loopback) */
  wide: boolean;
  /** the base name of the program that holds it */
  name: string;
}

/** What came of a stop: the program was asked to end, or no program of that row holds that port under that name now
 *  and nothing was sent. */
export type PortStop = "stopped" | "gone";

export const PORTS_POLL_MS = 2_000;
/** An ask not answered by then no longer holds the next one back. */
export const PORTS_ASK_TIMEOUT_MS = 8_000;
/** Chips a row shows; the rest are "+N" and in its menu (two keep the CLI's name readable at the sidebar's default
 *  width). */
export const CHIPS_MAX = 2;
const NAME_MAX = 64;
/** The dynamic port range's first port (ports.rs `EPHEMERAL_MIN`): a loopback-only port at or above it is a program's
 *  inner port (an agent CLI's callback, `:61138`), never a chip. One other computers can reach still is. */
export const EPHEMERAL_MIN = 49_152;

/** The one address a chip opens: the port on this computer, in the system browser (rule 22's link opener). */
export const portUrl = (port: number): string => `http://localhost:${port}`;

/** The ports the shell sent for a row, each kept only with its shape (a port 1-65535, a name of at most 64
 *  characters with no control character), one per port, by port; a loopback-only port in the dynamic range is left
 *  out (the shell leaves it out too). */
export function cleanPorts(v: unknown): TermPort[] {
  if (!Array.isArray(v)) return [];
  const out: TermPort[] = [];
  for (const p of v as unknown[]) {
    if (!p || typeof p !== "object") continue;
    const { port, wide, name } = p as Record<string, unknown>;
    if (typeof port !== "number" || !Number.isInteger(port) || port < 1 || port > 65_535) continue;
    // eslint-disable-next-line no-control-regex
    if (typeof name !== "string" || !name || name.length > NAME_MAX || /[\u0000-\u001f\u007f-\u009f]/.test(name)) continue;
    const prev = out.find((o) => o.port === port);
    if (prev) {
      prev.wide ||= wide === true;
      continue;
    }
    out.push({ port, wide: wide === true, name });
  }
  return out.filter((p) => p.wide || p.port < EPHEMERAL_MIN).sort((a, b) => a.port - b.port);
}

/** The chips a row shows (the first CHIPS_MAX by port) and how many more it has. */
export function chipsOf(ports: readonly TermPort[], max = CHIPS_MAX): { shown: TermPort[]; more: number } {
  return { shown: ports.slice(0, max), more: Math.max(0, ports.length - max) };
}

// ---- the store --------------------------------------------------------------------------------------------------

const NONE: TermPort[] = [];
const byRow = new Map<string, TermPort[]>();
const subs = new Set<() => void>();
const keyOf = (ps: readonly TermPort[]) => ps.map((p) => `${p.port}:${p.wide ? 1 : 0}:${p.name}`).join(",");

/** Row `id`'s ports now. */
export const portsOf = (id: string): TermPort[] => byRow.get(id) ?? NONE;

/** Set (or with none, forget) row `id`'s ports; readers hear only of a change. */
export function setPorts(id: string, ports: TermPort[] | null): void {
  const next = ports?.length ? ports : null;
  if (keyOf(byRow.get(id) ?? NONE) === keyOf(next ?? NONE)) return;
  if (next) byRow.set(id, next);
  else byRow.delete(id);
  for (const fn of [...subs]) fn();
}

/** Forget every row's ports (the setting went off; tests). */
export function clearPorts(): void {
  for (const id of [...byRow.keys()]) setPorts(id, null);
}

function subscribe(fn: () => void) {
  subs.add(fn);
  return () => subs.delete(fn);
}

/** Row `id`'s ports: its own re-render only when they change. */
export function useTermPorts(id: string): TermPort[] {
  const get = () => portsOf(id);
  return useSyncExternalStore(subscribe, get, get);
}

// ---- the rows drawn now -----------------------------------------------------------------------------------------

const drawn = new Map<string, number>();
let onFirstDrawn: (() => void) | null = null;

/** The rows the sidebar draws now (each counted once however many times it is drawn). */
export const drawnRows = (): string[] => [...drawn.keys()];

/** Row `id` is drawn while this is mounted and `on` (it runs): only drawn rows are asked about. `start` runs once,
 *  at the first row drawn (it starts the poll). */
export function useDrawnRow(id: string, on: boolean, start?: () => void): void {
  useEffect(() => {
    if (!on) return;
    if (start && !onFirstDrawn) {
      onFirstDrawn = start;
      start();
    }
    drawn.set(id, (drawn.get(id) ?? 0) + 1);
    return () => {
      const n = (drawn.get(id) ?? 1) - 1;
      if (n > 0) drawn.set(id, n);
      else drawn.delete(id);
    };
  }, [id, on, start]);
}

// ---- the poll ---------------------------------------------------------------------------------------------------

export interface PortsDeps {
  /** Settings › Terminal › Listening ports */
  on(): boolean;
  /** omher's window is shown and focused */
  inFront(): boolean;
  /** the drawn rows that run, with their pty */
  rows(): { id: string; pty: number }[];
  /** the shell's read (absent in an older shell or the mock without it) */
  ask?(ptys: number[]): Promise<{ pty: number; ports: unknown }[]>;
}

/** Start the poll: a tick every `every` ms asks the shell about the drawn rows that run, when the setting is on and
 *  the window is in front, and sets each row's ports from the answer (a row the answer leaves out has none). A row no
 *  longer drawn or running is forgotten. Returns what stops it. */
export function startPortsPoll(d: PortsDeps, every = PORTS_POLL_MS): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  /** the ask out now, and since when */
  let out: { at: number; p: Promise<{ pty: number; ports: unknown }[] | null> } | null = null;
  const tick = async () => {
    timer = null;
    try {
      if (sessionEnding()) return;
      if (!d.on()) {
        clearPorts();
        return;
      }
      const rows = d.rows();
      const ids = new Set(rows.map((r) => r.id));
      for (const id of [...byRow.keys()]) if (!ids.has(id)) setPorts(id, null);
      if (!rows.length || !d.ask || !d.inFront()) return;
      const t0 = Date.now();
      if (out && t0 - out.at < PORTS_ASK_TIMEOUT_MS) return;
      const mine = { at: t0, p: d.ask(rows.map((r) => r.pty)).catch(() => null) };
      out = mine;
      void mine.p.finally(() => {
        if (out === mine) out = null;
      });
      // a tick waits at most PORTS_ASK_TIMEOUT_MS; the ask stays out (and holds the next one back) until it ends
      let wait: ReturnType<typeof setTimeout> | undefined;
      const got = await Promise.race([mine.p, new Promise<null>((res) => (wait = setTimeout(() => res(null), PORTS_ASK_TIMEOUT_MS)))]);
      // an answer in time takes its timer with it: no 8 s timer is left behind each tick
      clearTimeout(wait);
      if (stopped || !got || !d.on()) return;
      // the rows as they are now: one that ended or left while the ask was out is not set again
      const now = new Map(d.rows().map((r) => [r.id, r.pty] as const));
      for (const r of rows) {
        if (now.get(r.id) !== r.pty) continue;
        const f = got.find((x) => x?.pty === r.pty);
        setPorts(r.id, cleanPorts(f?.ports));
      }
    } finally {
      if (!stopped) timer = setTimeout(() => void tick(), every);
    }
  };
  timer = setTimeout(() => void tick(), 0);
  return () => {
    stopped = true;
    if (timer !== null) clearTimeout(timer);
  };
}
