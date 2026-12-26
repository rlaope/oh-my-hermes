// What a person can change about SESSIONS terminals, kept on this computer (localStorage). One record for every
// terminal: the look reads it when a terminal is made and again when it changes; the engine reads `gpu`,
// `scrollback` and `images`. Anything stored that is missing, of the wrong type or out of range falls back to the default.

import { phonePage } from "../../app/remote";
import { readStored, saveStored } from "../../lib/storage";

export type TermGpu = "auto" | "on" | "off";
export type TermCursor = "block" | "bar" | "underline";
/** How far text colours are lifted from the background: `high` is 4.5:1 everywhere, `auto` is 4.5:1 on a light
 *  background and 3:1 on a dark one, `theme` leaves the theme's colours as they are. Dim (SGR 2) text is not held
 *  to it: xterm halves the target for a dim cell and draws it at half strength. */
export type TermContrast = "auto" | "high" | "theme";

export const TERM_CURSORS: readonly TermCursor[] = ["block", "bar", "underline"];
export const TERM_CONTRASTS: readonly TermContrast[] = ["auto", "high", "theme"];
export const TERM_GPUS: readonly TermGpu[] = ["auto", "on", "off"];
/** The scrollback sizes Settings offers. */
export const TERM_SCROLLBACKS: readonly number[] = [5000, 10000, 25000, 50000];
export const TERM_FONT_SIZE = { min: 9, max: 24 } as const;
export const TERM_LINE_HEIGHT = { min: 1, max: 2 } as const;
export const TERM_PADDING = { min: 0, max: 24 } as const;
/** How bright a split pane without the keyboard stays (Otty's unfocused-split-opacity, Orca's inactivePaneOpacity). */
export const TERM_DIM = { min: 0.5, max: 1 } as const;
/** The undo window after closing a TERMINALS row, in seconds (0: Off, the row's program ends at once). */
export const TERM_UNDO_CLOSE: readonly number[] = [0, 5, 10];

/** What is drawn behind the terminals (backdrop.ts). A picture is only ever an id here: the shell keeps the copy
 *  (`~/.omher/term-backgrounds`, rule 120), never a path or the bytes. Each kind keeps its own choices, so going back
 *  to one finds it as it was. */
export type TermBackgroundKind = "none" | "gradient" | "image";
export type TermFit = "cover" | "contain" | "tile";
export type TermSoften = "none" | "light" | "strong";
export const TERM_BACKGROUND_KINDS: readonly TermBackgroundKind[] = ["none", "gradient", "image"];
export const TERM_FITS: readonly TermFit[] = ["cover", "contain", "tile"];
export const TERM_SOFTENS: readonly TermSoften[] = ["none", "light", "strong"];
/** How much of the theme's background covers what is behind it. The least is raised as the picture needs (veil.ts). */
export const TERM_VEIL = { min: 0, max: 0.95 } as const;
export interface TermBackground {
  kind: TermBackgroundKind;
  /** the gradient: two `#rrggbb` colours and the CSS angle in degrees */
  from: string;
  to: string;
  angle: number;
  /** the kept copy that is drawn; "" = none picked */
  image: string;
  /** the clear copy a softened `image` was made from, so Soften can change without picking again; "" = `image` is it */
  source: string;
  fit: TermFit;
  soften: TermSoften;
  veil: number;
}

export interface TermSettings {
  /** Theme ids from the catalog, one per app theme. */
  themeDark: string;
  themeLight: string;
  /** "" = the bundled JetBrains Mono (Otty's terminal font), then the app's monospace stack (`--mono`). */
  fontFamily: string;
  fontSize: number;
  lineHeight: number;
  cursorStyle: TermCursor;
  cursorBlink: boolean;
  /** Rows kept above the screen. A terminal takes it when it is made. */
  scrollback: number;
  contrast: TermContrast;
  /** Space around the terminal, in px, measured on its left side (the other sides keep their proportion). */
  padding: number;
  /** macOS: Option sends Meta (Alt) to the program instead of typing a character. */
  optionIsMeta: boolean;
  /** The GPU renderer: `on` tries it and falls back by itself, `off` never does. `auto` uses it wherever the
   *  hardware allows it (WebGL2, not a software rasterizer: engine-policy.ts), so a CLI's block art and frames draw
   *  without seams. */
  gpu: TermGpu;
  /** Releasing the mouse on a selection copies it. Off: nothing is copied until the person copies. */
  copyOnSelect: boolean;
  /** A right click pastes the clipboard (Ctrl+right-click keeps the menu). Off: right click is the program's or the menu's. */
  rightClickPaste: boolean;
  /** The Kitty keyboard protocol: a program that asks for it (`CSI > flags u`) gets keys as CSI-u codes, so it can tell
   *  Shift+Enter from Enter. A program that does not ask gets the bytes it always got. Off: no program can turn it on. */
  kittyKeys: boolean;
  /** Pictures a program prints (sixel, iTerm2's OSC 1337, Kitty graphics) are drawn in the terminal. Off: they are
   *  dropped, as before. */
  images: boolean;
  /** A program may put text on the clipboard (OSC 52: a tmux or Neovim yank, a copy over SSH). Copy only: no program
   *  ever reads the clipboard. On by default, as in Ghostty, kitty and Windows Terminal. */
  osc52: boolean;
  /** A file path printed in a terminal opens on Cmd/Ctrl+click once the shell finds it on this computer (rule 60): a
   *  regular file with its default program, a folder or anything that could run only shown in the file manager. */
  fileLinks: boolean;
  /** The TERMINALS + menu offers a terminal on each connected Remote machine (or on the server, in remote-only mode):
   *  the person's own `ssh` attached to a tmux session there (rterm.ts, rule 68). Off: none is offered, and a saved
   *  one comes back paused and is not started. On by default. */
  remoteTerms: boolean;
  /** A TERMINALS Claude Code row's menu offers "Continue on another computer…": on the person's click and a dialog,
   *  its conversation's file is copied to a connected Remote machine and continued there in a row of rule 68
   *  (convMove.ts, rule 70). Off: not offered, nothing of it runs. On by default: nothing moves without the click. */
  moveConv: boolean;
  /** A paste with more than one line asks first, unless the program turned on bracketed paste (it then takes the
   *  text as one paste and runs none of it by itself). On by default, as in Otty. */
  confirmPaste: boolean;
  /** What each terminal showed comes back, dimmed, after omher restarts (kept in `~/.omher/term-history`). Off removes
   *  every kept file at once. */
  keepHistory: boolean;
  /** A browser shares one clear request across its tabs, including retries after reconnect. */
  historyThrough?: number;
  /** macOS: Restart to update leaves the TERMINALS rows' programs running; a keeper of omher's own holds their
   *  terminals while omher restarts and the new omher takes them back (keep.rs, rule 69). Off: the restart stops them as
   *  a quit does. On by default. */
  keepOnUpdate: boolean;
  /** How bright a split pane without the keyboard stays, TERMINALS and the bottom panel alike (1: not dimmed). */
  dimUnfocused: number;
  /** Seconds a closed TERMINALS row's program keeps running so the close can be undone (closeGrace.ts); 0 = Off. */
  undoClose: number;
  /** Program Resume (OSC 7577): a program in a TERMINALS Shell row may ask to be started again after omher restarts
   *  (its shell gets an `OSC7577_TOKEN`; Resume on its paused row runs it again in its folder, once). Off: no token,
   *  no record read. On by default; not on Windows. */
  programResume: boolean;
  /** Shell integration (rule 67): omher's own script loaded into the zsh, bash or PowerShell it starts for a TERMINALS
   *  Shell row or a bottom-panel shell, after the person's own startup files, so it sends OSC 133 prompt marks and
   *  OSC 7. Off: the shell starts exactly as before. On by default on macOS and Linux, off on Windows
   *  (`shellIntegrationDefault`); zsh, bash 5.1 or later and PowerShell only. Read when a shell starts, so a change
   *  applies to shells started after it. */
  shellIntegration: boolean;
  /** The shell a new TERMINALS Shell row runs: an id from the shell's `shells_available` list. "" = the login shell
   *  (Windows PowerShell on Windows), as before. An id no longer on the list opens the default. */
  defaultShell: string;
  /** The person's own theme (Settings › Terminal › Import from…: a copy of another terminal app's profile), picked
   *  as `custom` in `themeDark` / `themeLight`. null: none. */
  custom: TermCustomTheme | null;
  /** Colours the person changed by hand (Settings › Terminal › Customize colours), one set per app theme: editing
   *  under the light app theme edits the light set. Picked as `edited` in `themeDark` / `themeLight`. */
  edits: { dark: TermEdit | null; light: TermEdit | null };
  /** A Claude Code or Codex in a TERMINALS row that stops on its permission dialog or a choice menu is an ask in Needs
   *  you, ⌘J and the Dock count, read off its screen (termAsks.ts). Off: only its row's ring marks it, as before. */
  agentAsks: boolean;
  /** A TERMINALS row shows the TCP ports its programs listen on (termPorts.ts, rule 61). Off: the shell's listing tool
   *  is never run. */
  ports: boolean;
  /** Opt-in built-in localhost preview & Design Mode element picker (src/preview/). Off by default: clicking a port
   *  chip opens the external OS browser and no preview pane or proxy runs. */
  preview: boolean;
  /** Each TERMINALS folder header shows its repository's branch, changed files and ahead/behind (folderGit.ts,
   *  BOUNDARY rule 62). Off: nothing is looked at or read; the header keeps the branch from `.git/HEAD`. On by default. */
  folderGit: boolean;
  /** Two TERMINALS rows' Claude Code or Codex editing the same file within 10 minutes mark both rows and list the pair
   *  in Needs you (editOverlap.ts, rule 64). Off: the shell takes no edited path from the tails at all. On by default. */
  overlapWarn: boolean;
  /** A TERMINALS Claude Code omher starts carries hooks that report its turn and approval boundaries to omher's relay
   *  (src-tauri/src/claude_hooks.rs, rule 66; macOS and Linux outside an AppImage). Off: its `--settings` holds no
   *  hooks key and no hook record is read. Off by default: that Claude Code adds these hooks beside the person's own is
   *  from its documentation, not observed in a session (review S4). */
  claudeHooks: boolean;
  /** Opt-in local persistent PTY daemon (`~/.omher/agent-cli.json`, mode 0600;
   *  `omher daemon/attach/kill` over `~/.omher/daemon.sock`). Off by default. */
  agentCli: boolean;
  /** When on, ⌘T auto-tiles into the open terminal split along the wider axis (up to MAX_PANES). Off by default. */
  autoTileSplit: boolean;
  /** Enables Vim H/J/K/L pane focus and move keys alongside arrows. Off by default. */
  vimPaneKeys: boolean;
  /** Draws a subtle 1.5px active focus accent border and 140ms pulse on the focused split pane. On by default. */
  focusBorder: boolean;
  /** What is behind the terminals: nothing (the theme's background, as before), a gradient or a picture. */
  background: TermBackground;
  /** Serialized mobile terminal key bar config (keyBarConfig.ts); null uses defaults. */
  keyBar: unknown | null;
}

/** Colour slots a custom theme keeps: the sixteen ANSI ones and the four of the screen. */
export const TERM_CUSTOM_KEYS = [
  "foreground",
  "background",
  "cursor",
  "cursorAccent",
  "selectionBackground",
  "black",
  "red",
  "green",
  "yellow",
  "blue",
  "magenta",
  "cyan",
  "white",
  "brightBlack",
  "brightRed",
  "brightGreen",
  "brightYellow",
  "brightBlue",
  "brightMagenta",
  "brightCyan",
  "brightWhite",
] as const;
export type TermCustomKey = (typeof TERM_CUSTOM_KEYS)[number];
export interface TermCustomTheme {
  name: string;
  colors: Partial<Record<TermCustomKey, string>>;
}

/** What Customize colours keeps for one app theme: the theme it started from (Reset goes back to it) and each colour
 *  changed, the theme's slots and the pane border (split dividers). */
export const TERM_EDIT_KEYS = [...TERM_CUSTOM_KEYS, "border"] as const;
export type TermEditKey = (typeof TERM_EDIT_KEYS)[number];
export interface TermEdit {
  base: string;
  colors: Partial<Record<TermEditKey, string>>;
}

/** A colour as typed: `#rrggbb` (the `#` may be left out, any case) -> lower-case `#rrggbb`; anything else null. */
export function cleanHex(v: string): string | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(v.trim());
  return m ? `#${m[1].toLowerCase()}` : null;
}

/** A stored edit set: a base theme id and `#rrggbb` colours; anything else is dropped (no base: none). */
export function parseTermEdit(v: unknown): TermEdit | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as Record<string, unknown>;
  const base = typeof o.base === "string" && o.base.length <= 200 ? o.base : "";
  if (!base) return null;
  const raw = (o.colors && typeof o.colors === "object" ? o.colors : {}) as Record<string, unknown>;
  const colors: TermEdit["colors"] = {};
  for (const k of TERM_EDIT_KEYS) {
    const c = raw[k];
    if (typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c)) colors[k] = c.toLowerCase();
  }
  return { base, colors };
}

export const TERM_KEY = "omher.term";

/** Shell integration's default (rule 67): on for macOS and Linux, off on Windows (`navigator.platform` starts with
 *  `Win`) until a run there has shown PowerShell's marks reaching omher through Windows' pseudo-console. */
export const shellIntegrationDefault = (platform: string): boolean => !/^Win/.test(platform);

export const TERM_BACKGROUND_DEFAULTS: TermBackground = {
  kind: "none",
  from: "#6c48b5",
  to: "#a84e73",
  angle: 135,
  image: "",
  source: "",
  fit: "cover",
  soften: "none",
  veil: 0.8,
};

export const TERM_DEFAULTS: TermSettings = {
  themeDark: "omher-dark",
  themeLight: "omher-light",
  fontFamily: "",
  fontSize: 13,
  lineHeight: 1.2,
  cursorStyle: "block",
  cursorBlink: true,
  scrollback: 5000,
  contrast: "high",
  padding: 16,
  optionIsMeta: true,
  gpu: "auto",
  copyOnSelect: false,
  rightClickPaste: false,
  kittyKeys: true,
  images: true,
  confirmPaste: true,
  osc52: true,
  fileLinks: true,
  remoteTerms: true,
  moveConv: true,
  keepHistory: true,
  keepOnUpdate: true,
  dimUnfocused: 0.72,
  undoClose: 10,
  programResume: true,
  shellIntegration: shellIntegrationDefault(typeof navigator !== "undefined" ? navigator.platform : ""),
  defaultShell: "",
  custom: null,
  edits: { dark: null, light: null },
  agentAsks: true,
  ports: true,
  preview: false,
  folderGit: true,
  overlapWarn: true,
  claudeHooks: false,
  agentCli: false,
  autoTileSplit: false,
  vimPaneKeys: false,
  focusBorder: true,
  background: TERM_BACKGROUND_DEFAULTS,
  keyBar: null,
};

/** A phone (a window under 700px, app/narrow.ts) starts from the desktop's size on the font's own line: xterm's line
 *  height multiplies the font's line (JetBrains Mono's is 1.32 of its size), so 1.2 draws 13px text on 20px rows and
 *  1 on 17px rows, which is the line a row of 13px text has everywhere else on a phone. Six more rows at 360x800.
 *  A value a person has stored (any change in Settings > Terminal stores them all) is kept as it is. */
export const TERM_PHONE_DEFAULTS = { lineHeight: 1, themeLight: "tango-dark", themeDark: "tango-dark" } as const;
const onPhone = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(max-width: 699px)").matches;
/** What a terminal starts from in this window. */
export const termDefaults = (): TermSettings => (onPhone() ? { ...TERM_DEFAULTS, ...TERM_PHONE_DEFAULTS } : TERM_DEFAULTS);

/** A shell id as `shells_available` makes them: a Windows name or `unix:<absolute path>`; anything else is "". */
export const cleanShellId = (v: unknown): string =>
  typeof v === "string" && v.length <= 600 && /^(?:powershell|pwsh|cmd|gitbash|wsl|unix:\/[^\0-\x1f\x7f]*)$/.test(v) ? v : "";

const num = (v: unknown, lo: number, hi: number, d: number) => (typeof v === "number" && Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : d);
const str = (v: unknown, d: string, max = 200) => (typeof v === "string" && v.length <= max ? v : d);
/** A font list as a person types it, kept to what a font name is made of (letters, digits, spaces, commas, quotes,
 *  dots, hyphens): the value ends up in a stylesheet, so nothing that could end a rule is kept. */
export const cleanTermFont = (v: string): string => v.replace(/[^\p{L}\p{N} ,'"._-]/gu, "").slice(0, 200);
const one = <T extends string>(v: unknown, list: readonly T[], d: T): T => (list.includes(v as T) ? (v as T) : d);
const bool = (v: unknown, d: boolean) => (typeof v === "boolean" ? v : d);

/** A stored custom theme, each colour a `#rrggbb`; anything else is dropped (no name or no colour: none). */
export function parseCustomTheme(v: unknown): TermCustomTheme | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as Record<string, unknown>;
  const name = typeof o.name === "string" ? o.name.replace(/\p{Cc}/gu, "").trim().slice(0, 80) : "";
  const raw = (o.colors && typeof o.colors === "object" ? o.colors : {}) as Record<string, unknown>;
  const colors: TermCustomTheme["colors"] = {};
  for (const k of TERM_CUSTOM_KEYS) {
    const c = raw[k];
    if (typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c)) colors[k] = c.toLowerCase();
  }
  return name && Object.keys(colors).length ? { name, colors } : null;
}

/** An id as the shell makes them (term_background.rs); anything else, a path or an address included, is "". */
const pictureId = (v: unknown): string => (typeof v === "string" && /^[0-9a-f]{32}$/.test(v) ? v : "");
function parseTermBackground(v: unknown): TermBackground {
  const o = (v && typeof v === "object" && !Array.isArray(v) ? v : {}) as Record<string, unknown>;
  const d = TERM_BACKGROUND_DEFAULTS;
  const colour = (c: unknown, or: string) => (typeof c === "string" && cleanHex(c)) || or;
  return {
    kind: one(o.kind, TERM_BACKGROUND_KINDS, d.kind),
    from: colour(o.from, d.from),
    to: colour(o.to, d.to),
    angle: Math.round(num(o.angle, 0, 360, d.angle)),
    image: pictureId(o.image),
    source: pictureId(o.source),
    fit: one(o.fit, TERM_FITS, d.fit),
    soften: one(o.soften, TERM_SOFTENS, d.soften),
    veil: Math.round(num(o.veil, TERM_VEIL.min, TERM_VEIL.max, d.veil) * 100) / 100,
  };
}

/** Stored text or object -> settings, every field checked. */
export function parseTermSettings(raw: unknown): TermSettings {
  let v: unknown = raw;
  if (typeof raw === "string") {
    try {
      v = JSON.parse(raw);
    } catch {
      v = null;
    }
  }
  const o = (v && typeof v === "object" && !Array.isArray(v) ? v : {}) as Record<string, unknown>;
  const d = termDefaults();
  return {
    themeDark: str(o.themeDark, d.themeDark) || d.themeDark,
    themeLight: str(o.themeLight, d.themeLight) || d.themeLight,
    fontFamily: cleanTermFont(str(o.fontFamily, d.fontFamily)),
    fontSize: num(o.fontSize, TERM_FONT_SIZE.min, TERM_FONT_SIZE.max, d.fontSize),
    lineHeight: num(o.lineHeight, TERM_LINE_HEIGHT.min, TERM_LINE_HEIGHT.max, d.lineHeight),
    cursorStyle: one(o.cursorStyle, TERM_CURSORS, d.cursorStyle),
    cursorBlink: bool(o.cursorBlink, d.cursorBlink),
    scrollback: Math.round(num(o.scrollback, 1000, 50000, d.scrollback)),
    contrast: one(o.contrast, TERM_CONTRASTS, d.contrast),
    padding: Math.round(num(o.padding, TERM_PADDING.min, TERM_PADDING.max, d.padding)),
    optionIsMeta: bool(o.optionIsMeta, d.optionIsMeta),
    gpu: one(o.gpu, TERM_GPUS, d.gpu),
    copyOnSelect: bool(o.copyOnSelect, d.copyOnSelect),
    rightClickPaste: bool(o.rightClickPaste, d.rightClickPaste),
    kittyKeys: bool(o.kittyKeys, d.kittyKeys),
    images: bool(o.images, d.images),
    confirmPaste: bool(o.confirmPaste, d.confirmPaste),
    osc52: bool(o.osc52, d.osc52),
    fileLinks: bool(o.fileLinks, d.fileLinks),
    remoteTerms: bool(o.remoteTerms, d.remoteTerms),
    moveConv: bool(o.moveConv, d.moveConv),
    keepHistory: bool(o.keepHistory, d.keepHistory),
    ...(typeof o.historyThrough === "number" && Number.isSafeInteger(o.historyThrough) && o.historyThrough > 0 && o.historyThrough < Number.MAX_SAFE_INTEGER
      ? { historyThrough: o.historyThrough }
      : {}),
    keepOnUpdate: bool(o.keepOnUpdate, d.keepOnUpdate),
    dimUnfocused: Math.round(num(o.dimUnfocused, TERM_DIM.min, TERM_DIM.max, d.dimUnfocused) * 100) / 100,
    undoClose: TERM_UNDO_CLOSE.includes(o.undoClose as number) ? (o.undoClose as number) : d.undoClose,
    programResume: bool(o.programResume, d.programResume),
    shellIntegration: bool(o.shellIntegration, d.shellIntegration),
    defaultShell: cleanShellId(o.defaultShell),
    custom: parseCustomTheme(o.custom),
    edits: (() => {
      const e = (o.edits && typeof o.edits === "object" ? o.edits : {}) as Record<string, unknown>;
      return { dark: parseTermEdit(e.dark), light: parseTermEdit(e.light) };
    })(),
    agentAsks: bool(o.agentAsks, d.agentAsks),
    ports: bool(o.ports, d.ports),
    preview: bool(o.preview, d.preview),
    folderGit: bool(o.folderGit, d.folderGit),
    overlapWarn: bool(o.overlapWarn, d.overlapWarn),
    claudeHooks: bool(o.claudeHooks, d.claudeHooks),
    agentCli: bool(o.agentCli, d.agentCli),
    autoTileSplit: bool(o.autoTileSplit, d.autoTileSplit),
    vimPaneKeys: bool(o.vimPaneKeys, d.vimPaneKeys),
    focusBorder: bool(o.focusBorder, d.focusBorder),
    background: parseTermBackground(o.background),
    keyBar: o.keyBar && typeof o.keyBar === "object" && !Array.isArray(o.keyBar) ? o.keyBar : null,
  };
}

let current: TermSettings | null = null;
const listeners = new Set<(s: TermSettings) => void>();
let status: "saved" | "saving" | "failed" = "saved";
let pending: Partial<TermSettings> = {};
let lastRecord: string | null | undefined;
let lastPhone: boolean | undefined;
let removed = false;
let enablingFrom: string | null | undefined;
const stored = () => readStored(TERM_KEY);

export const termSaveStatus = () => status;

function decode(raw: string | null | undefined): TermSettings {
  let data: unknown;
  if (raw != null) {
    try { data = JSON.parse(raw); } catch { data = null; }
  }
  const settings = parseTermSettings(data);
  const object = data && typeof data === "object" && !Array.isArray(data) ? data : null;
  if (raw === undefined || (phonePage() && (removed || (raw !== null && !object)))) {
    settings.keepHistory = false;
    settings.programResume = false;
  } else if (phonePage() && object) {
    if ("keepHistory" in object && typeof object.keepHistory !== "boolean") settings.keepHistory = false;
    if ("programResume" in object && typeof object.programResume !== "boolean") settings.programResume = false;
  }
  return settings;
}

export function readTermSettings(): TermSettings {
  const phone = onPhone();
  if (!current || lastPhone !== phone) {
    lastPhone = phone;
    lastRecord = stored();
    const decoded = decode(lastRecord);
    current = Object.keys(pending).length > 0 ? preview(decoded) : decoded;
  }
  return current;
}

function preview(base: TermSettings): TermSettings {
  const next = parseTermSettings({ ...base, ...pending });
  if (!base.keepHistory) next.keepHistory = false;
  if (!base.programResume) next.programResume = false;
  return next;
}

function publish(next: TermSettings, phase: typeof status) {
  current = next;
  status = phase;
  for (const fn of listeners) fn(next);
}

function syncRecord(raw: string | null | undefined) {
  const phone = onPhone();
  if (current && lastRecord === raw && lastPhone === phone) return;
  removed = raw === null;
  const next = decode(raw);
  if ((next.historyThrough ?? 0) < (current?.historyThrough ?? 0)) {
    if (next.keepHistory) return;
    next.historyThrough = current!.historyThrough;
  }
  lastRecord = raw;
  lastPhone = phone;
  publish(preview(next), status);
}

if (phonePage()) {
  const refresh = () => { if (current) syncRecord(stored()); };
  window.addEventListener("storage", (event) => {
    if (event.key !== TERM_KEY && event.key !== null) return;
    syncRecord(event.newValue);
    if (event.storageArea) refresh();
  });
  window.addEventListener("pageshow", refresh);
  window.addEventListener("omher-relay-restored", refresh, true);
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") refresh();
  });
}

function failed() {
  if (pending.keepHistory) delete pending.keepHistory;
  if (pending.programResume) delete pending.programResume;
  publish(readTermSettings(), "failed");
}

function commit() {
  const active = readTermSettings();
  let base = active;
  if (phonePage()) {
    const raw = stored();
    if (raw === undefined) return failed();
    if (raw === null && lastRecord != null) removed = true;
    if (raw !== null) removed = false;
    base = decode(raw);
    if ((pending.keepHistory || pending.programResume) && raw !== enablingFrom) {
      lastRecord = raw;
      current = preview(base);
      return failed();
    }
  }
  const next = parseTermSettings({ ...base, ...pending });
  const through = Math.max(active.historyThrough ?? 0, base.historyThrough ?? 0, next.historyThrough ?? 0);
  if (through) next.historyThrough = through;
  const text = JSON.stringify(next);
  if ((typeof window !== "undefined" || typeof localStorage !== "undefined") && !saveStored(TERM_KEY, text, "localStorage", "custom")) {
    return failed();
  }
  pending = {};
  lastRecord = text;
  lastPhone = onPhone();
  removed = false;
  publish(next, "saved");
}

function save() {
  if (!phonePage()) return commit();
  const controller = new AbortController();
  const { signal } = controller;
  const timeout = setTimeout(() => {
    controller.abort();
    failed();
  }, 1500);
  const finish = (action: () => void) => {
    if (signal.aborted) return;
    clearTimeout(timeout);
    controller.abort();
    action();
  };
  try {
    if (!navigator.locks) return finish(failed);
    void navigator.locks.request(TERM_KEY, { signal }, () => finish(commit)).catch(() => finish(failed));
  } catch {
    finish(failed);
  }
}

export function retryTermSave() {
  if (status !== "failed") return;
  publish(readTermSettings(), "saving");
  save();
}

/** Merge only explicit changes into the single record while holding the phone's origin lock. */
export function writeTermSettings(patch: Partial<TermSettings>): TermSettings {
  const before = readTermSettings();
  const queued = status === "saving";
  pending = { ...pending, ...patch };
  if (phonePage()) {
    if (patch.keepHistory || patch.programResume) enablingFrom = lastRecord;
    if (before.keepHistory && patch.keepHistory === false) {
      pending.historyThrough = Math.max(Date.now(), (before.historyThrough ?? 0) + 1);
    }
    publish(preview(before), "saving");
  }
  if (!queued) save();
  return readTermSettings();
}

export function onTermSettings(fn: (s: TermSettings) => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** Tests: forget what was read. */
export function resetTermSettings(): void {
  current = null;
  pending = {};
  status = "saved";
  lastRecord = enablingFrom = undefined;
  lastPhone = undefined;
  removed = false;
}
