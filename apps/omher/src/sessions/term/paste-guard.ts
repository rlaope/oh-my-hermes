// Multi-line paste protection. A line break in pasted text is an Enter: each line runs as it arrives, so a paste
// of several lines (or one that ends in a line break) into a shell prompt runs commands the person may not have
// read. When the program has turned on bracketed paste (DECSET 2004) it gets the text as one marked paste and runs
// none of it by itself, so the paste goes straight through. Otherwise the terminal's pane asks first: how many
// lines, a preview that can show the whole paste, Paste or Cancel. Settings > Terminal "Confirm multi-line paste".
//
// Every paste path goes through here: Cmd/Ctrl+V and the Edit menu's Paste arrive as a `paste` event on xterm's
// textarea (taken on the terminal's element, in the capture phase, ahead of xterm), and the right-click paste
// (engine-input.ts) calls `guardedPaste`.
import type { Terminal } from "@xterm/xterm";
import "./paste-guard.css";
import { NARROW_QUERY } from "../../app/narrow";
import { t } from "../../i18n";
import { composing } from "../../lib/ime";
import { readTermSettings } from "./settings";
import { asPaste } from "../inputTrace";

const BREAK = /\r\n|\r|\n/;
/** How many lines of the paste the confirm shows, and how much of each. */
export const PREVIEW_LINES = 6;
export const PREVIEW_COLS = 80;
const graphemes = typeof Intl.Segmenter === "function" ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;

/** Ask before sending `text`? Only when it holds a line break, the program has not turned bracketed paste on, and
 *  the setting is on. */
export function needsConfirm(text: string, bracketed: boolean, confirmOn: boolean): boolean {
  return confirmOn && !bracketed && /[\r\n]/.test(text);
}

/** The lines a paste holds (a final line break ends the last line, it does not start an empty one). */
export function pasteLines(text: string): string[] {
  const lines = text.split(BREAK);
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

/** Cut only at grapheme boundaries. On an older webview let the line wrap instead. */
export function previewOf(text: string): { lines: string[]; total: number; clipped: boolean } {
  const all = pasteLines(text);
  let clipped = false;
  const lines = all.slice(0, PREVIEW_LINES).map((line) => {
    if (!graphemes || line.length <= PREVIEW_COLS) return line;
    let count = 0;
    let end = 0;
    for (const { index } of graphemes.segment(line)) {
      if (++count === PREVIEW_COLS) end = index;
      if (count > PREVIEW_COLS) {
        clipped = true;
        return line.slice(0, end) + "…";
      }
    }
    return line;
  });
  return { lines, total: all.length, clipped };
}

/** The program asked for bracketed paste and the terminal honours it. */
const bracketedOn = (term: Terminal) => term.modes.bracketedPasteMode && term.options.ignoreBracketedPasteMode !== true;

interface Guard {
  host: HTMLElement;
  /** the confirm open on this terminal, and what closes it */
  open: { el: HTMLElement; close: () => void } | null;
}
const guards = new WeakMap<Terminal, Guard>();
const targets = new WeakMap<HTMLElement, () => object | undefined>();

/** A session may keep its xterm while replacing the program running in it. */
export function setPasteTarget(host: HTMLElement, read: () => object | undefined): void {
  targets.set(host, read);
}

function active(g: Guard): object | undefined {
  if (document.hidden || !g.host.isConnected || !g.host.getClientRects().length) return;
  const read = targets.get(g.host);
  return read ? read() : g.host;
}

export function dismissPaste(term: Terminal): void {
  guards.get(term)?.open?.close();
}

function untilLeave(close: () => void, inside?: HTMLElement): AbortController {
  const events = new AbortController();
  const options = { capture: true, signal: events.signal };
  const outside = (e: Event) => {
    if (!inside?.contains(e.target as Node)) close();
  };
  document.addEventListener("pointerdown", outside, options);
  document.addEventListener("focusin", outside, options);
  document.addEventListener("keydown", outside, options);
  document.addEventListener("visibilitychange", close, options);
  window.addEventListener("pagehide", close, options);
  window.addEventListener("omher-relay-down", close, options);
  return events;
}

/** A clipboard permission prompt can outlive the gesture that requested the paste. */
export async function readPaste(send: (text: string) => void, denied?: () => void): Promise<void> {
  const events = untilLeave(() => events.abort());
  try {
    const text = await navigator.clipboard.readText();
    if (text && !events.signal.aborted) send(text);
  } catch {
    if (!events.signal.aborted) denied?.();
  } finally {
    events.abort();
  }
}

export function pasteClipboard(term: Terminal): void {
  const g = guards.get(term);
  const target = g && active(g);
  if (!g || !target) return;
  void readPaste((text) => {
    if (guards.get(term) === g && active(g) === target) guardedPaste(term, text);
  });
}

/** Sent on a terminal's element (bubbling) when the person's own keys or paste reach its program: not the terminal's
 *  replies to a program's queries, which also leave through xterm's onData (sessions.ts `keyed`). */
export const TERM_INPUT_EVENT = "omher-term-input";
export const saidInto = (host: HTMLElement | undefined): void => void host?.dispatchEvent(new Event(TERM_INPUT_EVENT, { bubbles: true }));

function ask(term: Terminal, g: Guard, text: string): void {
  // a second paste while one is waiting replaces it
  g.open?.close();
  const { lines, total, clipped } = previewOf(text);
  const el = document.createElement("div");
  el.className = "tpaste";
  el.setAttribute("role", "alertdialog");
  el.dataset.testid = "term-paste-confirm";
  const title = document.createElement("div");
  title.className = "tpaste-t";
  title.textContent = total === 1 ? t("paste.titleOne") : t("paste.title", { n: total });
  const hint = document.createElement("div");
  hint.className = "tpaste-h";
  hint.textContent = t("paste.hint") + (total > 1 && /[\r\n]$/.test(text) ? " " + t("paste.trailing") : "");
  el.setAttribute("aria-label", `${title.textContent} ${hint.textContent}`);
  const pre = document.createElement("pre");
  pre.className = "tpaste-p";
  pre.dataset.testid = "term-paste-preview";
  pre.tabIndex = 0;
  pre.setAttribute("role", "region");
  pre.setAttribute("aria-label", t("paste.preview"));
  const full = typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(NARROW_QUERY).matches;
  if (full) el.classList.add("tpaste-full");
  pre.textContent = full ? text.replace(/\r\n?/g, "\n") : lines.join("\n");
  const row = document.createElement("div");
  row.className = "tpaste-r";
  const btn = (label: string, id: string, primary: boolean) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = primary ? "tpaste-b tpaste-ok" : "tpaste-b";
    b.textContent = label;
    b.dataset.testid = id;
    return b;
  };
  const cancel = btn(t("paste.cancel"), "term-paste-cancel", false);
  const ok = btn(t("paste.ok"), "term-paste-ok", true);
  row.append(cancel, ok);
  el.append(title, hint, pre);
  if (clipped || total > lines.length) {
    const more = document.createElement("button");
    more.type = "button";
    more.className = "tpaste-m";
    more.dataset.testid = "term-paste-more";
    more.textContent = total > lines.length ? t("paste.more", { n: total - lines.length }) : t("paste.full");
    more.addEventListener("click", () => {
      pre.textContent = text;
      more.remove();
      pre.focus();
    });
    el.append(more);
  }
  el.append(row);

  const close = () => {
    if (g.open?.el !== el) return;
    g.open = null;
    el.remove();
  };
  const done = (send: boolean) => {
    if (g.open?.el !== el) return;
    close();
    term.focus();
    // xterm brackets it if the program turned bracketed paste on meanwhile, and makes every line break a CR
    if (!send) return;
    saidInto(g.host);
    asPaste(() => term.paste(text));
  };
  ok.addEventListener("click", () => done(true));
  cancel.addEventListener("click", () => done(false));
  // the keys stay with the confirm: nothing reaches the program, the find shortcut or the app behind it
  el.addEventListener("keydown", (e) => {
    e.stopPropagation();
    // Enter and Space use the focused button's native activation, including Cancel.
    if (composing(e) || (e.repeat && (e.key === "Enter" || e.key === " " || e.key === "Escape"))) {
      e.preventDefault();
    } else if (e.key === "Escape") {
      e.preventDefault();
      done(false);
    } else if (e.key === "Tab") {
      // WebKit can skip buttons in its default tab order. Keep the terminal out of the cycle.
      e.preventDefault();
      const stops = [pre, ...el.querySelectorAll("button")];
      const at = stops.findIndex((item) => item === e.target);
      stops[(at + (e.shiftKey ? -1 : 1) + stops.length) % stops.length].focus();
    }
  });
  el.addEventListener("mousedown", (e) => e.stopPropagation());
  g.open = { el, close };
  g.host.appendChild(el);
  ok.focus();
}

/** Paste `text` into `term`: at once, or after the person confirms (see the top of this file). */
export function guardedPaste(term: Terminal, text: string): void {
  if (!text) return;
  const g = guards.get(term);
  if (!g || !needsConfirm(text, bracketedOn(term), readTermSettings().confirmPaste)) {
    saidInto(g?.host);
    asPaste(() => term.paste(text));
    return;
  }
  ask(term, g, text);
}

/** Put the guard in front of xterm's own paste for `term` (open, inside `host`). Returns what undoes it. */
export function attachPasteGuard(term: Terminal, host: HTMLElement): () => void {
  const g: Guard = { host, open: null };
  guards.set(term, g);
  const paste = (e: ClipboardEvent) => {
    const dt = e.clipboardData;
    // files (a picture) are the session view's; xterm takes text only
    if (!dt || dt.files.length) return;
    const text = dt.getData("text/plain");
    if (text && !needsConfirm(text, bracketedOn(term), readTermSettings().confirmPaste)) saidInto(host);
    if (!text || !needsConfirm(text, bracketedOn(term), readTermSettings().confirmPaste)) return;
    e.preventDefault();
    e.stopPropagation();
    ask(term, g, text);
  };
  host.addEventListener("paste", paste, true);
  return () => {
    host.removeEventListener("paste", paste, true);
    g.open?.close();
    if (guards.get(term) === g) guards.delete(term);
  };
}
