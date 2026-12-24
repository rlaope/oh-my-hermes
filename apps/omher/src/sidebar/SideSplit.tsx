// BOTS | TERMINALS: the line between the two regions is a handle (spacing, 2026-11-16). Auto (nothing saved) is the
// sidebar's own layout: each region takes what its rows need and they share the rest. Dragging sets BOTS' share of
// the two regions' height, kept on this computer (`omher.side.split`); each region keeps at least SPLIT_MIN px.
// Double-click goes back to auto. Arrow keys move it by SPLIT_STEP px.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { t } from "../i18n";
import { leastHeight, regionRoom } from "./autoSplit";
import { CUE_PX } from "./edgeFade";

export const SPLIT_KEY = "omher.side.split";
export const SPLIT_MIN = 120;
export const SPLIT_STEP = 16;
/** The open bot's threads a saved share always leaves room for (when the sidebar has it). */
export const OPEN_ROWS = 3;

/** BOTS' share of `total` px when it is to be `bots` px tall, each region at least `min` px (a total too small for
 *  both halves splits it evenly). */
export function clampSplit(total: number, bots: number, min = SPLIT_MIN): number {
  if (total <= 0) return 0.5;
  if (total < 2 * min) return 0.5;
  return Math.min(total - min, Math.max(min, bots)) / total;
}

/** The px BOTS needs to show the open bot's row and up to OPEN_ROWS of its threads: the region's head above its list
 *  (`head`), the rows from the bot row's top to the last of those threads' bottom (`span`), and the chevron's band.
 *  Never more than leaves TERMINALS its SPLIT_MIN of `room` (the two regions together); 0 when there is no bot row. */
export function openBotRoom(head: number, span: number, room: number, min = SPLIT_MIN): number {
  if (span <= 0) return 0;
  return Math.max(0, Math.min(Math.ceil(head + span + CUE_PX), room - min));
}

/** The least height of each region when they have `room` px between them: SPLIT_MIN, or half of a lower room. */
export function splitMin(room: number): number {
  return Math.min(SPLIT_MIN, Math.max(0, Math.floor(room / 2)));
}

/** The least heights a saved share keeps, `[BOTS, TERMINALS]`: splitMin, and for BOTS openBotRoom measured (the selected
 *  bot's row and its first OPEN_ROWS thread rows). Read again as rows come and go and as the sidebar or a part of it
 *  resizes. The room is what the window has with Rooms at its least height, not what the two regions take now: their
 *  own minimums would hold that up, and in a short window push the footer out of it. `shown`: changes when the regions are
 *  drawn anew (another sidebar tab, the phone's drawer). */
export function useSplitMins(bots: Sec, terms: Sec, list: Sec, bot: string | null, shown = ""): readonly [number, number] {
  const [open, setPx] = useState(0);
  const [min, setMin] = useState(SPLIT_MIN);
  useLayoutEffect(() => {
    const sec = bots.current;
    const term = terms.current;
    const side = sec?.parentElement;
    const el = list.current;
    if (!sec || !term || !side || !el) {
      setPx(0);
      setMin(SPLIT_MIN);
      return;
    }
    const read = () => {
      const room = regionRoom(sec, term, leastHeight);
      const least = splitMin(room);
      setMin(least);
      if (!bot) return setPx(0);
      const row = el.querySelector<HTMLElement>(`[data-testid="bot-${CSS.escape(bot)}"]`);
      const wrap = row?.closest(".bot-w");
      if (!row || !wrap) return setPx(0);
      const rows = [...wrap.querySelectorAll<HTMLElement>(".th-tree > .th-row")].slice(0, OPEN_ROWS);
      const top = row.getBoundingClientRect().top;
      const bottom = (rows[rows.length - 1] ?? row).getBoundingClientRect().bottom;
      const head = el.getBoundingClientRect().top - sec.getBoundingClientRect().top;
      setPx(openBotRoom(head, bottom - top, room, least));
    };
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(read) : null;
    const watch = () => {
      ro?.observe(side);
      for (const c of side.children) if (c !== sec && c !== term) ro?.observe(c);
    };
    read();
    watch();
    const mo =
      typeof MutationObserver === "function"
        ? new MutationObserver((recs) => {
            if (recs.some((r) => r.target === side)) watch();
            read();
          })
        : null;
    mo?.observe(el, { childList: true, subtree: true });
    mo?.observe(side, { childList: true });
    return () => {
      ro?.disconnect();
      mo?.disconnect();
    };
  }, [bots, terms, list, bot, shown]);
  return [Math.max(min, open), min];
}

/** The saved share, or null (auto) when none or not a number between 0 and 1. */
export function readSplit(raw: string | null): number | null {
  const n = raw === null ? NaN : Number(raw);
  return Number.isFinite(n) && n > 0 && n < 1 ? n : null;
}

function load(): number | null {
  try {
    return readSplit(localStorage.getItem(SPLIT_KEY));
  } catch {
    return null;
  }
}
function save(share: number | null) {
  try {
    if (share === null) localStorage.removeItem(SPLIT_KEY);
    else localStorage.setItem(SPLIT_KEY, String(Math.round(share * 1000) / 1000));
  } catch {
    /* no storage */
  }
}

type Sec = RefObject<HTMLElement | null>;

/** The two regions' styles for the saved share (none in auto) and the handle's actions. `mins`: the least height each
 *  keeps under a saved share (useSplitMins). */
export function useSideSplit(bots: Sec, terms: Sec, mins: readonly [number, number] = [SPLIT_MIN, SPLIT_MIN]) {
  const [share, setShare] = useState<number | null>(load);
  const stopDrag = useRef<(() => void) | null>(null);
  useEffect(() => () => stopDrag.current?.(), []);
  const heights = () => [bots.current?.getBoundingClientRect().height ?? 0, terms.current?.getBoundingClientRect().height ?? 0] as const;
  // the window has no room for both minimums (useSplitMins halves it): the line cannot move, so the saved share stays.
  // Not told from the regions' heights, which are as low in a tall window with short lists
  const fixed = mins[1] < SPLIT_MIN;
  const onDrag = useCallback(
    (e: PointerEvent<HTMLElement>) => {
      if (e.button !== 0) return;
      e.preventDefault();
      stopDrag.current?.();
      const target = e.currentTarget;
      const pid = e.pointerId;
      try {
        target.setPointerCapture?.(pid);
      } catch {
        /* synthetic or detached pointer */
      }
      const [hb, ht] = heights();
      const y0 = e.clientY;
      const total = hb + ht;
      let last: number | null = null;
      const finish = (commit: boolean) => {
        removeEventListener("pointermove", move);
        removeEventListener("pointerup", onUp);
        removeEventListener("pointercancel", onCancel);
        removeEventListener("blur", onBlur);
        target.removeEventListener("lostpointercapture", onLost);
        try {
          if (target.hasPointerCapture?.(pid)) target.releasePointerCapture(pid);
        } catch {
          /* already released */
        }
        document.body.classList.remove("side-resizing");
        stopDrag.current = null;
        if (commit && last !== null) save(last);
      };
      const move = (ev: globalThis.PointerEvent) => {
        if (ev.pointerId !== pid) return;
        if (ev.pointerType === "mouse" && (ev.buttons & 1) === 0) {
          finish(true);
          return;
        }
        if (fixed) return;
        last = clampSplit(total, hb + ev.clientY - y0);
        setShare(last);
      };
      const onUp = (ev: globalThis.PointerEvent) => {
        if (ev.pointerId === pid) finish(true);
      };
      const onCancel = (ev: globalThis.PointerEvent) => {
        if (ev.pointerId === pid) finish(false);
      };
      const onBlur = () => finish(true);
      const onLost = (ev: globalThis.PointerEvent) => {
        if (ev.pointerId === pid) finish(true);
      };
      stopDrag.current = () => finish(false);
      document.body.classList.add("side-resizing");
      addEventListener("pointermove", move);
      addEventListener("pointerup", onUp);
      addEventListener("pointercancel", onCancel);
      addEventListener("blur", onBlur);
      target.addEventListener("lostpointercapture", onLost);
    },
    [fixed],
  );
  const reset = useCallback(() => {
    save(null);
    setShare(null);
  }, []);
  const onKey = useCallback((e: KeyboardEvent<HTMLElement>) => {
    const d = e.key === "ArrowUp" ? -SPLIT_STEP : e.key === "ArrowDown" ? SPLIT_STEP : 0;
    if (!d) return;
    e.preventDefault();
    const [hb, ht] = heights();
    if (fixed) return;
    const next = clampSplit(hb + ht, hb + d);
    save(next);
    setShare(next);
  }, [fixed]);
  const style = (grow: number, min: number): CSSProperties => ({ flex: `${grow} 1 0px`, minHeight: min, maxHeight: "none" });
  return {
    share,
    bots: share === null ? undefined : style(share, mins[0]),
    terms: share === null ? undefined : style(1 - share, mins[1]),
    onDrag,
    reset,
    onKey,
  };
}

/** The handle: a thin line with a taller grab band, between BOTS and TERMINALS. */
export function SplitDivider({ share, onDrag, onReset, onKey }: { share: number | null; onDrag: (e: PointerEvent<HTMLElement>) => void; onReset: () => void; onKey: (e: KeyboardEvent<HTMLElement>) => void }) {
  return (
    <div
      className="side-split"
      role="separator"
      aria-orientation="horizontal"
      aria-label={t("side.split")}
      aria-valuenow={share === null ? undefined : Math.round(share * 100)}
      aria-valuemin={0}
      aria-valuemax={100}
      title={t("side.splitTip")}
      tabIndex={0}
      data-testid="side-split"
      data-mode={share === null ? "auto" : "set"}
      onPointerDown={onDrag}
      onDoubleClick={onReset}
      onKeyDown={onKey}
    />
  );
}
