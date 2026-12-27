// The xterm side of the bottom terminal panel: one terminal per pane (a tab holds up to four), kept for the page's life
// so a hidden panel (or a tab in the back) keeps its scrollback while its shell runs on. Built from the SESSIONS
// terminal engine (src/sessions/term: look, Orca themes, renderer, find, links, clipboard settings), imported, not
// copied. As a TERMINALS terminal does, a pane rings (bell, OSC 9 message, OSC 777 notify: the tab's dot, no text
// kept), takes a dropped file (saved, its path typed), and closes when its shell ends.
import type { ITerminalInitOnlyOptions, ITerminalOptions, Terminal } from "@xterm/xterm";
import type { FitAddon } from "@xterm/addon-fit";
import { afterOpen, bracketedPaste, CELLS_EVENT, feed, isParked, live, onVisible, type Remake } from "../sessions/term/engine";
import { TERM_INPUT_EVENT } from "../sessions/term/paste-guard";
import { onCwd, onPrompt } from "../sessions/term/engine-marks";
import { setTermAgent } from "../sessions/term/engine-input";
import { setTermPlace } from "../sessions/term/engine-file-links";
import { onBackdrop } from "../sessions/term/backdrop";
import { applyLook, termOptions } from "../sessions/term/look";
import { termFontsReady } from "../sessions/term/fonts";
import { onTermSettings, readTermSettings } from "../sessions/term/settings";
import { onThemeFiles } from "../sessions/term/theme-files";
import { termLook, termTheme } from "../sessions/term/themes";
import { t } from "../i18n";
import { whenDriveBack } from "./drive";
import { getShellHost } from "./host";
import { GH_LOGIN_ENDED, closePane, ringPane, setPaneCwd, setPaneFg, setPaneSaid } from "./state";
import { onSessionFg } from "../sessions/fg";
import { getHost } from "../sessions/host";
import { ranElsewhere } from "../sessions/folders";
import { pathsTyped, shellQuote } from "../sessions/attach";
import { termEnd } from "../sessions/agents";
import { keyOrPaste, writePty, type Writer } from "../sessions/inputTrace";
import { passiveReport } from "../sessions/termDeliver";
import { forgetHistory, restoredText, trackHistory } from "../sessions/term/history";
import { panelSizeSender } from "./resizeHold";

/** Program Resume's line is typed once the shell is ready, as a TERMINALS Shell row's (sessions.ts): its output
 *  stopped this long, or this long after a prompt mark (OSC 133 `A`) with nothing printed since. */
const RESTORE_QUIET_MS = 3_000;
const PROMPT_SETTLE_MS = 1_000;
const utf8 = new TextEncoder();
/** The input trace's facts about a bottom-panel shell's write (sessions/inputTrace.ts), read only while it is on. */
const panelTrace = (by: Writer | (() => Writer)) => () => ({ row: "panel" as const, program: "shell", by: typeof by === "function" ? by() : by });

type Xterm = [typeof import("@xterm/xterm"), typeof import("@xterm/addon-fit")];
let load: Promise<Xterm> | null = null;
const loadXterm = () =>
  (load ??= Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit"), import("@xterm/xterm/css/xterm.css"), termFontsReady()]).then(([x, f]) => [x, f] as Xterm));

interface PanelTerm {
  /** the terminal now: reading it makes a parked one again (sessions/term/park.ts) */
  readonly term: Terminal;
  /** the xterm it has, parked or not */
  raw: Terminal;
  fit: FitAddon;
  /** makes it again after it was parked */
  remake: Remake;
  el: HTMLDivElement;
  /** the shell's session id, once started */
  id: number | null;
  /** output drawn before the id came back, acknowledged once it does */
  owed: number;
  ended: boolean;
  /** the person pressed a key or pasted in it once its shell ran, not the terminal's own replies to the shell's
   *  queries (a shell that ends after that closes its pane) */
  typed: boolean;
  /** files dropped on it were saved (removed with the pane) */
  saved: boolean;
  /** its size to its shell: after a resize drag ends, or once a resize has settled (resizeHold.ts) */
  size: ReturnType<typeof panelSizeSender>;
  undo: () => void;
  /** the CLI in its shell's foreground (`session-fg`), null while the shell itself is in front */
  fg: string | null;
  /** stops following the shell's foreground CLI */
  fgOff?: () => void;
  /** stops following the folder its shell reports */
  cwdOff?: () => void;
  /** the folder its shell last reported, else the one it started in (file links, rule 60) */
  cwd?: string;
  /** its history keeping (term/history.ts), once its shell started */
  hist?: { touch: () => void; stop: () => void };
  /** whether saved scrollback has already been fed into this pane */
  historyLoaded?: boolean;
  /** waits to type Program Resume's line: hears each output of the shell */
  waiting?: () => void;
  /** retries starting the pane after an unmounted drive is mounted */
  retryDrive?: () => void;
  /** remote-web local channel index when connected through phone.js */
  localChannel?: number;
}

const terms = new Map<number, PanelTerm>();

export function paneForChannel(id: number, channel: number): number | undefined {
  for (const [key, pane] of terms) {
    if (pane.id === id && pane.localChannel === channel) return key;
  }
}
let look: "dark" | "light" = "dark";

function refit(p: PanelTerm): void {
  if (!p.el.isConnected || p.el.clientWidth === 0 || p.el.clientHeight === 0) return;
  try {
    p.fit.fit();
  } catch {
    /* not measurable yet */
  }
}

function create([{ Terminal }, { FitAddon }]: Xterm, key: number, want: string | null): PanelTerm {
  const settings = termLook(look, readTermSettings());
  const theme = termTheme(look, settings);
  const el = document.createElement("div");
  el.className = "term-host";
  const make = (opts: ITerminalOptions & ITerminalInitOnlyOptions) => {
    const term = new Terminal(opts);
    const fit = new FitAddon();
    term.loadAddon(fit);
    return { term, fit };
  };
  const first = make(termOptions(theme, settings));
  const host = getShellHost();
  const wire = (term: Terminal) => {
    term.onData((d) => {
      if (p.retryDrive && (d === "\r" || d === "\n")) {
        const retry = p.retryDrive;
        p.retryDrive = undefined;
        retry();
        return;
      }
      if (p.id === null || p.ended) return;
      void writePty(host, p.id, d, panelTrace(() => (passiveReport(d) ? "report" : keyOrPaste()))).catch(() => undefined);
    });
    term.onResize(({ cols, rows }) => p.size.resized(cols, rows));
    // The bell, and the notification escapes agents send instead (OSC 9 with a message, not a `9;<n>` report such as
    // the 9;4 progress bar; OSC 777 `notify`), ring as a TERMINALS terminal's do (sessions.ts): the tab's dot. Their
    // text is never shown or kept.
    const ring = () => {
      if (!p.ended) ringPane(key);
    };
    term.onBell(ring);
    term.parser.registerOscHandler(9, (d) => {
      if (!/^\d+(;|$)/.test(d)) ring();
      return false; // not consumed: another handler may want the escape
    });
    term.parser.registerOscHandler(777, (d) => {
      if (d.startsWith("notify;")) ring();
      return false;
    });
  };
  const p: PanelTerm = {
    get term() {
      return live(this.raw);
    },
    raw: first.term,
    fit: first.fit,
    // a parked terminal made again: the same options and handlers, at the size it had, where it was
    remake: ({ cols, rows }) => {
      const s = termLook(look, readTermSettings());
      const th = termTheme(look, s);
      const next = make({ ...termOptions(th, s), cols, rows });
      p.raw = next.term;
      p.fit = next.fit;
      wire(next.term);
      next.term.open(p.el);
      p.undo = afterOpen(next.term, p.el, s, p.remake);
      applyLook(next.term, th, s);
      return next.term;
    },
    el,
    id: null,
    owed: 0,
    ended: false,
    typed: false,
    saved: false,
    fg: null,
    size: panelSizeSender((cols, rows) => {
      if (p.id !== null && !p.ended) void host.resize(p.id, cols, rows).catch(() => undefined);
    }),
    undo: () => undefined,
  };
  terms.set(key, p);
  // Shift+Enter makes a new line in the agent in front (engine-input.ts shiftEnterBytes)
  setTermAgent(el, () => (p.ended ? null : p.fg));
  // file paths in its output (rule 60)
  setTermPlace(el, () => (p.ended || p.id === null ? null : { pty: p.id, cwd: p.cwd ?? null }));
  wire(first.term);
  // the person's own keys or paste (engine-input.ts, engine-ime.ts, paste-guard.ts)
  el.addEventListener(TERM_INPUT_EVENT, () => {
    if (p.id !== null && !p.ended) p.typed = true;
  });
  // the folder its shell reports (OSC 7) names the pane, and so the tab while it is the focused one; the element
  // outlives a parked terminal made again
  p.cwdOff = onCwd(el, (path) => {
    p.cwd = path;
    setPaneSaid(key, path);
  });
  return p;
}

/** The history key of pane `key`. */
const histKey = (key: number) => `panel-${key}`;
const isDriveNotMounted = (e: unknown): boolean => /^drive not mounted: /.test(e instanceof Error ? e.message : String(e));

async function start(key: number, p: PanelTerm, want: string | null, restored: boolean, gh?: { host: string | null }): Promise<void> {
  const host = getShellHost();
  // a tab put back after a restart shows what it showed before first, dimmed, under a divider
  if (restored && !p.historyLoaded) {
    p.historyLoaded = true;
    const back = await restoredText(getHost(), histKey(key));
    if (terms.get(key) !== p) return;
    if (back) feed(p.term, back);
  }
  // Program Resume (Settings › Terminal, on by default): the pane's shell may let its program ask to be started again,
  // kept under the pane's own key (the id it comes back under after a restart); a pane put back brings that program
  // back once as its shell starts, as a resumed TERMINALS Shell row does. A gh sign-in tab is never told it may ask.
  const prog = readTermSettings().programResume ? restored : undefined;
  const { cols, rows } = p.term;
  const begin = (onData: (d: Uint8Array | string) => void, onExit: (code: number | null) => void) =>
    gh ? host.startGhLogin(gh.host, cols, rows, onData, onExit) : host.start(want, cols, rows, onData, onExit, undefined, undefined, prog, prog === undefined ? undefined : histKey(key));
  void begin(
      (d) => {
        if (terms.get(key) !== p) return;
        // acknowledged once drawn, in order: the shell reads no further ahead of the page than its credit
        const bytes = typeof d === "string" ? utf8.encode(d).length : d.byteLength;
        feed(p.term, d, () => {
          if (p.id === null) p.owed += bytes;
          else host.ack(p.id, bytes);
        });
        p.hist?.touch();
        p.waiting?.();
      },
      (code) => {
        if (terms.get(key) !== p) return;
        p.ended = true;
        p.fg = null;
        setPaneFg(key, null);
        if (gh && typeof window !== "undefined") window.dispatchEvent(new CustomEvent(GH_LOGIN_ENDED));
        // as a TERMINALS shell: one that ends (exit, Ctrl+D, any code once the person typed) closes its pane and the
        // pane beside it takes the room; one that ended with an error before any typing stays, saying so
        if (termEnd({ ofChat: false, shell: true, keyed: p.typed, code }) === "close") closePane(key);
        else feed(p.term, `\r\n\x1b[2m[${code ? t("termpanel.endedCode", { code }) : t("termpanel.ended")}]\x1b[0m\r\n`);
      },
    )
    .then(
      (started) => {
        if (terms.get(key) !== p) {
          // the tab closed while the shell started
          void host.close(started.id).catch(() => undefined);
          return;
        }
        p.ended = false;
        p.retryDrive = undefined;
        p.id = started.id;
        p.hist ??= trackHistory(getHost(), histKey(key), () => (terms.get(key) === p && !isParked(p.raw) ? p.term : null));
        p.size.started(cols, rows);
        // the tab's mark follows the CLI in the shell's foreground
        p.fgOff = onSessionFg(started.id, (agent) => {
          p.fg = agent;
          setPaneFg(key, agent);
        });
        if (p.owed) host.ack(p.id, p.owed);
        p.owed = 0;
        const at = want ? ranElsewhere(want, started.cwd) : null;
        setPaneCwd(key, started.cwd);
        p.cwd ??= started.cwd;
        if (!at && started.resumeLine) typeResume(key, p, started.id, started.resumeLine);
      },
      (e) => {
        if (terms.get(key) !== p) return;
        p.ended = true;
        if (!gh && want && isDriveNotMounted(e)) {
          // Keep tab.cwd unset so state.ts preserves the original external-drive folder across restarts.
          const retry = () => {
            if (terms.get(key) !== p) return;
            p.ended = false;
            void start(key, p, want, restored, gh);
          };
          p.retryDrive = retry;
          feed(p.term, `\x1b[33m${t("termpanel.driveNotMounted", { folder: want })}\x1b[0m\r\n`);
          // a drive that comes a moment later starts it without Enter
          void whenDriveBack(host, want, () => terms.get(key) === p && p.retryDrive === retry, () => {
            p.retryDrive = undefined;
            retry();
          });
          return;
        }
        feed(p.term, `\x1b[31m${t("termpanel.couldNotStart", { error: e instanceof Error ? e.message : String(e) })}\x1b[0m\r\n`);
      },
    );
}

/** Type Program Resume's `line` (omher's own program and a one-use launch file the shell made, never the command)
 *  into pane `key`'s shell `id` once, when the shell is ready and is itself in front. Dropped, never typed late, when
 *  the person typed first, the shell ended or the pane closed. */
function typeResume(key: number, p: PanelTerm, id: number, line: string): void {
  let quiet: ReturnType<typeof setTimeout> | null = null;
  const still = () => terms.get(key) === p && p.id === id && !p.ended && !p.typed;
  const done = () => {
    if (quiet !== null) clearTimeout(quiet);
    quiet = null;
    p.waiting = undefined;
    stopPrompt();
  };
  const go = async () => {
    done();
    if (!still()) return;
    const host = getShellHost();
    const front = await host.shellInFront(id).catch(() => false);
    if (front && still()) void writePty(host, id, `${line}\r`, panelTrace("restore")).catch(() => undefined);
  };
  const later = (ms: number) => {
    if (!still()) return done();
    if (quiet !== null) clearTimeout(quiet);
    quiet = setTimeout(() => void go(), ms);
  };
  const stopPrompt = onPrompt(p.el, () => later(PROMPT_SETTLE_MS));
  p.waiting = () => later(RESTORE_QUIET_MS);
  later(RESTORE_QUIET_MS);
}

/** Put pane `key`'s terminal into `box` (made and its shell started the first time). Returns what takes it out. */
export function attachTerm(key: number, want: string | null, box: HTMLElement, mode: "dark" | "light", restored = false, gh?: { host: string | null }): () => void {
  look = mode;
  let gone = false;
  let detach: (() => void) | null = null;
  const mount = (m: Xterm) => {
    let p = terms.get(key);
    const fresh = !p;
    if (!p) p = create(m, key, want);
    const pt = p;
    box.appendChild(pt.el);
    if (fresh) {
      pt.raw.open(pt.el);
      pt.undo = afterOpen(pt.raw, pt.el, readTermSettings(), pt.remake);
    }
    applyLook(pt.term, termTheme(look, readTermSettings()), termLook(look, readTermSettings()));
    const isShown = desiredShown.get(key) ?? true;
    if (isShown) refit(pt);
    if (fresh) void start(key, pt, want, restored, gh);
    const ro = new ResizeObserver(() => refit(pt));
    ro.observe(box);
    // and when its cells change size (the GPU renderer arrived after this fit, or went)
    const cells = () => refit(pt);
    pt.el.addEventListener(CELLS_EVENT, cells);
    onVisible(isShown ? pt.term : pt.raw, isShown);
    // a pane is made when it comes to the front (a new tab, a split): once xterm has loaded, it takes the keyboard
    if (fresh && isShown) pt.term.focus();
    detach = () => {
      ro.disconnect();
      pt.el.removeEventListener(CELLS_EVENT, cells);
      onVisible(pt.raw, false);
      if (pt.el.parentElement === box) box.removeChild(pt.el);
      // taken off the page mid-drag: its shell hears its size now
      pt.size.flush();
    };
  };
  void loadXterm().then((m) => {
    if (!gone) mount(m);
  });
  return () => {
    gone = true;
    detach?.();
  };
}

/** Give pane `key`'s terminal the keyboard (after the panel opens, or a tab or pane is picked). */
export function focusTerm(key: number): void {
  const p = terms.get(key);
  if (!p) return;
  refit(p);
  p.term.focus();
}

/** Desired visibility recorded before xterm finishes lazy-loading so hidden/restored tabs never mount as shown=true. */
const desiredShown = new Map<number, boolean>();

/** The panel shows or hides: a hidden terminal gives its GPU context back; a shown one is measured again. */
export function showTerm(key: number, shown: boolean): void {
  desiredShown.set(key, shown);
  const p = terms.get(key);
  if (!p) return;
  onVisible(shown ? p.term : p.raw, shown);
  if (shown) refit(p);
}

/** Close pane `key`: its shell is stopped, its terminal thrown away and the files dropped on it removed. */
export function disposeTerm(key: number): void {
  desiredShown.delete(key);
  const p = terms.get(key);
  if (!p) return;
  terms.delete(key);
  p.hist?.stop();
  forgetHistory(getHost(), histKey(key));
  if (p.id !== null && !p.ended) void getShellHost().close(p.id).catch(() => undefined);
  if (p.saved && p.id !== null) void getHost().removeFiles(filesId(p.id)).catch(() => undefined);
  p.ended = true;
  p.size.cancel();
  const wasParked = isParked(p.raw);
  p.undo();
  p.fgOff?.();
  p.cwdOff?.();
  if (!wasParked) p.raw.dispose(); // a parked one was disposed when it was parked
  p.el.remove();
}

/** Every panel terminal takes the look again (the app theme or a terminal setting changed). */
export function relookTerms(mode: "dark" | "light" = look): void {
  look = mode;
  const settings = termLook(look, readTermSettings());
  const theme = termTheme(look, settings);
  for (const p of terms.values()) {
    if (isParked(p.raw)) continue; // takes the look when it is made again
    applyLook(p.term, theme, settings);
    refit(p);
  }
}
onTermSettings(() => relookTerms());
onThemeFiles(() => relookTerms()); // the picked theme's file changed
onBackdrop(() => relookTerms()); // the background's picture came

/** The folder name a panel shell's saved files go under (`~/.omher/session-files/<this>/`): `s0` and the shell's
 *  session id. A TERMINALS session's ids are `s1`, `s2`... (never a leading zero), so the two never share a folder. */
export const filesId = (shellId: number): string => `s0${shellId}`;

/** A file as a terminal's drop and paste hand it on. */
export interface DroppedFile {
  name: string;
  read: () => Promise<Uint8Array>;
}
export const fileIn = (f: File): DroppedFile => ({ name: f.name || "pasted.png", read: async () => new Uint8Array(await f.arrayBuffer()) });
export const isWindows = (): boolean => typeof navigator !== "undefined" && /^Win/.test(navigator.platform);

/** A file dropped on `el`, or a picture pasted there, goes to `onFiles` (as a system terminal types a dropped file's
 *  path). Plain text pastes stay xterm's own. Shared by TERMINALS (SessionView) and the bottom panel's panes. */
export function wireFileDrop(el: HTMLElement, onFiles: (files: DroppedFile[]) => void): () => void {
  const hasFiles = (e: DragEvent) => !!e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  const over = (e: DragEvent) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
  };
  const drop = (e: DragEvent) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    const files = [...(e.dataTransfer?.files ?? [])];
    if (files.length) onFiles(files.map(fileIn));
  };
  const paste = (e: ClipboardEvent) => {
    const files = [...(e.clipboardData?.files ?? [])];
    if (!files.length) return;
    e.preventDefault();
    e.stopPropagation();
    onFiles(files.map(fileIn));
  };
  el.addEventListener("dragenter", over);
  el.addEventListener("dragover", over);
  el.addEventListener("drop", drop);
  el.addEventListener("paste", paste, true);
  return () => {
    el.removeEventListener("dragenter", over);
    el.removeEventListener("dragover", over);
    el.removeEventListener("drop", drop);
    el.removeEventListener("paste", paste, true);
  };
}

/** Files dropped or pasted on pane `key`: each saved under its shell's own folder (the page never sees a dropped file's
 *  own path), then the saved paths typed at its prompt, shell-quoted (a paste when the program turned bracketed paste
 *  on), as TERMINALS does (sessions.ts dropOnTerminal). */
export async function dropOnPane(key: number, files: DroppedFile[], windows = isWindows()): Promise<void> {
  const p = terms.get(key);
  if (!p || p.id === null || p.ended) return;
  const id = p.id;
  const paths: string[] = [];
  for (const f of files) {
    try {
      paths.push(shellQuote(await getHost().saveFile(filesId(id), f.name, await f.read()), windows));
      p.saved = true;
    } catch (e) {
      feed(p.term, `\r\n\x1b[31m${t("att.failed", { name: f.name, error: e instanceof Error ? e.message : String(e) })}\x1b[0m\r\n`);
      return;
    }
  }
  if (!paths.length || p.ended) return;
  p.typed = true;
  await writePty(getShellHost(), id, pathsTyped(paths, bracketedPaste(p.raw)), panelTrace("drop"));
  p.term.focus();
}
