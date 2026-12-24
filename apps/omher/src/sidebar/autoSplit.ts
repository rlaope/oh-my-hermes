// BOTS | TERMINALS in auto mode (no divider share saved), sized from what the two lists hold (tidy, 2026-11-16):
// - both fit the room the sidebar has for them: each is as tall as its rows, the rest goes under them (above the footer)
// - else each region ends on a whole row: its list is cut just under a row (plus the chevron's band), never on an
//   expanded folder header or a bot whose threads are open with none of them showing. The smaller region is shown
//   whole when it needs at most AUTO_WHOLE of the room; else the two heights leave as little room unused as they can,
//   near an even split. A plain flex layout split evenly and left a blank band where edgeFade hid a cut row.
// - room the whole-row ends leave unused (more than BAND_MAX: the next whole row would end on an open folder's header,
//   which a region never does) goes to a region that hides rows, so no empty band stands above the footer while rows
//   wait behind the chevron; edgeFade shows its cut row under the fade there.
import { useEffect, type RefObject } from "react";
import { BAND_MAX, cardGive, CUE_PX, CUT_ROWS, isHead } from "./edgeFade";

/** A region as the planner sees it: its height with every row shown, and the heights at which its list ends on a
 *  whole row (each below `need`). */
export interface Region {
  need: number;
  stops: number[];
}

/** The smaller region is shown whole when it needs at most this share of the room. */
export const AUTO_WHOLE = 0.6;
/** Neither region is made shorter than this (or its need, when that is less). */
export const AUTO_MIN = 96;

/** BOTS' and TERMINALS' heights for `room` px: `wholeRows` (each ends on a whole row), then the room it left unused, past
 *  BAND_MAX, handed to a region that still hides rows (TERMINALS first, the region above the footer), never past what
 *  it needs. */
export function planSplit(room: number, b: Region, t: Region, min = AUTO_MIN): [number, number] {
  const [hb, ht] = wholeRows(room, b, t, min);
  const left = room - hb - ht;
  if (room <= 0 || left <= BAND_MAX) return [hb, ht];
  if (ht < t.need) return [hb, Math.min(t.need, ht + left)];
  if (hb < b.need) return [Math.min(b.need, hb + left), ht];
  return [hb, ht];
}

function wholeRows(room: number, b: Region, t: Region, least: number): [number, number] {
  if (room <= 0) return [b.need, t.need];
  if (b.need + t.need <= room) return [b.need, t.need];
  // a room too low for both minimums: half each, so neither is squeezed out
  const min = Math.min(least, Math.floor(room / 2));
  const minB = Math.min(b.need, min);
  const minT = Math.min(t.need, min);
  // where an even split would put BOTS; the smaller one whole when it is small enough
  let aim = Math.min(b.need, Math.max(room / 2, room - t.need));
  if (t.need <= b.need && t.need <= room * AUTO_WHOLE) aim = room - t.need;
  else if (b.need < t.need && b.need <= room * AUTO_WHOLE) aim = b.need;
  const hs = (r: Region) => [...new Set([...r.stops.filter((s) => s < r.need), r.need])].sort((x, y) => x - y);
  // the smaller one fits in AUTO_WHOLE of the room: it is shown whole, the other ends on its last whole row above it
  const small = t.need <= b.need ? "t" : "b";
  const sr = small === "t" ? t : b;
  const big = small === "t" ? b : t;
  if (sr.need <= room * AUTO_WHOLE) {
    const fit = hs(big).filter((h) => h <= room - sr.need && h >= Math.min(big.need, min));
    if (fit.length) {
      const h = fit[fit.length - 1]!;
      return small === "t" ? [h, t.need] : [b.need, h];
    }
  }
  let best: { hb: number; ht: number; score: number } | null = null;
  for (const hb of hs(b)) {
    if (hb < minB || hb > room - minT) continue;
    // TERMINALS: the tallest of its heights that fits under what BOTS leaves
    let ht = -1;
    for (const h of hs(t)) if (h <= room - hb && h > ht) ht = h;
    if (ht < minT) continue;
    const score = room - hb - ht + 0.25 * Math.abs(hb - aim);
    if (!best || score < best.score - 0.01) best = { hb, ht, score };
  }
  if (best) return [best.hb, best.ht];
  // no pair of whole-row ends fits: still keep each region's first row whole when it fits beside the other's minimum
  // (a tall split card in TERMINALS is otherwise cut, and hidden, at once)
  let hb = Math.floor(Math.max(minB, Math.min(room - minT, aim)));
  const first = (r: Region) => hs(r)[0]!;
  if (first(t) > room - hb && first(t) <= room - minB) hb = room - first(t);
  else if (first(b) > hb && first(b) <= room - minT) hb = first(b);
  return [hb, room - hb];
}

/** The list heights at which `list` ends just under a whole row with the chevron's band free (a folder header of an
 *  open folder or a bot with its threads open never ends it). Content coordinates, from the list's top. */
export function listStops(list: HTMLElement): number[] {
  const top = list.getBoundingClientRect().top - list.scrollTop;
  const stops: number[] = [];
  // a split card drawn shorter than its own height (edgeFade caps it to the list) counts at its own height, and so do
  // the rows under it
  let give = 0;
  for (const r of list.querySelectorAll<HTMLElement>(CUT_ROWS)) {
    if (r.matches(".split-card")) give += cardGive(r);
    const box = r.getBoundingClientRect();
    if (box.height === 0) continue;
    if (isHead(r)) continue;
    stops.push(Math.ceil(box.bottom - top + give) + CUE_PX);
  }
  return stops;
}

/** True content height of a scrollable sidebar list, measured solely from its direct children so setting the parent
 *  section's height or crossing the overflow/scrollbar boundary can never feed back through `scrollHeight`. */
function listContentHeight(el: HTMLElement): number {
  let give = 0;
  for (const c of el.querySelectorAll(".split-card")) give += cardGive(c);
  const kids = el.children;
  if (kids.length === 0) return 0;
  const cs = getComputedStyle(el);
  const top = el.getBoundingClientRect().top + parseFloat(cs.borderTopWidth) - el.scrollTop;
  let bottom = top + parseFloat(cs.paddingTop);
  for (const k of kids) {
    const kcs = getComputedStyle(k as HTMLElement);
    if (kcs.position === "absolute" || kcs.position === "fixed" || kcs.display === "none") continue;
    const b = (k as HTMLElement).getBoundingClientRect().bottom + parseFloat(kcs.marginBottom);
    if (b > bottom) bottom = b;
  }
  return Math.ceil(Math.max(0, bottom - top + parseFloat(cs.paddingBottom))) + give;
}

/** A section's height with all of it shown, and its list (the part that scrolls). */
function measure(sec: HTMLElement): { need: number; chrome: number; list: HTMLElement | null } {
  const cs = getComputedStyle(sec);
  let chromeRaw = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth);
  let list: HTMLElement | null = null;
  let listH = 0;
  for (const c of sec.children) {
    const el = c as HTMLElement;
    const ccs = getComputedStyle(el);
    if (ccs.position === "absolute" || ccs.position === "fixed" || ccs.display === "none") continue;
    const m = parseFloat(ccs.marginTop) + parseFloat(ccs.marginBottom);
    if (el.matches(".bot-list, .ss-list")) {
      list = el;
      listH = listContentHeight(el);
      chromeRaw += m;
    } else chromeRaw += el.getBoundingClientRect().height + m;
  }
  const chrome = Math.ceil(chromeRaw);
  return { need: chrome + listH, chrome, list };
}

/** The px BOTS and TERMINALS have between them: the sidebar's height less everything else in it (the footer's auto
 *  margin is free room, not counted). `height`: what another part of the sidebar takes, its height now by default. */
export function regionRoom(b: HTMLElement, t: HTMLElement, height = (el: HTMLElement) => el.getBoundingClientRect().height): number {
  const side = b.parentElement!;
  const scs = getComputedStyle(side);
  let room = side.clientHeight - parseFloat(scs.paddingTop) - parseFloat(scs.paddingBottom);
  for (const c of side.children) {
    const el = c as HTMLElement;
    const ccs = getComputedStyle(el);
    if (ccs.position === "absolute" || ccs.position === "fixed" || ccs.display === "none") continue;
    const own = el === b || el === t;
    room -= (own ? 0 : height(el)) + (el.matches(".side-foot") ? 0 : parseFloat(ccs.marginTop)) + parseFloat(ccs.marginBottom);
  }
  return Math.floor(room);
}

/** What a part of the sidebar takes at the least: Rooms' min-height (it gives way down to that), any other's height. */
export function leastHeight(el: HTMLElement): number {
  return (el.matches(".side-rooms") && parseFloat(getComputedStyle(el).minHeight)) || el.getBoundingClientRect().height;
}

// only the height is inline; `data-auto` turns the flex sizing off in CSS (sessions.css), so the divider's own inline
// flex (React's) is never touched here
function clear(sec: HTMLElement | null) {
  if (sec && sec.dataset.auto) {
    sec.style.height = "";
    delete sec.dataset.auto;
  }
}

/** While `on`, sizes the two sections from their rows (planSplit) and keeps them so as rows and the window change. */
export function useAutoSplit(bots: RefObject<HTMLElement | null>, terms: RefObject<HTMLElement | null>, on: boolean, deps: unknown[] = []) {
  useEffect(() => {
    const b = bots.current;
    const t = terms.current;
    if (!on || !b || !t) {
      clear(b);
      clear(t);
      return;
    }
    const side = b.parentElement!;
    let frame = 0;
    const apply = () => {
      frame = 0;
      // Rooms keeps the height it has, but gives way before BOTS and TERMINALS go under their minimums
      const room = Math.max(regionRoom(b, t), Math.min(regionRoom(b, t, leastHeight), 2 * AUTO_MIN));
      const mb = measure(b);
      const mt = measure(t);
      const region = (m: ReturnType<typeof measure>): Region => ({ need: m.need, stops: m.list ? listStops(m.list).map((s) => s + m.chrome) : [] });
      const [hb, ht] = planSplit(room, region(mb), region(mt));
      for (const [sec, h] of [[b, hb], [t, ht]] as const) {
        const px = `${Math.round(h)}px`;
        if (sec.style.height === px) continue;
        sec.dataset.auto = "1";
        sec.style.height = px;
      }
    };
    const now = () => {
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      apply();
    };
    apply();
    // Apply synchronously when the sidebar or a non-section sibling (e.g. NeedsStrip) resizes, before paint and before
    // any follow-up rAF (such as useRevealBot). Because `b` and `t` are never observed by `ro`, writing their heights
    // inside `now()` cannot feed back into `ro`.
    const ro = new ResizeObserver(now);
    ro.observe(side);
    for (const c of side.children) if (c !== b && c !== t) ro.observe(c);
    const mo = new MutationObserver((recs) => {
      let sideChanged = false;
      let subChanged = false;
      for (const r of recs) {
        if (r.target === side) {
          sideChanged = true;
          for (const n of r.addedNodes) if (n instanceof Element && n !== b && n !== t) ro.observe(n);
        } else if (r.type === "attributes" && r.attributeName === "class") {
          // Only folder fold (.tg.shut) changes vertical row height; hover/active/working class toggles do not.
          if (r.target instanceof Element && r.target.classList.contains("tg")) subChanged = true;
        } else {
          subChanged = true;
        }
      }
      if (sideChanged || subChanged) now();
    });
    mo.observe(side, { childList: true });
    for (const sec of [b, t]) mo.observe(sec, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "data-collapsed", "data-map-h"] });
    return () => {
      cancelAnimationFrame(frame);
      ro.disconnect();
      mo.disconnect();
      clear(b);
      clear(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [on, ...deps]);
}
