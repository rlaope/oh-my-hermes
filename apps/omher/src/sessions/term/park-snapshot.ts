// xterm's serializer builds a string one cell at a time. Keep only a small part of that string tree alive
// while parking a long scrollback. xterm still serializes every cell and emits the final modes and cursor.
import type { SerializeAddon } from "@xterm/addon-serialize";
import type { IBuffer, IBufferCell, Terminal } from "@xterm/xterm";

const utf8 = new TextEncoder();
const BLOCK_ROWS = 128;

/** The add-on starts a range with default attributes. A hard line break after default text needs exactly
 *  CRLF between ranges. Never cut a wrap, a run of styled text, or a background colour carried by scrolling.
 *  For the first screenful of each range xterm assumes the erased background starts out default. */
function canCut(buffer: IBuffer, row: number, cols: number, rows: number, cell: IBufferCell): boolean {
  if (buffer.getLine(row)?.isWrapped !== false) return false;
  const prev = buffer.getLine(row - 1);
  if (!prev) return false;
  for (let x = cols - 1; ; x--) {
    if (x < 0 || !prev.getCell(x, cell) || !cell.isAttributeDefault()) return false;
    if (cell.getWidth() && cell.getChars()) break;
  }
  for (let y = row; y < row + rows; y++) {
    if (!buffer.getLine(y)?.getCell(cols - 1, cell) || !cell.getWidth() || !cell.isBgDefault()) return false;
  }
  return true;
}

export function parkSnapshot(term: Terminal, ser: SerializeAddon, suffix: string): Uint8Array {
  const normal = term.buffer.normal;
  const { cols, rows } = term;
  const scrollback = normal.length - rows;
  // The add-on restores the current SGR attributes after *every* range. Use its single pass if a range
  // would change them, xterm's internals are unfamiliar, or its reference cell has a coloured background.
  type Core = { _inputHandler?: { _curAttrData?: { isAttributeDefault?(): boolean } } };
  const attrs = (term as unknown as { _core?: Core })._core?._inputHandler?._curAttrData;
  if (scrollback <= BLOCK_ROWS || typeof attrs?.isAttributeDefault !== "function" || !attrs.isAttributeDefault() || !normal.getLine(0)?.getCell(0)?.isBgDefault()) {
    return utf8.encode(ser.serialize() + suffix);
  }

  const cell = normal.getNullCell();
  const parts: Uint8Array[] = [];
  let start = 0;
  // Leave at least one line of scrollback for the last pass. xterm trims trailing blank lines otherwise.
  for (let row = BLOCK_ROWS; row < scrollback; row += BLOCK_ROWS) {
    // A wrapped line may straddle the boundary. Try the next line too, or keep the block with its successor.
    if (!canCut(normal, row, cols, rows, cell)) {
      if (row + 1 >= scrollback || !canCut(normal, row + 1, cols, rows, cell)) continue;
      row++;
    }
    const text = ser.serialize({ range: { start, end: row - 1 }, excludeAltBuffer: true, excludeModes: true });
    parts.push(utf8.encode(text + "\r\n"));
    start = row;
  }
  if (!start) return utf8.encode(ser.serialize() + suffix);
  parts.push(utf8.encode(ser.serialize({ scrollback: scrollback - start }) + suffix));
  const snapshot = new Uint8Array(parts.reduce((total, part) => total + part.length, 0));
  let offset = 0;
  for (const part of parts) {
    snapshot.set(part, offset);
    offset += part.length;
  }
  return snapshot;
}
