// Links in a SESSIONS terminal's output. An http or https address is underlined on hover and opens in the default
// browser on Cmd+click (macOS) or Ctrl+click (Windows, Linux). A plain click does nothing here, so it still selects
// text and a program's own mouse handling is left alone. It opens through the app's one opener (`openExternal`, the
// Tauri `open_external` command: docs/OMHER-BOUNDARY.md rule 22) and only for an address that passes the same rule:
// http or https, no user name or password. Nothing is fetched. Every kind of link follows it: an address found in
// the text (the web-links add-on), an address the program broke across rows of a table cell (engine-cell-links.ts),
// and a hyperlink the program marked itself (OSC 8, `ESC ] 8 ;; url ST`), which xterm would otherwise open through
// its own `confirm()` dialog and `window.open`.
import type { IBufferCell, IDisposable, Terminal } from "@xterm/xterm";
import type { WebLinksAddon } from "@xterm/addon-web-links";
import { openExternal } from "../../lib/openExternal";
import { t } from "../../i18n";
import { cellWrappedLinks, URL_PATTERN, type CellRow } from "./engine-cell-links";

/** The add-on's chunk loads with the first terminal (with xterm), never with the app. */
let linksLoad: Promise<typeof WebLinksAddon> | null = null;
const loadLinks = () =>
  (linksLoad ??= import("@xterm/addon-web-links").then(
    (m) => m.WebLinksAddon,
    (e) => {
      linksLoad = null;
      throw e;
    },
  ));

export const isMacPlatform = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

/** The address to open for a piece of terminal text, or null when the rule says no: only http and https, no user
 *  name or password (`https://good.com@evil.com` style addresses), a host present. */
export function webLinkTarget(text: string): string | null {
  let u: URL;
  try {
    u = new URL(text.trim());
  } catch {
    return null;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  if (u.username || u.password || !u.hostname) return null;
  return u.href;
}

/** Cmd on macOS, Ctrl elsewhere, and no other modifier held. */
export function linkModifier(e: { metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean }, mac: boolean): boolean {
  if (e.altKey || e.shiftKey) return false;
  return mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
}

/** The click on a link: open it when the modifier is held and the address passes the rule, else nothing. */
export function activateLink(event: MouseEvent, text: string, open: (url: string) => Promise<void> = openExternal, mac = isMacPlatform()): boolean {
  if (!linkModifier(event, mac)) return false;
  const url = webLinkTarget(text);
  if (!url) return false;
  void open(url).catch(() => undefined);
  return true;
}

const LINK_WRAP_ROWS = 64;
const rowText = (line: CellRow) => line.cols.map((c) => (c.length === 1 ? c : " ")).join("");

/** The web address under the page point (x, y) of `term`, or null: one the program broke across a table cell's rows
 *  first, then one in the line (its soft-wrapped rows joined). A finger has no Cmd or Ctrl to click it with, so a
 *  press held on it offers it in the terminal's menu (TermMenu.tsx). */
export function linkAt(term: Terminal, x: number, y: number): string | null {
  const screen = term.element?.querySelector(".xterm-screen")?.getBoundingClientRect();
  if (!screen || !(screen.width > 0) || !(screen.height > 0)) return null;
  const col = Math.floor(((x - screen.left) / screen.width) * term.cols);
  const row = term.buffer.active.viewportY + Math.floor(((y - screen.top) / screen.height) * term.rows);
  if (col < 0 || col >= term.cols || row < 0) return null;
  const rows = cellRows(term);
  const piece = cellWrappedLinks(rows, row).find((l) => col >= l.start && col < l.end);
  if (piece) return webLinkTarget(piece.url);
  const here = rows(row);
  if (!here) return null;
  const text = rowText(here);
  // Whitespace ends a URL. If the token still continues at the limit, never offer a partial target.
  const parts = [text];
  let at = col;
  let left = text.slice(0, col);
  let line = here;
  for (let r = row; line.wrapped && !/\s/.test(left); r--) {
    if (!r || row - r >= LINK_WRAP_ROWS) return null;
    const previous = rows(r - 1);
    if (!previous) return null;
    line = previous;
    left = rowText(line);
    parts.push(left);
    at += left.length;
  }
  parts.reverse();
  let right = text.slice(col);
  for (let r = row + 1; !/\s/.test(right); r++) {
    const next = rows(r);
    if (!next?.wrapped) break;
    if (r - row > LINK_WRAP_ROWS) return null;
    right = rowText(next);
    parts.push(right);
  }
  for (const m of parts.join("").matchAll(new RegExp(URL_PATTERN.source, "g"))) {
    if (at >= m.index && at < m.index + m[0].length) return webLinkTarget(m[0]);
  }
  return null;
}

/** Where the hover hint's top edge goes, in page pixels: the hint stands one line clear of the link's line, so
 *  the line right above the link stays readable (the hint covers the ones above that). A link on the first lines
 *  has no room above: the hint goes the same distance below it. */
export function tipTop(pointerY: number, host: HTMLElement, rows: number, tipHeight: number): number {
  const screen = (host.querySelector(".xterm-screen") ?? host).getBoundingClientRect();
  const line = screen.height / Math.max(1, rows);
  if (!(line > 0)) return pointerY - tipHeight - 16;
  const rowTop = screen.top + Math.floor((pointerY - screen.top) / line) * line;
  const above = rowTop - line - tipHeight;
  return above >= screen.top ? above : rowTop + 2 * line;
}

/** One buffer row as `cellWrappedLinks` reads it: each column's text, "" for a wide character's right half. */
export function cellRows(term: Terminal): (y: number) => CellRow | undefined {
  let cell: IBufferCell | undefined;
  return (y) => {
    const line = y < 0 ? undefined : term.buffer.active.getLine(y);
    if (!line) return undefined;
    const cols: string[] = [];
    for (let x = 0; x < line.length; x++) {
      cell = line.getCell(x, cell);
      cols.push(!cell ? " " : cell.getWidth() === 0 ? "" : cell.getChars() || " ");
    }
    return { cols, wrapped: line.isWrapped };
  };
}

/** Links for one terminal; returns what undoes it. */
export function attachLinks(term: Terminal): () => void {
  let gone = false;
  let addon: WebLinksAddon | null = null;
  let tip: HTMLElement | null = null;
  const hide = () => {
    tip?.remove();
    tip = null;
  };
  // the hover hint names the key to hold (xterm's own underline and pointer say it is a link)
  const show = (e: MouseEvent) => {
    const host = term.element;
    if (!host) return;
    hide();
    const r = host.getBoundingClientRect();
    const el = document.createElement("div");
    el.className = "xterm-hover term-linktip";
    el.setAttribute("role", "tooltip");
    el.textContent = t("term.linkHint", { key: isMacPlatform() ? "⌘" : "Ctrl" });
    el.style.left = `${Math.max(0, e.clientX - r.left + 6)}px`;
    host.appendChild(el);
    el.style.top = `${tipTop(e.clientY, host, term.rows, el.offsetHeight) - r.top}px`;
    tip = el;
  };
  // a hyperlink the program marked (OSC 8): the same click rule, the same opener, the same hint. xterm passes only
  // http and https addresses to it (`allowNonHttpProtocols` stays off) and `activateLink` checks the address again.
  term.options.linkHandler = { activate: (e, uri) => void activateLink(e, uri), hover: (e) => show(e), leave: hide };
  // an address the program broke across rows of a table cell or a paragraph (engine-cell-links.ts). Registered
  // before the add-on loads, so xterm prefers it where both link the first piece and drops the add-on's half link.
  let cellLinks: IDisposable | null = null;
  try {
    const rows = cellRows(term);
    cellLinks = term.registerLinkProvider({
      provideLinks: (y, done) => {
        let found: ReturnType<typeof cellWrappedLinks> = [];
        try {
          found = cellWrappedLinks(rows, y - 1);
        } catch {
          // xterm asks the providers in turn with no guard: a throw here would leave the row with no links at all
        }
        done(
          found.length
            ? found.map((l) => ({
                range: { start: { x: l.start + 1, y: l.y + 1 }, end: { x: l.end, y: l.y + 1 } },
                text: l.url,
                activate: (e: MouseEvent, uri: string) => void activateLink(e, uri),
                hover: (e: MouseEvent) => show(e),
                leave: hide,
              }))
            : undefined,
        );
      },
    });
  } catch {
    cellLinks = null; // the add-on's links still work
  }
  void loadLinks().then(
    (Ctor) => {
      if (gone) return;
      addon = new Ctor((e, uri) => void activateLink(e, uri), { hover: (e) => show(e), leave: hide, urlRegex: URL_PATTERN });
      try {
        term.loadAddon(addon);
      } catch {
        addon = null; // no links, the terminal still works
      }
    },
    () => undefined, // the chunk would not load: no links
  );
  return () => {
    gone = true;
    hide();
    try {
      term.options.linkHandler = null;
      cellLinks?.dispose();
      addon?.dispose();
    } catch {
      /* already gone with the terminal */
    }
    addon = null;
  };
}
