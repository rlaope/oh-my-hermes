// How a SESSIONS terminal looks: the xterm options a terminal is made with, and the same look applied again to
// a terminal that is already open (a theme switch, a changed setting).
import type { ITerminalOptions, ITheme, Terminal } from "@xterm/xterm";
import type { TermContrast } from "./settings";
import { brightIsBrighter, isLightBackground, themeBorder, type TermLook } from "./themes";
import { finderOf } from "./engine-find";
import { BUNDLED_FAMILIES } from "./fonts";
import { backdropFor } from "./backdrop";

const appMono = () => (typeof document === "undefined" ? "" : getComputedStyle(document.documentElement).getPropertyValue("--mono").trim()) || "monospace";

/** Orca's floors: 4.5:1 keeps white ANSI text readable on a light background; 3:1 on a dark one lifts text that
 *  sits near the background without washing out saturated colours. */
export const LIGHT_BG_MIN_CONTRAST = 4.5;
export const DARK_BG_MIN_CONTRAST = 3;

/** xterm's `minimumContrastRatio` for a theme background: `auto` goes by the background's luminance (not by the
 *  app theme: either pick may be a light or a dark theme), `high` is 4.5 everywhere, `theme` is 1 (no change). */
export function termContrast(background: string | undefined, c: TermContrast): number {
  if (c === "theme") return 1;
  if (c === "high") return LIGHT_BG_MIN_CONTRAST;
  return isLightBackground(background) ? LIGHT_BG_MIN_CONTRAST : DARK_BG_MIN_CONTRAST;
}

const GENERIC = new Set(["monospace", "ui-monospace", "serif", "sans-serif", "ui-serif", "ui-sans-serif", "system-ui", "cursive", "fantasy"]);

/** The person's fonts first, then the bundled JetBrains Mono and Symbols Nerd Font Mono (fonts.ts), then omher's
 *  monospace stack (a name that is not installed falls through). Each name is written quoted, whatever quotes it was
 *  typed with, so a half-typed list is still valid CSS. */
export function termFont(family: string, mono: string = appMono()): string {
  const names = family
    .split(",")
    .map((n) => n.replace(/['"]/g, "").trim().replace(/\s+/g, " "))
    .filter(Boolean);
  const all = [...names, ...BUNDLED_FAMILIES.filter((b) => !names.some((n) => n.toLowerCase() === b.toLowerCase()))];
  return `${all.map((n) => (GENERIC.has(n.toLowerCase()) ? n.toLowerCase() : `"${n}"`)).join(", ")}, ${mono}`;
}

/** The options a new terminal starts with. */
export function termOptions(own: ITheme, s: TermLook): ITerminalOptions {
  const backdrop = backdropFor(own, s);
  const theme = backdrop?.theme ?? own;
  return {
    // with a gradient or a picture behind the terminals xterm draws no background of its own (backdrop.ts)
    ...(backdrop ? { allowTransparency: true } : {}),
    fontFamily: termFont(s.fontFamily),
    fontSize: s.fontSize,
    lineHeight: s.lineHeight,
    cursorStyle: s.cursorStyle,
    // without the keyboard a block cursor is an outline; a bar or an underline keeps its shape (an outline
    // around either reads as a block)
    cursorInactiveStyle: s.cursorStyle === "block" ? "outline" : s.cursorStyle,
    cursorBlink: s.cursorBlink,
    // the engine's add-ons (Unicode widths) register through xterm's proposed API
    allowProposedApi: true,
    scrollback: s.scrollback,
    // text colours near the background are lifted; dim (SGR 2) text is not held to this (xterm halves its target)
    minimumContrastRatio: termContrast(theme.background, s.contrast),
    // bold text takes the theme's bright colour, as most terminals draw it, unless the theme keeps other colours
    // in its bright slots (Solarized: greys), where bold text keeps its own colour
    drawBoldTextInBrightColors: brightIsBrighter(theme),
    macOptionIsMeta: s.optionIsMeta,
    // Option+drag selects even while a program reports the mouse (vim, tmux, htop)
    macOptionClickForcesSelection: true,
    // a glyph a font draws wider than its cell (ambiguous-width symbols) is squeezed into it by the GPU renderer
    rescaleOverlappingGlyphs: true,
    // a program that asks for the Kitty keyboard protocol gets it; one that does not keeps the legacy bytes
    vtExtensions: { kittyKeyboard: s.kittyKeys },
    theme,
  };
}

/** The GPU renderer's options: box drawing, blocks, braille and Powerline/Nerd symbols are drawn by the renderer to
 *  fill their cell exactly (no gaps between rows at any line height), not taken from the font. */
export const GPU_OPTIONS = { customGlyphs: true } as const;

const SNAPPED = Symbol("omher.snappedBlocks");
type SnapCtx = Pick<CanvasRenderingContext2D, "fillRect"> & { [SNAPPED]?: true };
type GpuInside = { _renderer?: { _charAtlas?: { _tmpCtx?: SnapCtx } } };

/** The GPU renderer draws a block element (U+2580-259F: halves, quadrants, eighths; and the legacy-computing octants)
 *  as rectangles at eighths of its cell, on a scratch canvas it then copies into its glyph atlas. A cell an odd number
 *  of device px wide (the default 13 px font: 7 px at 1x, 15 at 2x) puts a half on half a pixel, where the two
 *  rectangles that meet each cover it by half: a solid run of blocks (Claude Code's mascot) shows a darker column
 *  there. Every rectangle filled on that scratch canvas is snapped to whole device pixels instead (never thinner than
 *  one), so the parts of a cell, and the cells beside it, tile exactly at any font size and pixel ratio. Text is drawn
 *  with `fillText` and keeps its own shapes. The add-on has no hook for this: its own fields are read, and when they
 *  are not there (another xterm version) nothing changes. Called again whenever its atlas changes (one per font, size
 *  and theme, shared by terminals alike); a canvas snapped once is left as it is. True when it snapped one now (glyphs
 *  the atlas already holds were drawn before: its owner clears them). */
export function snapBlockGlyphs(addon: object): boolean {
  const ctx = (addon as GpuInside)._renderer?._charAtlas?._tmpCtx;
  if (!ctx || typeof ctx.fillRect !== "function" || ctx[SNAPPED]) return false;
  const fill = ctx.fillRect.bind(ctx);
  ctx.fillRect = (x: number, y: number, w: number, h: number) => {
    const x0 = Math.round(x);
    const y0 = Math.round(y);
    const x1 = w > 0 ? Math.max(x0 + 1, Math.round(x + w)) : x0;
    const y1 = h > 0 ? Math.max(y0 + 1, Math.round(y + h)) : y0;
    fill(x0, y0, x1 - x0, y1 - y0);
  };
  ctx[SNAPPED] = true;
  return true;
}

type Rects = { renderBackgrounds?: () => void; _bgFloat?: ArrayLike<number>; _updateRectangle?: (v: { attributes: Float32Array }, offset: number, fg: number, bg: number, ...at: number[]) => void; [SEEN]?: true };
type GpuRects = { _renderer?: { _rectangleRenderer?: { value?: Rects } } };
type GpuBlend = { _renderer?: { _gl?: WebGL2RenderingContext } };
/** The GPU renderer blends a letter's opacity as if it were a colour too, so on a clear background it is counted twice:
 *  half-strength text is laid over the gradient or picture as a quarter, and nearly gone on a light one. The opacity
 *  adds up as it should with the usual pair for it. Without the add-on's field nothing changes. */
export function trueOpacity(addon: object): void {
  const gl = (addon as GpuBlend)._renderer?._gl;
  if (typeof gl?.blendFuncSeparate === "function") gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
}
/** The GPU renderer never clears its canvas: the browser does, once it has shown what was drawn. Two drawings before
 *  that lie on each other, and on a clear background the first one stays to be seen: a picture's theme is drawn on its
 *  plain colour until the picture is read, and that colour then hid the picture until something else was drawn. Each
 *  drawing (the backgrounds come first) starts on an empty canvas instead. Without the add-on's fields nothing changes. */
export function emptyCanvas(addon: object): void {
  const gl = (addon as GpuBlend)._renderer?._gl;
  const rects = (addon as GpuRects)._renderer?._rectangleRenderer?.value;
  const draw = rects?.renderBackgrounds;
  if (!rects || typeof draw !== "function" || typeof gl?.clear !== "function") return;
  rects.renderBackgrounds = function () {
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    draw.call(this);
  };
}
const SEEN = Symbol("omher.seeThroughCells");
/** xterm's cell words: the inverse bit of the foreground, and the bits that say where a colour comes from (0: default). */
const INVERSE = 0x4000000;
const COLOUR_KIND = 0x3000000;

/** The GPU renderer keeps a cell's dim, italic and underline marks in the same number as its background, and fills a
 *  rectangle behind every cell where that number is not 0. With no background of its own such a cell gets the
 *  terminal's, always opaque: over a gradient or a picture (backdrop.ts) dim text sits in a box, where a plain cell
 *  shows the picture. Those rectangles take the opacity of the terminal's own background instead: clear over a
 *  gradient or a picture, and 1 without one, which is what the add-on writes. A cell with a colour of its own, a
 *  selected one and an inverse one stay filled. As with `snapBlockGlyphs` the add-on's own fields are read, and when
 *  they are not there nothing changes. */
export function seeThroughCells(addon: object): void {
  const rects = (addon as GpuRects)._renderer?._rectangleRenderer?.value;
  const fill = rects?._updateRectangle;
  if (!rects || typeof fill !== "function" || typeof rects._bgFloat?.[3] !== "number" || rects[SEEN]) return;
  rects._updateRectangle = function (v, offset, fg, bg, ...at) {
    fill.call(this, v, offset, fg, bg, ...at);
    if (!(fg & INVERSE) && !(bg & COLOUR_KIND)) v.attributes[offset + 7] = this._bgFloat?.[3] ?? 1;
  };
  rects[SEEN] = true;
}

/** The space around a terminal for a padding setting: the setting is the left side; the top, the bottom and the
 *  right (where the scrollbar already stands off the text) keep the proportions omher's terminal always had. */
const TERM_PAD_VAR = "--term-pad";
/** The picked theme's background, so the space around the terminal is the terminal's colour, not the page's. */
const TERM_BG_VAR = "--term-bg";
/** The gradient or picture behind the terminals (Settings › Terminal › Background), as a CSS `background`; the
 *  attribute is on the box that draws it (the preview) or on the page (sessions.css). Neither is there without one. */
const BACKDROP_VAR = "--term-backdrop";
const BACKDROP_ATTR = "data-term-backdrop";
function drawBackdrop(el: HTMLElement, css: string | undefined): void {
  if (css === undefined) {
    if (!el.hasAttribute?.(BACKDROP_ATTR)) return;
    el.removeAttribute(BACKDROP_ATTR);
    el.style.removeProperty(BACKDROP_VAR);
  } else if (el.style.getPropertyValue(BACKDROP_VAR) !== css) {
    el.style.setProperty(BACKDROP_VAR, css);
    el.setAttribute(BACKDROP_ATTR, "");
  }
}
/** The pane border an edited theme sets (split dividers; the Settings preview's frame); unset: the page's line. */
export const TERM_BORDER_VAR = "--term-border";

type DevWindow = { __omherTerms?: Set<Terminal> };
/** e2e reads the terminals (their real options and size) through this; a release build has no such thing. A
 *  disposed terminal (xterm takes its element out of its parent) drops out at the next look. */
function expose(term: Terminal): void {
  if (!import.meta.env?.DEV || typeof window === "undefined") return;
  const set = ((window as unknown as DevWindow).__omherTerms ??= new Set());
  for (const t of set) if (t !== term && !t.element?.parentNode) set.delete(t);
  set.add(term);
}

/** The look again, on an open terminal. Scrollback too: xterm resizes the buffer when the option is set, keeping
 *  the rows it has when the limit grows and the newest ones when it shrinks (the older ones are gone for good). */
export function applyLook(term: Terminal, theme: ITheme, s: TermLook): void {
  const next = termOptions(theme, s);
  const backdrop = backdropFor(theme, s);
  const o = term.options;
  // before the theme too: the glyphs are drawn for one or the other
  if (!!o.allowTransparency !== !!next.allowTransparency) o.allowTransparency = !!next.allowTransparency;
  // before the theme: setting the theme is what redraws the rows
  o.drawBoldTextInBrightColors = next.drawBoldTextInBrightColors;
  o.theme = next.theme;
  o.fontFamily = next.fontFamily;
  o.fontSize = next.fontSize;
  o.lineHeight = next.lineHeight;
  o.cursorStyle = next.cursorStyle;
  o.cursorInactiveStyle = next.cursorInactiveStyle;
  o.cursorBlink = next.cursorBlink;
  o.scrollback = next.scrollback;
  o.minimumContrastRatio = next.minimumContrastRatio;
  o.macOptionIsMeta = next.macOptionIsMeta;
  // the protocol switch reaches open terminals: off, a program that turned it on gets the legacy bytes again
  o.vtExtensions = next.vtExtensions;
  // the box the terminal sits in: a session's (sessions.css) or the Settings preview's; both read these two
  const wrap = term.element?.closest<HTMLElement>(".term-wrap, .term-pv");
  if (wrap) {
    wrap.style.setProperty(TERM_PAD_VAR, `${s.padding}px`);
    const surface = backdrop?.solid ?? theme.background;
    if (surface) wrap.style.setProperty(TERM_BG_VAR, surface);
    else wrap.style.removeProperty(TERM_BG_VAR);
    const border = themeBorder(theme);
    // a session's terminal sets it for the whole page: the dividers between panes are outside any one terminal
    const at = wrap.classList?.contains("term-wrap") && typeof document !== "undefined" ? [wrap, document.documentElement] : [wrap];
    for (const el of at) {
      if (border) el.style.setProperty(TERM_BORDER_VAR, border);
      else el.style.removeProperty(TERM_BORDER_VAR);
    }
    // one picture behind every pane of a split: the page holds it for the sessions, the preview its own
    drawBackdrop(at[at.length - 1], backdrop?.css);
  }
  // find's highlights are the theme's colours
  finderOf(term)?.restyle();
  expose(term);
}
