// Logical-line snapshot for mobile touch selection (TerminalSelectOverlay):
// unwraps lines wrapped by narrow phone columns so copied URLs, paths and errors stay intact,
// and optionally loads additional scrollback context above the current viewport.

export interface BufferLineLike {
  isWrapped: boolean;
  translateToString(trimRight?: boolean): string;
}

export interface BufferLike {
  viewportY: number;
  length: number;
  getLine(y: number): BufferLineLike | undefined;
}

export interface SelectSnapshot {
  lines: string[];
  moreAbove: number; // Logical lines frozen above the viewport, not a live buffer offset.
}

export function collectSelectLines(buffer: BufferLike, rows: number, extraAbove = 0): SelectSnapshot {
  const total = Math.max(0, buffer.length);
  if (total === 0 || rows <= 0) return { lines: [], moreAbove: 0 };
  const viewStart = Math.max(0, Math.min(buffer.viewportY, total - 1));
  const viewEnd = Math.min(total - 1, viewStart + rows - 1);
  let start = Math.max(0, viewStart - Math.max(0, extraAbove));
  while (start > 0 && buffer.getLine(start)?.isWrapped) start--;
  let end = viewEnd;
  while (end + 1 < total && buffer.getLine(end + 1)?.isWrapped) end++;
  const lines: string[] = [];
  let moreAbove = 0;
  for (let y = start; y <= end; y++) {
    const line = buffer.getLine(y);
    const nextWrapped = y + 1 < total && !!buffer.getLine(y + 1)?.isWrapped;
    const text = line?.translateToString(!nextWrapped) ?? "";
    if (line?.isWrapped && lines.length > 0) lines[lines.length - 1] += text;
    else lines.push(text);
    if (y === viewStart) moreAbove = lines.length - 1;
  }
  return { lines, moreAbove };
}