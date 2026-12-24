// A sidebar list that scrolls on its own (BOTS, TERMINALS) marks an edge that has more rows past it. `data-more` on the
// list: "below", "above", "both" or nothing; the cue itself is CSS (sessions.css). At the bottom edge the region never
// ends on an empty band (owner, fix5):
// - at its top ("below"): no row is shown cut. The row the region's end would cut (and any row in the cue's band) is
//   hidden whole by a clip on the list, so the chevron sits on empty sidebar; the auto split (autoSplit.ts) sizes the
//   regions so that this hides nothing but the cue's band.
// - scrolled ("both"): the cut row shows, under a soft bottom fade, as in any scrolling list. Hiding it there left its
//   whole height empty above the chevron. The chevron's own band (CUE_PX) is clipped, so it never sits on text.
// - at its top, when hiding the cut row whole would leave more than BAND_MAX empty above the chevron (the next row is
//   an open folder's first card, which the region may not end without, or the region is taller than its last whole
//   row), it takes the scrolled treatment instead (`data-fade`): rows never hide behind the chevron under an empty
//   band.
// At the top edge, a row cut there (only its subtitle under the header) gets the same fade and chevron
// (`data-cut-top`); a reveal (revealBot.ts) first tries to land the edge between two rows.
// The clip is paint only: the list keeps its size, so nothing below it moves. Use the returned callback as the list's
// `ref` (the list can mount after its section, as TERMINALS does with its first session).
import { useCallback, useRef } from "react";

/** The rows that are shown whole or not at all: a bot's own row, a thread row, a folder header, a terminal row, a
 *  TERMINALS split card (its cells and grip are one unit, never cut mid-way). */
export const CUT_ROWS = ".bot-w > .bot, .th-row, .th-fail, .tg-h, .ss-row, .split-card, .bot-list > :not(.bot-w):not(.tg)";
/** The band kept free at a cut bottom edge for the chevron (sessions.css draws it there). */
export const CUE_PX = 14;
/** The most empty space a region may show above its chevron while it hides rows. */
export const BAND_MAX = 12;

/** How many px to hide at the bottom of a list whose box ends at `bottom`: from the top of the first row that would
 *  reach into the cue band, at least the band itself. `rows`: the rows' tops and bottoms. With the list's `top` given,
 *  a cut that would hide every row (a first row taller than the list) hides only the band: the top of that row shows,
 *  and its controls stay reachable, rather than an empty list. */
export function cutBelow(bottom: number, rows: readonly { top: number; bottom: number; head?: boolean }[], band = CUE_PX, top?: number): number {
  // hiding a row from its top can reach into the row above it (a bot row over its first thread): repeat until no
  // shown row reaches past the hidden part's top, and the last row shown is not a `head` (an open folder's header,
  // a bot over its threads) whose rows are all hidden
  let from = bottom - band;
  for (let moved = true; moved; ) {
    moved = false;
    for (const r of rows)
      if (r.bottom > from + 0.5 && r.top < from - 0.5 && r.top < bottom) {
        from = r.top;
        moved = true;
      }
    if (moved) continue;
    let last: (typeof rows)[number] | null = null;
    for (const r of rows) if (r.bottom <= from + 0.5 && r.bottom > (last?.bottom ?? -Infinity)) last = r;
    if (last?.head && rows.some((r) => r.top >= last!.bottom - 0.5 && r.top < bottom)) {
      from = last.top;
      moved = true;
    }
  }
  if (top !== undefined && from <= bottom - band && !rows.some((r) => r.bottom <= from + 0.5 && r.bottom > top + 0.5) && rows.some((r) => r.top < bottom)) return band;
  return Math.max(band, Math.ceil(bottom - from));
}

/** The px a split card is drawn shorter than its own height (`data-map-h`, the saved or dragged one) because the list
 *  caps it to fit (`--sc-cap`, set below). The auto split plans with the cards at their own heights, so a cap never
 *  feeds back into the room TERMINALS is given. */
export function cardGive(card: Element): number {
  const own = Number((card as HTMLElement).dataset.mapH);
  const map = card.querySelector(".sc-map");
  return map && Number.isFinite(own) ? Math.max(0, own - map.getBoundingClientRect().height) : 0;
}

/** The tallest map the first split card in `el` may draw so its whole card, grip and the chevron's band fit the list's
 *  box, or "" (no cap) when the list's rows fit it at their own heights. The saved height is never changed. */
function cardCap(el: HTMLElement): string {
  const cards = el.querySelectorAll<HTMLElement>(".split-card");
  const first = cards[0];
  const map = first?.querySelector(".sc-map");
  if (!first || !map) return "";
  let give = 0;
  for (const c of cards) give += cardGive(c);
  if (el.scrollHeight + give <= el.clientHeight + 1) return "";
  const box = el.getBoundingClientRect();
  const m = map.getBoundingClientRect();
  // the card sits under its folder's header, which may be far down the list: it fits the box once that folder is
  // scrolled to its top (the list's own top band counted for the first folder)
  const groupTop = (first.closest(".tg") ?? first).getBoundingClientRect().top;
  const above = m.top - groupTop + Math.min(Math.max(0, groupTop - box.top + el.scrollTop), 16);
  const below = first.getBoundingClientRect().bottom - m.bottom;
  return `${Math.max(0, Math.floor(el.clientHeight - above - below - CUE_PX))}px`;
}

/** A row that heads others below it (an open folder's header, a bot row over its threads): never the last one shown. */
export const isHead = (r: Element) =>
  (r.matches(".tg-h") && !r.closest(".tg")?.matches(".shut")) || (r.matches(".bot-w > .bot") && !!r.parentElement?.querySelector(".th-tree"));

/** Whether a row stands cut at the list's top edge (`top`): its top above the edge, its bottom below it. */
export function cutAbove(top: number, rows: readonly { top: number; bottom: number }[]): boolean {
  return rows.some((r) => r.top < top - 0.5 && r.bottom > top + 0.5);
}

export function edgeOf(el: { scrollTop: number; clientHeight: number; scrollHeight: number }): "above" | "below" | "both" | null {
  const above = el.scrollTop > 1;
  const below = el.scrollTop + el.clientHeight < el.scrollHeight - 1;
  return above && below ? "both" : above ? "above" : below ? "below" : null;
}

/** The thread rows the bottom edge hides (`end`: where the shown part ends) of the bot whose tree that edge cuts: the
 *  count the chevron names. 0 when the edge falls between bots. */
export function hiddenThreads(end: number, trees: readonly { top: number; rows: readonly { bottom: number }[] }[]): number {
  for (const tr of trees) {
    if (tr.top >= end - 0.5) continue;
    const n = tr.rows.filter((r) => r.bottom > end + 0.5).length;
    if (n) return n;
  }
  return 0;
}

/** `label`: the words the chevron shows for n thread rows of a cut bot hidden below it (set on the list's section as
 *  `data-more-label`); without it the chevron stands alone. */
export function useEdgeFade<T extends HTMLElement>(own?: { current: T | null }, label?: (n: number) => string): (el: T | null) => void {
  const stop = useRef<(() => void) | null>(null);
  return useCallback(
    (el: T | null) => {
      if (own) own.current = el;
      stop.current?.();
      stop.current = null;
      if (!el) return;
      const read = () => {
        // a split card taller than the list gives way first (CSS only, so the rows below are read at the drawn size)
        const cap = cardCap(el);
        if (el.style.getPropertyValue("--sc-cap") !== cap) {
          if (cap) el.style.setProperty("--sc-cap", cap);
          else el.style.removeProperty("--sc-cap");
        }
        const m = edgeOf(el);
        if ((el.dataset.more ?? "") !== (m ?? "")) {
          if (m) el.dataset.more = m;
          else delete el.dataset.more;
        }
        let clip = "";
        let fade = m === "both";
        let end = Infinity;
        // where the clip ends the list
        let shown = Infinity;
        if (m === "below" || m === "both") {
          const box = el.getBoundingClientRect();
          const rows = [...el.querySelectorAll<HTMLElement>(CUT_ROWS)].map((r) => {
            const b = r.getBoundingClientRect();
            return { top: b.top, bottom: b.bottom, head: isHead(r) };
          });
          if (m === "below") {
            const cut = cutBelow(box.bottom, rows, CUE_PX, box.top);
            // Count the gap after the last painted row too, not only the hidden
            // part: a 12px cut plus a 4px row gap leaves a 16px empty band.
            const end = box.bottom - cut;
            const paintedEnd = Math.max(box.top, ...rows
              .filter((r) => r.top < end && r.bottom > box.top)
              .map((r) => Math.min(r.bottom, end)));
            if (box.bottom - CUE_PX - paintedEnd > BAND_MAX) fade = true;
            else clip = `inset(0 0 ${cut}px 0)`;
          }
          // under the fade only the chevron's band is clipped: the cut row shows above it, never under the chevron
          if (fade) clip = `inset(0 0 ${CUE_PX}px 0)`;
          const cutPx = Number(/inset\(0 0 (\d+)px 0\)/.exec(clip)?.[1] ?? 0);
          shown = box.bottom - cutPx;
          // under the fade the cut row still reads: only rows past its middle count as hidden
          end = fade ? shown - 12 : shown;
        }
        const sec = el.parentElement;
        // a face's mark (BotRow) sits above the face, so a cut row showed a sliver of it alone: it draws whole or not at all
        for (const mark of el.querySelectorAll(".bot-mark")) mark.toggleAttribute("data-cut", mark.getBoundingClientRect().bottom > shown + 0.5);
        if (label && sec) {
          const n =
            end === Infinity
              ? 0
              : hiddenThreads(
                  end,
                  [...el.querySelectorAll<HTMLElement>(".th-tree")].map((tr) => ({
                    top: tr.getBoundingClientRect().top,
                    rows: [...tr.querySelectorAll<HTMLElement>(":scope > .th-row:not(.th-more)")].map((r) => r.getBoundingClientRect()),
                  })),
                );
          const words = n > 0 ? label(n) : "";
          if ((sec.dataset.moreLabel ?? "") !== words) {
            if (words) sec.dataset.moreLabel = words;
            else delete sec.dataset.moreLabel;
          }
        }
        if ((el.dataset.fade === "true") !== fade) {
          if (fade) el.dataset.fade = "true";
          else delete el.dataset.fade;
        }
        if (el.style.clipPath !== clip) el.style.clipPath = clip;
        // scrolled, a row the top edge cuts (a list too short to show the open row and whole rows above it) gets
        // the bottom edge's cue mirrored: a fade from the sidebar's colour and a chevron (sidebar.css)
        const cutTop = (m === "above" || m === "both") && cutAbove(el.getBoundingClientRect().top, [...el.querySelectorAll(CUT_ROWS)].map((r) => r.getBoundingClientRect()));
        if (("cutTop" in el.dataset) !== cutTop) {
          if (cutTop) el.dataset.cutTop = "";
          else delete el.dataset.cutTop;
        }
      };
      let raf = 0;
      const schedule = () => {
        if (!raf) raf = requestAnimationFrame(() => {
          raf = 0;
          read();
        });
      };
      read();
      el.addEventListener("scroll", schedule, { passive: true });
      const ro = typeof ResizeObserver === "function" ? new ResizeObserver(schedule) : null;
      ro?.observe(el);
      // rows come and go (threads load, a terminal starts): the list's content changes size, not the list
      const mo = typeof MutationObserver === "function" ? new MutationObserver(schedule) : null;
      // and a split card's own height changes (its grip) without a row coming or going
      mo?.observe(el, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-map-h"] });
      stop.current = () => {
        if (raf) cancelAnimationFrame(raf);
        el.removeEventListener("scroll", schedule);
        ro?.disconnect();
        mo?.disconnect();
      };
    },
    [own, label],
  );
}
