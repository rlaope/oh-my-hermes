// The timeline's way back: a "Jump to bottom" pill when the view is more than a screen above the bottom (with "· N new"
// once messages came in since the person scrolled up), and a one-line header with the person's last message while the
// answer below it is read (that bubble scrolled off the top). Both sit in the scrolling column on 0-high sticky anchors,
// so they take no room and never move the messages.
import { clippedTitle } from "../../ui/clippedTitle";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { t } from "../../i18n";
import type { MessageItem, TimelineItem } from "../../state/store";
import { isMac } from "../../app/shortcuts";
import { OWN_SLACK, ownTarget } from "./ownNav";
import { lastItem } from "./answers";

/** The kinds that count as a new message under the pill. */
const counts = (it: TimelineItem): it is MessageItem => it.kind === "user" || it.kind === "assistant";

/** Keep only the fields used to reconcile messages, never image data or work logs. */
export function readingPosition(items: TimelineItem[]) {
  return items.filter(counts).map(({ kind, id, ts, text, inputId, admissionKey }) =>
    ({ kind, id, ts, text, inputId, admissionKey }));
}

/** Reserve known rows first. A provisional row acquiring a saved id is not a new message.
 * An older bridge can have no keys, so consume each missing, otherwise identical row once. */
export function newMessages(since: ReturnType<typeof readingPosition>, items: TimelineItem[]): number {
  const seen = new Map<string, number>();
  since.forEach((m, i) => {
    seen.set(m.kind + ":" + m.id, i);
    if (m.admissionKey) seen.set("admission:" + m.admissionKey, i);
    if (m.inputId) seen.set("input:" + m.inputId, i);
  });
  const used = new Set<number>();
  const pending: MessageItem[] = [];
  for (const m of items) {
    if (!counts(m)) continue;
    const match = seen.get(m.kind + ":" + m.id)
      ?? (m.admissionKey ? seen.get("admission:" + m.admissionKey) : undefined)
      ?? (m.inputId ? seen.get("input:" + m.inputId) : undefined);
    if (match === undefined || used.has(match)) pending.push(m);
    else used.add(match);
  }
  if (!pending.length || used.size === since.length) return pending.length;
  const fallback = new Map<string, number>();
  const key = (m: Pick<MessageItem, "kind" | "ts" | "text">) => m.kind + ":" + m.ts + ":" + m.text;
  since.forEach((m, i) => {
    if (!used.has(i) && !m.inputId && !m.admissionKey) fallback.set(key(m), (fallback.get(key(m)) ?? 0) + 1);
  });
  let fresh = 0;
  for (const m of pending) {
    const n = fallback.get(key(m));
    if (n) fallback.set(key(m), n - 1);
    else fresh++;
  }
  return fresh;
}

const reduced = () => typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;
export const scrollBehavior = (): ScrollBehavior => (reduced() ? "auto" : "smooth");

/** A move to one of the person's own messages is the one being read this long (its smooth scroll still running). */
const OWN_HOLD_MS = 1500;
/** The keys that move between the person's own messages, as this platform writes them. */
export const ownKeys = (down: boolean) => (isMac() ? (down ? "⌥↓" : "⌥↑") : down ? "Alt+↓" : "Alt+↑");

export interface TimelineNav {
  /** more than a screen from the bottom */
  away: boolean;
  /** messages that arrived since the person let go of the bottom */
  fresh: number;
  /** the person's last message while its bubble is above the view, else null */
  pin: { id: string; text: string } | null;
  /** read the scroll position again (after a scroll, a reflow, new items) */
  measure(): void;
  /** the person let go of the bottom (true) or came back to it (false) */
  letGo(off: boolean): void;
  jump(): void;
  showPin(): void;
  /** Bring the person's previous (`down` false) or next own message to the middle of the view and light it for a
   *  moment (ownNav.ts); at either end nothing moves. */
  own(down: boolean): void;
}

/** `pinned` is the Timeline's own stick-to-bottom flag: the pill's click sets it again. */
export function useTimelineNav(ref: RefObject<HTMLDivElement | null>, items: TimelineItem[], bot: string, pinned: { current: boolean }): TimelineNav {
  const [away, setAway] = useState(false);
  const [pin, setPin] = useState<{ id: string; text: string } | null>(null);
  const [since, setSince] = useState<ReturnType<typeof readingPosition> | null>(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  // the latest own message, the only one the header carries
  const own = lastItem(items, (i) => i.kind === "user");
  const ownId = own?.id ?? null;
  const ownText = own && own.kind === "user" ? own.text.replace(/\s+/g, " ").trim() : "";

  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    setAway(el.scrollHeight - el.scrollTop - el.clientHeight > el.clientHeight);
    let next: { id: string; text: string } | null = null;
    if (ownId && ownText) {
      const row = el.querySelector<HTMLElement>(`[data-item="${CSS.escape(ownId)}"]`);
      // only while something is drawn under it (the answer being read) and its bubble is wholly above the view
      const after = row?.nextElementSibling;
      if (row && after && !after.classList.contains("tl-anchor") && row.getBoundingClientRect().bottom <= el.getBoundingClientRect().top + 4) next = { id: ownId, text: ownText };
    }
    setPin((p) => (p?.id === next?.id && p?.text === next?.text ? p : next));
  }, [ref, ownId, ownText]);

  const letGo = useCallback((off: boolean) => {
    const current = itemsRef.current;
    setSince((s) => (off ? (s ?? readingPosition(current)) : null));
  }, []);

  // the own message the last move went to, and when (ownNav.ts `current`)
  const ownAt = useRef<{ id: string; at: number } | null>(null);

  // Clear the old chat before Transcript restores its new reading position.
  useLayoutEffect(() => {
    setSince(null);
    setAway(false);
    setPin(null);
    ownAt.current = null;
  }, [bot]);

  useEffect(() => measure(), [measure, items]);

  const jump = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    pinned.current = true;
    setSince(null);
    setAway(false);
    el.scrollTo({ top: el.scrollHeight, behavior: scrollBehavior() });
  }, [ref, pinned]);

  const showPin = useCallback(() => {
    const el = ref.current;
    if (!el || !pin) return;
    el.querySelector<HTMLElement>(`[data-item="${CSS.escape(pin.id)}"]`)?.scrollIntoView({ block: "start", behavior: scrollBehavior() });
  }, [ref, pin]);

  const ownStep = useCallback(
    (down: boolean) => {
      const el = ref.current;
      if (!el) return;
      const rows = [...el.querySelectorAll<HTMLElement>(".row-user[data-item]")];
      if (!rows.length) return;
      const top = el.getBoundingClientRect().top - el.scrollTop;
      const mids = rows.map((r) => {
        const b = r.getBoundingClientRect();
        return b.top - top + b.height / 2;
      });
      const viewMid = el.scrollTop + el.clientHeight / 2;
      const last = ownAt.current;
      const at = last ? rows.findIndex((r) => r.dataset.item === last.id) : -1;
      // still the one being read: its scroll is still running, or it is still in the middle of the view
      const cur = at >= 0 && (Date.now() - last!.at < OWN_HOLD_MS || Math.abs(mids[at] - viewMid) <= OWN_SLACK * 4) ? at : -1;
      const i = ownTarget(mids, viewMid, cur, down);
      if (i === null) return;
      const row = rows[i];
      ownAt.current = { id: row.dataset.item!, at: Date.now() };
      // the person moved away from the bottom: new messages must not pull the view back down meanwhile
      pinned.current = false;
      letGo(true);
      row.scrollIntoView({ block: "center", behavior: scrollBehavior() });
      for (const other of el.querySelectorAll(".row-user.lit")) other.classList.remove("lit");
      // the keys go on working from here: the header's arrow that was pressed goes away once the message is in view
      const active = document.activeElement;
      if (!active || !el.contains(active) || active.closest(".tl-own-nav")) el.focus({ preventScroll: true });
      void row.offsetWidth;
      row.classList.add("lit");
    },
    [ref, pinned, letGo],
  );

  const fresh = useMemo(() => since ? newMessages(since, items) : 0, [since, items]);
  return { away, fresh, pin, measure, letGo, jump, showPin, own: ownStep };
}

/** The sticky top anchor with the person's last message (one muted line; a click brings the bubble back), and, while
 *  the person reads back (that header shows, or the view is more than a screen above the bottom), the arrows that move
 *  between the person's own messages (the same as Alt+ArrowUp / Alt+ArrowDown in the chat body). */
export function PinnedOwn({ nav }: { nav: TimelineNav }) {
  const arrows = !!nav.pin || nav.away;
  return (
    <div className="tl-anchor tl-anchor-top" aria-hidden={nav.pin || arrows ? undefined : true}>
      {nav.pin && (
        <button type="button" className="tl-pin" data-testid="pinned-own" data-pin={nav.pin.id} aria-label={t("tl.pinnedOwn", { text: nav.pin.text })} onClick={nav.showPin}>
          <span className="tl-pin-t" onPointerEnter={clippedTitle}>{nav.pin.text}</span>
        </button>
      )}
      {arrows && (
        <span className="tl-own-nav">
          {([false, true] as const).map((down) => (
            <button
              key={String(down)}
              type="button"
              className="tl-own-step"
              data-testid={down ? "own-next" : "own-prev"}
              title={t(down ? "tl.ownNext" : "tl.ownPrev", { keys: ownKeys(down) })}
              aria-label={t(down ? "tl.ownNext" : "tl.ownPrev", { keys: ownKeys(down) })}
              onClick={() => nav.own(down)}
            >
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d={down ? "m6 9 6 6 6-6" : "m18 15-6-6-6 6"} />
              </svg>
            </button>
          ))}
        </span>
      )}
    </div>
  );
}

/** The sticky bottom anchor with the pill, on a band of the page's colour across the column (solid where the pill
 *  sits, fading out above it), so the pill never sits on a line of text (a log row, a failed step). */
export function JumpPill({ nav }: { nav: TimelineNav }) {
  const label = nav.fresh ? `${t("tl.jump")} · ${t("tl.jumpNew", { n: nav.fresh })}` : t("tl.jump");
  return (
    <div className="tl-anchor tl-anchor-bottom" aria-hidden={nav.away ? undefined : true}>
      {nav.away && <span className="tl-jump-band" data-testid="jump-band" aria-hidden="true" />}
      {nav.away && (
        <button type="button" className="tl-jump" data-testid="jump-bottom" data-new={nav.fresh} onClick={nav.jump}>
          {label}
        </button>
      )}
    </div>
  );
}
