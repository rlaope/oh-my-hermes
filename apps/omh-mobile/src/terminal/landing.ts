// The terminal's screen as glyphs to land on (the splash's target). The counterpart of Omalauncher's
// NativeTerminalView.kt `screenText()` (MIT, Simon Schubert and contributors; see THIRD_PARTY_NOTICES.md): every
// visible, non-blank cell with its position and colour.

import type { IBufferCell, Terminal } from "@xterm/xterm";
import { MAX_LANDING, type Landing, type LandingGlyph } from "../splash/LaunchSplash";
import { paletteColor, TERM_THEME } from "./theme";

const hex6 = (n: number) => `#${n.toString(16).padStart(6, "0")}`;

function fgOf(cell: IBufferCell): string {
  if (cell.isInverse()) {
    if (cell.isBgDefault()) return TERM_THEME.background!;
    if (cell.isBgRGB()) return hex6(cell.getBgColor());
    return paletteColor(cell.getBgColor());
  }
  if (cell.isFgDefault()) return TERM_THEME.foreground!;
  if (cell.isFgRGB()) return hex6(cell.getFgColor());
  const i = cell.getFgColor();
  // xterm draws bold text in the bright colours by default
  return paletteColor(cell.isBold() && i < 8 ? i + 8 : i);
}

/** Does the visible screen hold anything but blanks. */
export function screenHasContent(term: Terminal): boolean {
  const buf = term.buffer.active;
  for (let row = 0; row < term.rows; row++) {
    const line = buf.getLine(buf.viewportY + row);
    if (line && line.translateToString(true).trim() !== "") return true;
  }
  return false;
}

let probe: CanvasRenderingContext2D | null = null;

/** Where a row's text baseline sits below its top: CSS puts the font's ascent+descent in the middle of the line. */
function baselineOffset(fontFamily: string, fontSize: number, cellHeight: number): number {
  probe ??= document.createElement("canvas").getContext("2d");
  if (!probe) return cellHeight * 0.8;
  probe.font = `${fontSize}px ${fontFamily}`;
  const m = probe.measureText("M");
  const asc = m.fontBoundingBoxAscent ?? fontSize * 0.8;
  const desc = m.fontBoundingBoxDescent ?? fontSize * 0.2;
  return (cellHeight - (asc + desc)) / 2 + asc;
}

/** The visible screen of `term`, in CSS px relative to `box` (the splash canvas' box). */
export function captureLanding(term: Terminal, box: HTMLElement): Landing {
  const fontFamily = term.options.fontFamily ?? "monospace";
  const fontSize = term.options.fontSize ?? 13;
  const screen = term.element?.querySelector(".xterm-screen") as HTMLElement | null;
  const glyphs: LandingGlyph[] = [];
  if (!screen || term.cols === 0 || term.rows === 0) return { fontFamily, textSize: fontSize, cellWidth: 8, glyphs };
  const sr = screen.getBoundingClientRect();
  const br = box.getBoundingClientRect();
  const cellWidth = sr.width / term.cols;
  const cellHeight = sr.height / term.rows;
  const ox = sr.left - br.left;
  const oy = sr.top - br.top;
  const base = baselineOffset(fontFamily, fontSize, cellHeight);
  const buf = term.buffer.active;
  let cell: IBufferCell | undefined;
  for (let row = 0; row < term.rows && glyphs.length < MAX_LANDING; row++) {
    const line = buf.getLine(buf.viewportY + row);
    if (!line) continue;
    for (let col = 0; col < term.cols && glyphs.length < MAX_LANDING; col++) {
      cell = line.getCell(col, cell);
      if (!cell || cell.getWidth() === 0 || cell.isInvisible()) continue;
      const text = cell.getChars();
      if (!text || text === " ") continue;
      glyphs.push({ left: ox + col * cellWidth, baseline: oy + row * cellHeight + base, text, color: fgOf(cell) });
    }
  }
  return { fontFamily, textSize: fontSize, cellWidth, glyphs };
}
