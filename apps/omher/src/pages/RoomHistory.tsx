import { memo, useCallback, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { t } from "../i18n";

// Keep page boundaries fixed as messages arrive. Only the pages near the viewport pay
// for Markdown, avatars and controls. The other pages keep their measured block size.
const PAGE = 16;
const THRESHOLD = PAGE * 6;
type Span = { start: number; end: number };
type Bounds = { top: number; bottom: number };

function firstVisible(pages: number, top: number, bounds: (page: number) => Bounds) {
  let lo = 0;
  let hi = pages - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (bounds(mid).bottom <= top) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function roomWindow(pages: number, viewport: Bounds, bounds: (page: number) => Bounds) {
  const lo = firstVisible(pages, viewport.top, bounds);
  let end = lo + 1;
  while (end < pages && bounds(end).top < viewport.bottom) end++;
  // Cover a page on either side, and keep at least two full pages at the tail.
  return { anchor: lo, start: Math.max(0, Math.min(lo - 1, pages - 3)), end: Math.min(pages, end + 1) };
}

type Anchor = { page: Element; top: number; bottom: boolean };

function position(box: HTMLElement, page: Element): Anchor {
  return { page, top: page.getBoundingClientRect().top, bottom: box.scrollHeight - box.clientHeight - box.scrollTop < 1 };
}

type Props = {
  count: number;
  renderRow(index: number): ReactNode;
  initialRow?(): number;
};

export const RoomHistory = memo(function RoomHistory({ count, renderRow, initialRow }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const heights = useRef<{ rows: number; height: number }[]>([]);
  // Retain all initially mounted rows when a short conversation first crosses the threshold.
  const [range, setRange] = useState<Span | null>(() => {
    if (count <= THRESHOLD) return { start: 0, end: THRESHOLD / PAGE + 1 };
    const row = initialRow?.() ?? -1;
    if (row < 0) return null;
    const page = Math.floor(row / PAGE);
    return { start: Math.max(0, page - 1), end: page + 3 };
  });
  // Native Select All only needs the entire transcript while the range is alive.
  // Explicit expansion, Find and keyboard traversal keep it accessible until the room closes.
  const [expanded, setExpanded] = useState<"selection" | "full" | null>(null);
  const pages = Math.ceil(count / PAGE);
  const long = count > THRESHOLD;
  const windowed = long && !expanded;
  const end = !windowed ? pages : Math.min(range?.end ?? pages, pages);
  const start = !windowed ? 0 : Math.max(0, Math.min(range?.start ?? pages, pages - 3));
  const anchor = useRef<Anchor | null>(null);
  const focused = useRef<number | null>(null);
  const reading = useRef<{ row: Element; offset: number; width: number; height: number; scrollTop: number; bottom: boolean } | null>(null);

  const rememberFocus = (list: HTMLElement) => {
    const control = document.activeElement?.closest<HTMLElement>(".rm-history-page");
    focused.current = control && list.contains(control) ? Number(control.dataset.page) : null;
  };

  const showAll = useCallback((selectionOnly = false) => {
    const list = root.current;
    const box = list?.closest<HTMLElement>(".rm-timeline");
    if (!box || !list) return;
    const index = firstVisible(pages, box.getBoundingClientRect().top, (i) => list.children[i].getBoundingClientRect());
    anchor.current = position(box, list.children[index]);
    reading.current = null;
    setExpanded(selectionOnly ? "selection" : "full");
  }, [pages]);

  useLayoutEffect(() => {
    const list = root.current;
    const box = list?.closest<HTMLElement>(".rm-timeline");
    if (!box || !list) return;
    const saved = anchor.current;
    anchor.current = null;
    if (saved?.page.isConnected) {
      // Cover both scroll anchoring engines and WebKit. Only compensate for the
      // displacement still visible after layout, never for a message appended below.
      if (saved.bottom) box.scrollTop = box.scrollHeight;
      else box.scrollTop += saved.page.getBoundingClientRect().top - saved.top;
    }
    if (!long || expanded === "full") return;
    const blocks = list.children;
    const bounds = (i: number) => blocks[i].getBoundingClientRect();
    if (expanded === "selection") {
      const release = () => {
        const selection = window.getSelection();
        if (selection && !selection.isCollapsed) {
          for (let i = 0; i < selection.rangeCount; i++) {
            if (selection.getRangeAt(i).intersectsNode(list)) return;
          }
        }
        // The reader may have scrolled anywhere while copying. Keep the same page
        // at the same offset when earlier rows return to measured placeholders.
        const next = roomWindow(pages, box.getBoundingClientRect(), bounds);
        const saved = position(box, blocks[next.anchor]);
        rememberFocus(list);
        anchor.current = saved;
        setRange(saved.bottom ? null : next);
        setExpanded(null);
      };
      const keep = (event: KeyboardEvent) => {
        if (((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "f") ||
            (event.key === "Tab" && event.target instanceof Node && list.contains(event.target))) {
          flushSync(() => setExpanded("full"));
        }
      };
      document.addEventListener("selectionchange", release);
      window.addEventListener("keydown", keep, true);
      return () => {
        document.removeEventListener("selectionchange", release);
        window.removeEventListener("keydown", keep, true);
      };
    }
    const update = () => {
      if (!box.clientHeight || anchor.current) return;
      const viewport = box.getBoundingClientRect();
      const before = reading.current;
      if (before?.row.isConnected && before.width !== viewport.width) {
        if (before.bottom) box.scrollTop = box.scrollHeight;
        else box.scrollTop += before.row.getBoundingClientRect().top - viewport.top - before.offset;
      } else if (before?.bottom && before.height !== viewport.height && Math.abs(box.scrollTop - before.scrollTop) < 1) {
        // Changing only the composer's height leaves line wrapping intact. Follow a pinned
        // bottom, but never undo a scroll made while the reply bar was opening or closing.
        box.scrollTop = box.scrollHeight;
      }
      const next = roomWindow(pages, viewport, bounds);
      // Keep the first readable row still when a panel changes the column width.
      const rows = blocks[next.anchor].children;
      if (rows.length) {
        const row = rows[firstVisible(rows.length, viewport.top, (i) => rows[i].getBoundingClientRect())];
        reading.current = { row, offset: row.getBoundingClientRect().top - viewport.top,
          width: viewport.width, height: viewport.height, scrollTop: box.scrollTop,
          bottom: box.scrollHeight - box.clientHeight - box.scrollTop < 1 };
      }
      // Do not detach either end of a drag selection, or a control with keyboard focus.
      const selection = window.getSelection();
      if (selection && !selection.isCollapsed && (list.contains(selection.anchorNode) || list.contains(selection.focusNode))) {
        next.start = Math.min(start, next.start);
        next.end = Math.max(end, next.end);
      }
      // A null range follows the tail across appends. Freeze the indices as soon as
      // the reader moves up, even if the same pages still cover the viewport.
      const tail = box.scrollHeight - box.scrollTop - box.clientHeight < 80 &&
        next.end === pages && next.start === pages - 3;
      if (next.start !== start || next.end !== end) {
        rememberFocus(list);
        anchor.current = position(box, blocks[next.anchor]);
        for (let i = start; i < end; i++) heights.current[i] = { rows: blocks[i].childElementCount, height: bounds(i).height };
      } else if (tail === (range === null)) return;
      setRange(tail ? null : next);
    };
    const reveal = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      const target = event.target;
      const editable = target instanceof Element && target.closest("input, textarea, [contenteditable]");
      const shortcut = (event.metaKey || event.ctrlKey) && (key === "f" || (key === "a" && !editable));
      const tab = key === "tab" && !event.metaKey && !event.ctrlKey && !event.altKey;
      if (!shortcut && !(tab && target instanceof Node && list.contains(target))) return;
      // Native find, select-all and tab order need the full transcript before the default action.
      flushSync(() => showAll(key === "a"));
    };
    // A native Edit menu can select the document without sending a keydown.
    const selected = () => {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return;
      const range = selection.getRangeAt(0);
      // Chromium can report containsNode(list, false) as false for a selected ancestor.
      // Require both list boundaries, not just the first and last mounted bubbles. The
      // ancestor check also excludes other trees where comparePoint would throw.
      if (range.commonAncestorContainer.contains(list) &&
          range.comparePoint(list, 0) === 0 && range.comparePoint(list, list.childNodes.length) === 0) {
        flushSync(() => showAll(true));
      }
    };
    box.addEventListener("scroll", update, { passive: true });
    window.addEventListener("keydown", reveal, true);
    document.addEventListener("selectionchange", selected);
    const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    resize?.observe(box);
    return () => {
      box.removeEventListener("scroll", update);
      window.removeEventListener("keydown", reveal, true);
      document.removeEventListener("selectionchange", selected);
      resize?.disconnect();
    };
  }, [long, expanded, start, end, pages, range, showAll]);

  const blocks = [];
  for (let p = 0; p < pages; p++) {
    const first = p * PAGE;
    const rows = Math.min(PAGE, count - first);
    const live = (p >= start && p < end) || focused.current === p;
    const known = heights.current[p];
    // Until a page has been read, reserve one typical line and the inter-row gap.
    const height = known?.rows === rows ? known.height : rows * 84 - 16;
    blocks.push(
      <div className="rm-history-page" data-page={p} key={p} style={live ? undefined : { height }}>
        {live && Array.from({ length: rows }, (_, i) => renderRow(first + i))}
      </div>,
    );
  }
  return (
    <div className="rm-history">
      {windowed && (
        <div className="rm-history-bar">
          <button type="button" className="rm-show-all pg-btn" onClick={() => {
            flushSync(showAll);
            root.current?.focus({ preventScroll: true });
          }}>
            {t("rooms.showHistory")}
          </button>
        </div>
      )}
      <div className="rm-history-pages" ref={root} tabIndex={expanded ? -1 : undefined}>{blocks}</div>
    </div>
  );
});
