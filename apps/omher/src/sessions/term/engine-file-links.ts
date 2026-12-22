// File paths in a terminal's output (docs/OMHER-BOUNDARY.md rule 60), TERMINALS rows and the bottom panel alike. A
// path is found in the text xterm already holds: an absolute path, a `~/` path, or one relative to the folder the
// terminal's shell last reported, optionally with a line and column (`:12`, `:12:5`, `(12,5)`, Python's
// `File "x.py", line 12`). Only the path under the pointer is asked about, and only while it is hovered: the shell
// (src-tauri file_links.rs) says whether it is a regular file or a folder on this computer, on a terminal whose
// foreground does not reach another computer, and what a click does. Until it says yes nothing is underlined, and a
// click does nothing. A Cmd+click (macOS) or Ctrl+click (Windows, Linux) on a confirmed path asks the shell to open
// it: a regular file with its default program, a folder or anything that could run only shown in the file manager.
// The line is shown in the hint and passed to nothing (omher runs no editor). Settings › Terminal "Open file paths"
// turns it off.
import type { IDisposable, ILink, Terminal } from "@xterm/xterm";
import { t } from "../../i18n";
import { downloadFileLink, openFileLink, probeFileLink, type FileLinkAct } from "../../lib/fileLinks";
import { phonePage } from "../../app/remote";
import { hideTermMediaHover, mediaAllowedForAct, openTermMediaViewer, showTermMediaHover } from "../../lib/termMedia";
import type { CellRow } from "./engine-cell-links";
import { cellRows, isMacPlatform, linkModifier, tipTop } from "./engine-links";
import { readTermSettings } from "./settings";

/** Longest path that can be a link (the shell's `file_links::PATH_MAX`). */
export const FILE_PATH_MAX = 1024;
/** How long the page waits for the shell's answer about a hovered path; no answer by then is no link. */
export const FILE_PROBE_WAIT_MS = 2000;
/** How long an answer about one path in one terminal's folder stands. */
export const FILE_PROBE_KEEP_MS = 2000;
const MAX_PENDING_PROBES = 2;
type ProbeResult = FileLinkAct | null | undefined;
interface ProbeState {
  active: { key: string; result: Promise<ProbeResult> } | null;
  pending: number;
}
const probes = new WeakMap<HTMLElement, ProbeState>();
/** Keep the usual 33 rows, allowing for a quoted path of wide characters on narrow terminals. */
const FILE_WRAP_MIN_ROWS = 33;
const FILE_WRAP_MAX_ROWS = 128;
const FILE_WRAP_CELLS = FILE_PATH_MAX * 2 + 64;

/** One path in a line of text: `start`/`end` (end-exclusive) are what the link covers (the path and a `:line:col` or
 *  `(line,col)` after it), `path` is what goes to the shell. */
export interface FoundPath {
  start: number;
  end: number;
  path: string;
  line?: number;
  col?: number;
}

// a path starts at the line's start or after one of these
const BEFORE = /[\s([{<"'`=:,;|“‘]/;
// and ends before one of these (a space ends it unless it is quoted)
const STOP = /[\s<>"'`|“”‘’。，、（）\x00-\x1f\x7f-\x9f]/;
const CLOSER: Record<string, string> = { '"': '"', "'": "'", "`": "`", "<": ">", "“": "”", "‘": "’" };
// what a sentence puts after a path
const TRAILING = /[.,;:!?]+$/;
// a web address (any scheme): no path inside it is a file link
const ADDRESS = /[A-Za-z][A-Za-z0-9+.-]*:\/\/[^\s"'`<>]*/g;
// Korean puts a particle straight after a word (`~/a/index.html이야`, `src/main.rs:42에서`): a run of Hangul after an
// extension or a line number is not part of the path
const HANGUL_TAIL = /[ᄀ-ᇿ㄰-㆏가-힯]+$/;
const ENDS_LIKE_A_FILE = /(?:\.[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*|:\d{1,7})$/;
const AT_COLON = /^(.*?):(\d{1,7})(?::(\d{1,7}))?$/;
const AT_PARENS = /^(.*?)\((\d{1,7})(?:,\s?(\d{1,7}))?\)$/;
const PYTHON_LINE = /^, line (\d{1,7})/;
const PREFIX = /^(?:\/(?!\/)|~[/\\]|\.\.?[/\\]|[A-Za-z]:[/\\])/;
const BARE_FILE = /^[^/\\]+\.[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*$/;

/** Whether `p` (no line number) has the shape of a path omher may ask about. */
function pathShaped(p: string): boolean {
  if (!p || p.length > FILE_PATH_MAX || /[\x00-\x1f\x7f-\x9f*?$]/.test(p) || p.includes("://")) return false;
  if (p.startsWith("\\\\") || p.startsWith("//")) return false; // a network path
  if (p.includes(":") && !/^[A-Za-z]:[/\\]/.test(p)) return false; // a label before a path, a stream, a URL-like word
  if (["/", "~", "~/", ".", "..", "./", "../"].includes(p)) return false;
  if (PREFIX.test(p)) return true;
  if (p.startsWith("~")) return false; // `~user`
  if (/[/\\]/.test(p)) return !/^[/\\]/.test(p) && /[^/\\.]/.test(p);
  const [stem = ""] = p.split(".");
  return BARE_FILE.test(p) && stem.length > 0 && !/^\d+$/.test(stem);
}

/** The line and column after a path, and the path without them. */
function located(tok: string): { path: string; line?: number; col?: number } {
  const m = AT_PARENS.exec(tok) ?? AT_COLON.exec(tok);
  if (m && m[1]) return { path: m[1], line: Number(m[2]), ...(m[3] ? { col: Number(m[3]) } : {}) };
  return { path: tok };
}

/** Every path in `text` (one logical line), left to right. Nothing is looked up: each is only a candidate until the
 *  shell says it is there. */
export function findFilePaths(text: string): FoundPath[] {
  const line = text.replace(ADDRESS, (m) => " ".repeat(m.length));
  const out: FoundPath[] = [];
  let i = 0;
  while (i < line.length) {
    const prev = i > 0 ? line[i - 1]! : "";
    if ((prev && !BEFORE.test(prev)) || STOP.test(line[i]!) || BEFORE.test(line[i]!)) {
      i++;
      continue;
    }
    // a quoted path may hold spaces; Python names the line after it
    const close = CLOSER[prev] ? line.indexOf(CLOSER[prev]!, i) : -1;
    const quoted = close > i ? line.slice(i, close) : null;
    if (quoted !== null && !/[\x00-\x1f]/.test(quoted)) {
      const loc = located(quoted);
      if (pathShaped(loc.path)) {
        const py = PYTHON_LINE.exec(line.slice(close + 1));
        out.push({ start: i, end: close, ...loc, ...(py && loc.line === undefined ? { line: Number(py[1]) } : {}) });
        i = close + 1;
        continue;
      }
    }
    let j = i;
    let parens = 0;
    let brackets = 0;
    for (; j < line.length; j++) {
      const ch = line[j]!;
      if (STOP.test(ch)) break;
      if (ch === "(") parens++;
      else if (ch === ")") {
        if (!parens) break;
        parens--;
      } else if (ch === "[") brackets++;
      else if (ch === "]") {
        if (!brackets) break;
        brackets--;
      }
    }
    let tok = line.slice(i, j).replace(TRAILING, "");
    const tail = HANGUL_TAIL.exec(tok);
    if (tail && ENDS_LIKE_A_FILE.test(tok.slice(0, tail.index))) tok = tok.slice(0, tail.index).replace(TRAILING, "");
    const loc = located(tok);
    if (tok && pathShaped(loc.path)) {
      out.push({ start: i, end: i + tok.length, ...loc });
      i += tok.length;
    } else i++; // a path may still start after a `:` or `=` inside it (`error:/abs/x.c`)
  }
  return out;
}

/** One soft-wrapped line around row `y` (0-based), read through `rowAt`: its text and, for each UTF-16 unit of it, the
 *  cell it is drawn in. */
export function wrappedLine(rowAt: (y: number) => CellRow | undefined, y: number): { text: string; at: { x: number; y: number }[] } {
  const here = rowAt(y);
  const empty = { text: "", at: [] };
  if (!here) return empty;
  const limit = Math.min(FILE_WRAP_MAX_ROWS, Math.max(FILE_WRAP_MIN_ROWS, Math.ceil(FILE_WRAP_CELLS / Math.max(1, here.cols.length))));
  const lines = [here];
  let top = y;
  while (lines[lines.length - 1]!.wrapped) {
    if (top === 0 || lines.length >= limit) return empty;
    const previous = rowAt(--top);
    if (!previous) return empty;
    lines.push(previous);
  }
  lines.reverse();
  for (let r = y + 1; ; r++) {
    const next = rowAt(r);
    if (!next?.wrapped) break;
    if (lines.length >= limit) return empty;
    lines.push(next);
  }
  let text = "";
  const at: { x: number; y: number }[] = [];
  lines.forEach((row, i) => {
    row.cols.forEach((c, x) => {
      for (let u = 0; u < c.length; u++) at.push({ x, y: top + i });
      text += c;
    });
  });
  return { text, at };
}

/** The paths on row `y` (0-based) as cell ranges, inclusive and 0-based, a path that wraps onto other rows whole. */
export function fileLinksAt(rowAt: (y: number) => CellRow | undefined, y: number): { start: { x: number; y: number }; end: { x: number; y: number }; found: FoundPath }[] {
  const { text, at } = wrappedLine(rowAt, y);
  // a path that ends in a wide character ends on that character's right half, so the underline covers all of it
  const wide = (c: { x: number; y: number } | undefined) => (c && rowAt(c.y)?.cols[c.x + 1] === "" ? { x: c.x + 1, y: c.y } : c);
  return findFilePaths(text)
    .map((found) => ({ start: at[found.start]!, end: wide(at[found.end - 1])!, found }))
    .filter((l) => l.start && l.end && l.start.y <= y && l.end.y >= y);
}

/** Where a terminal's paths are: its pty and the folder its shell is in. Null: no file links now (no program, closed). */
export interface TermPlace {
  pty: number;
  cwd: string | null;
}
const placeOf = new WeakMap<HTMLElement, () => TermPlace | null>();
/** The owner of the terminal in `host` (sessions.ts for TERMINALS, terminal/terms.ts for the bottom panel) says where
 *  its paths are; the element outlives a parked terminal made again. */
export function setTermPlace(host: HTMLElement, find: () => TermPlace | null): void {
  placeOf.set(host, find);
}

/** Read the current place for a terminal host element (used by inline media overlays). */
export function getTermPlace(host: HTMLElement): TermPlace | null {
  return placeOf.get(host)?.() ?? null;
}

/** Hover and touch share the same deadline. A null answer means no link, undefined means no answer. */
export async function probeTermFile(host: HTMLElement, place: TermPlace, path: string): Promise<ProbeResult> {
  const state = probes.get(host) ?? { active: null, pending: 0 };
  const key = keyOf(place, path);
  if (state.active) return state.active.key === key ? state.active.result : undefined;
  if (state.pending >= MAX_PENDING_PROBES) return undefined;
  probes.set(host, state);
  state.pending++;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<undefined>((resolve) => (timer = setTimeout(() => resolve(undefined), FILE_PROBE_WAIT_MS)));
  const answer = probeFileLink(place.pty, path, place.cwd).finally(() => { state.pending--; });
  const result = Promise.race([answer, late]).catch(() => undefined);
  state.active = { key, result };
  try {
    return await result;
  } finally {
    clearTimeout(timer);
    state.active = null;
  }
}

export function filePathAt(term: Terminal, host: HTMLElement, x: number, y: number): { place: TermPlace; path: string } | null {
  if (!readTermSettings().fileLinks) return null;
  const place = placeOf.get(host)?.() ?? null;
  if (!place) return null;
  const screen = term.element?.querySelector(".xterm-screen")?.getBoundingClientRect();
  if (!screen || !(screen.width > 0) || !(screen.height > 0)) return null;
  const col = Math.floor(((x - screen.left) / screen.width) * term.cols);
  const row = term.buffer.active.viewportY + Math.floor(((y - screen.top) / screen.height) * term.rows);
  if (col < 0 || col >= term.cols || row < 0) return null;
  const rows = cellRows(term);
  const hit = fileLinksAt(rows, row).find(
    (l) => (row > l.start.y || (row === l.start.y && col >= l.start.x)) && (row < l.end.y || (row === l.end.y && col <= l.end.x)),
  );
  return hit ? { place, path: hit.found.path } : null;
}

/** The shell's answers, by terminal, folder and path, each for FILE_PROBE_KEEP_MS. */
const answers = new Map<string, { act: FileLinkAct | null; at: number }>();
const ANSWERS_MAX = 64;
const keyOf = (place: TermPlace, path: string) => `${place.pty}\u0000${place.cwd ?? ""}\u0000${path}`;
function known(key: string): { act: FileLinkAct | null } | undefined {
  const a = answers.get(key);
  return a && Date.now() - a.at < FILE_PROBE_KEEP_MS ? a : undefined;
}
function keep(key: string, act: FileLinkAct | null): void {
  answers.delete(key);
  answers.set(key, { act, at: Date.now() });
  if (answers.size > ANSWERS_MAX) answers.delete(answers.keys().next().value as string);
}

/** The click on a path: open it when the modifier is held, the setting is on and the shell said yes to it while the
 *  pointer has been on it (`confirmed`: the link stays live for as long as it stays hovered, however long that is),
 *  else nothing. The shell checks everything again before it opens anything. */
export function activateFileLink(event: MouseEvent, confirmed: boolean, place: TermPlace, path: string, open: typeof openFileLink = openFileLink, mac = isMacPlatform()): boolean {
  if (!linkModifier(event, mac)) return false;
  if (!readTermSettings().fileLinks) return false;
  if (!confirmed) return false;
  const act = answers.get(keyOf(place, path))?.act;
  if (open === openFileLink && mediaAllowedForAct(path, act) && readTermSettings().images) {
    hideTermMediaHover();
    openTermMediaViewer(place, path);
    return true;
  }
  if (open === openFileLink && phonePage()) {
    if (act === "open") void downloadFileLink(place.pty, path, place.cwd);
    return true;
  }
  void open(place.pty, path, place.cwd).catch(() => undefined);
  return true;
}

/** The hint for a confirmed path: what a click does, and the line it names. */
export function fileLinkHint(act: FileLinkAct, found: Pick<FoundPath, "line" | "col">, mac: boolean): string {
  const key = mac ? "⌘" : "Ctrl";
  const what = act === "open" ? t("term.linkHint", { key }) : t(act === "folder" ? "term.fileFolderHint" : "term.fileRunsHint", { key });
  if (found.line === undefined) return what;
  const at = found.col === undefined ? t("term.fileLine", { line: String(found.line) }) : t("term.fileLineCol", { line: String(found.line), col: String(found.col) });
  return `${what} · ${at}`;
}

/** File links for one terminal in `host`; returns what undoes it. */
export function attachFileLinks(term: Terminal, host: HTMLElement): () => void {
  let gone = false;
  let out = false; // one ask to the shell at a time, until it answers
  let next: (() => void) | null = null; // the path hovered while an ask was out: asked once that ask settles
  let hovered: ILink | null = null;
  let tip: HTMLElement | null = null;
  const hide = () => {
    tip?.remove();
    tip = null;
    hideTermMediaHover();
  };
  const show = (e: MouseEvent, text: string) => {
    const box = term.element;
    if (!box) return;
    hide();
    const r = box.getBoundingClientRect();
    const el = document.createElement("div");
    el.className = "xterm-hover term-linktip";
    el.setAttribute("role", "tooltip");
    el.textContent = text;
    el.style.left = `${Math.max(0, e.clientX - r.left + 6)}px`;
    box.appendChild(el);
    el.style.top = `${tipTop(e.clientY, box, term.rows, el.offsetHeight) - r.top}px`;
    tip = el;
  };
  /** The shell's answer for `path` in `place`, kept for a moment; null while another ask is out (then `again` runs
   *  once it settles, for the latest such path only) or when none came. */
  const ask = async (key: string, place: TermPlace, path: string, again: () => void): Promise<FileLinkAct | null> => {
    const k = known(key);
    if (k) return k.act;
    if (out) {
      next = again;
      return null;
    }
    out = true;
    const asked = probeFileLink(place.pty, path, place.cwd).then(
      (act) => {
        keep(key, act ?? null);
        return act ?? null;
      },
      () => null,
    );
    void asked.finally(() => {
      out = false;
      const n = next;
      next = null;
      if (!gone) n?.();
    });
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<null>((res) => (timer = setTimeout(() => res(null), FILE_PROBE_WAIT_MS)));
    try {
      return await Promise.race([asked, late]);
    } finally {
      clearTimeout(timer);
    }
  };
  let provider: IDisposable | null = null;
  try {
    const rows = cellRows(term);
    provider = term.registerLinkProvider({
      provideLinks: (y, done) => {
        const place = placeOf.get(host)?.() ?? null;
        let found: ReturnType<typeof fileLinksAt> = [];
        try {
          if (place && readTermSettings().fileLinks) found = fileLinksAt(rows, y - 1);
        } catch {
          // xterm asks the providers in turn with no guard: a throw here would leave the row with no links at all
        }
        if (!place || !found.length) return done(undefined);
        done(
          found.map((l) => {
            const key = keyOf(place, l.found.path);
            const link: ILink = {
              range: { start: { x: l.start.x + 1, y: l.start.y + 1 }, end: { x: l.end.x + 1, y: l.end.y + 1 } },
              text: l.found.path,
              // nothing shows until the shell says the path is there
              decorations: { underline: false, pointerCursor: false },
              activate: (e: MouseEvent) => void activateFileLink(e, confirmed, place, l.found.path),
              hover: (e: MouseEvent) => {
                hovered = link;
                check(e);
              },
              leave: () => {
                if (hovered === link) hovered = null;
                confirmed = false;
                hide();
              },
            };
            // the shell's yes, for as long as the pointer stays on this link (xterm calls `hover` once)
            let confirmed = false;
            const check = (e: MouseEvent) =>
              void ask(key, place, l.found.path, () => {
                if (hovered === link) check(e);
              }).then((act) => {
                // xterm watches these once the link is hovered: the underline and the hand appear now
                if (gone || hovered !== link || !act || !link.decorations) return;
                confirmed = true;
                link.decorations.underline = true;
                link.decorations.pointerCursor = true;
                const mac = isMacPlatform();
                if (mediaAllowedForAct(l.found.path, act) && readTermSettings().images) {
                  const keyLabel = mac ? "⌘" : "Ctrl";
                  showTermMediaHover(place, l.found.path, e.clientX, e.clientY, t("tmedia.hoverHint", { key: keyLabel }));
                } else {
                  show(e, fileLinkHint(act, l.found, mac));
                }
              });
            return link;
          }),
        );
      },
    });
  } catch {
    provider = null; // no file links, the terminal still works
  }
  return () => {
    gone = true;
    hovered = null;
    next = null;
    hide();
    try {
      provider?.dispose();
    } catch {
      /* already gone with the terminal */
    }
  };
}
