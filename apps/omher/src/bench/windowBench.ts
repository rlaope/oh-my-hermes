// omher-window-bench: the many-terminals bench run by the page itself, so it measures the real app window (WKWebView
// on macOS) on real PTYs. Dev builds only: main.tsx loads it when `import.meta.env.DEV` and VITE_OMHER_BENCH are both
// set (e.g. `VITE_OMHER_BENCH=n=20,mb=2,secs=8,park=1,hold=5000,dir=/tmp/x`); a release build drops the import and
// this file with it. bench/many/window.mjs starts the dev server with that env, launches the debug app with an
// isolated HOME and samples the processes; this side only drives the scenario and says which phase it is in.
//
// Phases, in order (each one POSTed to the dev server's `/__omher_bench`, which window.mjs serves, and logged with
// console.info): ready, open-start, opened, fill-start, filled, bg-start, bg-end, then control or one or more park / restore cycles, done. After
// ready, opened, filled and bg-end the page waits `hold` ms (after parking, `observe` ms), so the outer script has a quiet
// window to sample. Nothing is saved to disk and no Tauri command is used.
import type { Terminal } from "@xterm/xterm";
import { live } from "../sessions/term/engine";
import { getSessions } from "../sessions/sessions";

type Opts = { n: number; mb: number; secs: number; park: boolean; hold: number; observe: number; cycles: number; dir: string };

export function parseBench(spec: string): Opts {
  const kv = new Map(spec.split(",").map((p) => p.split("=").map((s) => s.trim()) as [string, string]));
  const num = (k: string, d: number) => (Number.isFinite(Number(kv.get(k))) && kv.get(k) !== undefined ? Number(kv.get(k)) : d);
  const hold = num("hold", 5000);
  return {
    n: num("n", 20), mb: num("mb", 2), secs: num("secs", 8), park: kv.get("park") === "1",
    hold, observe: num("observe", hold), cycles: num("cycles", 1), dir: kv.get("dir") || "/tmp",
  };
}

type Park = { set(l: Record<string, number>): void; parked(): number; restoring(term: Terminal): boolean; held(): Terminal[]; snapshotBytes(): number };
type Dev = { __omherTerms?: Set<Terminal>; __omherPark?: Park };
const dev = () => window as unknown as Dev;
const terms = (): Terminal[] => [...(dev().__omherTerms ?? [])];
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function mark(phase: string, data: Record<string, unknown> = {}): Promise<void> {
  const body = JSON.stringify({ phase, t: Date.now(), ...data });
  console.info("omher-window-bench", body);
  await fetch("/__omher_bench", { method: "POST", body }).catch(() => undefined);
}

/** The last rows of a terminal's screen hold `text` (read from xterm's buffer; hidden terminals keep theirs). */
function shows(t: Terminal, text: string): boolean {
  const b = t.buffer.active;
  for (let i = Math.max(0, b.length - 80); i < b.length; i++) if (b.getLine(i)?.translateToString(true).includes(text)) return true;
  return false;
}

/** MB of the typed arrays xterm keeps per buffer line (outside the JS heap's count), as bench.mjs adds them up. */
function bufMB(list: Terminal[]): number {
  let bytes = 0;
  for (const t of list) {
    const core = (t as unknown as { _core?: { buffers?: { normal: Lines; alt: Lines } } })._core;
    for (const b of core?.buffers ? [core.buffers.normal, core.buffers.alt] : []) for (let i = 0; i < b.lines.length; i++) bytes += b.lines.get(i)?._data?.byteLength ?? 0;
  }
  return Math.round((bytes / 1048576) * 10) / 10;
}
type Lines = { lines: { length: number; get(i: number): { _data?: Uint8Array | Uint32Array } | undefined } };

/** Selection redraws that reached a hidden terminal's renderer (the hidden-terminal fix keeps this at 0). */
function countSelHidden(list: Terminal[]): { n: number; off: () => void } {
  const c = { n: 0, off: () => undefined as void, on: true };
  for (const t of list) {
    const r = (t as unknown as { _core?: { _renderService?: { _renderer?: { value?: { handleSelectionChanged: (...a: unknown[]) => unknown } } } } })._core?._renderService?._renderer?.value;
    if (!r) continue;
    const orig = r.handleSelectionChanged;
    r.handleSelectionChanged = (...a: unknown[]) => {
      if (c.on && !t.element?.isConnected) c.n++;
      return orig.apply(r, a);
    };
  }
  c.off = () => void (c.on = false);
  return c;
}

/** Types a line into a terminal as keys (xterm's own input path, so it reaches the shell like the person's keys). */
const typeLine = (t: Terminal, line: string) => t.input(`${line}\r`, true);

const fillLine = (lines: number) =>
  `perl -e '$s="agent tool result file path diff patch status build test pass " x 2; for $i (1..${lines}) { printf "\\e[32m%d\\e[0m %s\\n", $i, substr($s,0,110) } print "BENCH", "_FILLED\\n"'`;
const spinLine = (secs: number) =>
  `perl -e '$|=1; @c=split //, ".oOo"; for $n (1..${secs * 10}) { print "\\r\\n  Read src/file-$n.ts (120 lines)\\r\\n" if $n%5==0; printf "\\e[2K\\r\\e[33m%s\\e[0m Working... (%ds, %d tokens, esc to interrupt)", $c[$n%4], $n/10, $n*37; select(undef,undef,undef,0.1) } print "\\r\\n"'`;

export async function runBench(o: Opts): Promise<void> {
  const s = getSessions();
  const p = dev().__omherPark;
  if (!p) return mark("error", { error: "park instrumentation unavailable" });
  // Keep both arms live during setup, even when it takes longer than the production timeout.
  const disable = () => p.set({ hiddenMs: Infinity, idleMs: Infinity });
  disable();
  for (let k = 0; k < 600 && !document.querySelector('[data-testid^="bot-"]'); k++) await sleep(100);
  await mark("ready", { opts: o, ua: navigator.userAgent });
  await sleep(o.hold);

  await mark("open-start");
  const list: Terminal[] = [];
  const ids: string[] = [];
  for (let i = 0; i < o.n; i++) {
    const before = new Set(terms());
    const id = s.startTerminal("shell", o.dir);
    if (!id) return mark("error", { error: `startTerminal returned null at ${i}` });
    ids.push(id);
    let t: Terminal | undefined;
    for (let k = 0; k < 300 && !(s.ptyOf(id) !== null && (t = terms().find((x) => !before.has(x)))); k++) await sleep(50);
    if (!t || s.ptyOf(id) === null) return mark("error", { error: `terminal ${i} got no pty or xterm` });
    // its shell's first prompt
    for (let k = 0; k < 100 && !t.buffer.active.getLine(t.buffer.active.cursorY + t.buffer.active.baseY)?.translateToString(true).trim(); k++) await sleep(50);
    list.push(t);
  }
  await mark("opened", { terms: list.length });
  await sleep(o.hold);

  await mark("fill-start");
  const lines = Math.ceil((o.mb * 1048576) / 120);
  for (const t of list) typeLine(t, fillLine(lines));
  const t0 = performance.now();
  while (performance.now() - t0 < 300_000 && !list.every((t) => shows(t, "BENCH_FILLED"))) await sleep(250);
  if (!list.every((t) => shows(t, "BENCH_FILLED"))) return mark("error", { error: "incomplete terminal fill" });
  await mark("filled", { fillMs: Math.round(performance.now() - t0), done: list.filter((t) => shows(t, "BENCH_FILLED")).length, bufMB: bufMB(terms()) });
  await sleep(o.hold);

  // the last one is on the page and idle; the other n-1 are hidden and print a status line every 100 ms
  let updates = 0;
  const unsub = s.subscribe(() => updates++);
  const sel = countSelHidden(list.slice(0, -1));
  await mark("bg-start");
  for (const t of list.slice(0, -1)) typeLine(t, spinLine(o.secs));
  await sleep(o.secs * 1000 + 500);
  unsub();
  sel.off();
  await mark("bg-end", { updates, selHidden: sel.n });
  await sleep(o.hold);
  if (!o.park) {
    disable();
    await mark("control");
    await sleep(o.cycles * o.observe);
    if (p.parked()) return mark("error", { error: "control terminal was parked" });
    return mark("done", { ids: ids.length });
  }

  await mark("park-start");
  for (let cycle = 1; cycle <= o.cycles; cycle++) {
    const t1 = performance.now();
    p.set({ hiddenMs: 1000, idleMs: 1000, sweepMs: 250 });
    // A background WebKit window may throttle the timer between successive parks.
    const budget = Math.max(60_000, o.n * 3000);
    while (performance.now() - t1 < budget && p.parked() < o.n - 1) await sleep(100);
    if (p.parked() !== o.n - 1) return mark("error", { error: `parked ${p.parked()} of ${o.n - 1} hidden terminals in cycle ${cycle}` });
    const snapMB = Math.round((p.snapshotBytes() / 1048576) * 10) / 10;
    await mark(cycle === 1 ? "parked" : `parked-${cycle}`, {
      parked: p.parked(), parkMs: Math.round(performance.now() - t1), bufParkMB: bufMB([...terms(), ...p.held()]), snapMB,
    });
    await sleep(o.observe);
    if (cycle === o.cycles) break;

    disable();
    await mark(`restore-${cycle}`);
    const started = performance.now();
    for (let i = 0; i < list.length - 1; i++) {
      const term = live(list[i]);
      list[i] = term;
      // Background WebKit timers can delay parsing. Only judge the marker after xterm's final callback.
      const deadline = performance.now() + 60_000;
      while (p.restoring(term)) {
        if (performance.now() >= deadline) return mark("error", { error: `terminal ${i} restore timed out in cycle ${cycle}` });
        await sleep(16);
      }
      if (!shows(term, "BENCH_FILLED")) return mark("error", { error: `terminal ${i} missing fill marker after restore in cycle ${cycle}` });
    }
    await mark(`restored-${cycle}`, { restoreMs: Math.round(performance.now() - started) });
  }
  await mark("done", { ids: ids.length });
}

/** First load: the page's own settings for a bench (onboarded, the mock bots, nothing to restore), then once again. */
export function startBench(spec: string): void {
  const KEY = "omher.bench.started";
  if (!sessionStorage.getItem(KEY)) {
    localStorage.setItem("omher.onboarded", "1");
    localStorage.setItem("omher.roster", JSON.stringify(["kami", "friren", "default", "omh-tui"]));
    for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume"]) localStorage.removeItem(k);
    sessionStorage.setItem(KEY, "1");
    location.reload();
    return;
  }
  void runBench(parseBench(spec)).catch((e) => mark("error", { error: String(e) }));
}
