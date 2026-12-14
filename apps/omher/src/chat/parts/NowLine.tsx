// NowLine: a slim bar stuck to the top of a chat's timeline that says what the bot is doing when the live activity
// line is out of view (the person scrolled up to read), "Done · 4m 12s" for a moment after the turn ends, and "No news
// for 3m" while the turn is quiet (workStatus.ts). Its words are the activity line's own (liveLabel and the same
// placeholder words); a click calls `onJump`, which scrolls to the live activity. It sits in a 0-high sticky anchor,
// so showing or hiding it never moves the messages. Exported only: the Timeline mounts it (node `wire`).
import { useEffect, useState, type RefObject } from "react";
import { liveLabel, THINKING, useStore, WORKING, type Chat } from "../../state/store";
import { asksOpen, doneNow, isStalled, quietMinutes, runningStep } from "../../state/workStatus";
import { useClock } from "../../app/clock";
import { elapsed } from "../../app/time";
import { LiveRing, OmhBookIcon } from "../../ui";
import { parseOmhRecallStatus } from "../activity/recallStatus";
import { t } from "../../i18n";
import "./nowline.css";

/** What marks the live activity inside the scroll box: the attribute the Timeline may set, else the running activity
 *  line, else the typing bubble of a turn with no step yet. */
export const LIVE_SELECTOR = '[data-live-activity], [data-testid="activity"][data-state="live"], [data-testid="typing"]';
/** The bar's height (px): a live line hidden under it is out of view too. */
export const NOW_LINE_H = 28;

export type NowView =
  | { kind: "live"; verb: string; code?: string; ms: number; waiting?: boolean }
  | { kind: "quiet"; text: string; ms: number }
  | { kind: "done"; outcome: "done" | "interrupted" | "ended" | "error"; text: string };

/** First non-empty plain line of the latest interim progress note in the active turn, or null. */
function latestProgressLine(chat: Chat | undefined): string | null {
  const turnId = chat?.turn?.id;
  if (!turnId || !chat) return null;
  for (let i = chat.items.length - 1; i >= 0; i--) {
    const it = chat.items[i]!;
    if (it.kind !== "progress" || it.turnId !== turnId) continue;
    const line = it.text
      .split(/\r?\n/)
      .map((s) => s.replace(/^\s*(?:[#>*+-]|\d+\.)\s+/, "").trim())
      .find((s) => s.length > 0);
    if (line) return line;
  }
  return null;
}

/** What the bar shows for `chat` at `now` (null: hidden). `liveInView`: the live activity is on screen. */
export function nowView(chat: Chat | undefined, now: number, liveInView: boolean): NowView | null {
  const turn = chat?.turn;
  if (turn) {
    if (isStalled(chat, now)) return { kind: "quiet", text: t("work.nowQuiet", { m: quietMinutes(chat!, now) }), ms: now - turn.startedAt };
    if (liveInView) return null;
    const l = liveLabel(turn);
    const generic = l.verb === WORKING || l.verb === THINKING;
    const noteLine = generic && !l.code ? latestProgressLine(chat) : null;
    const verb = noteLine ?? (l.verb === WORKING ? t("act.working") : l.verb === THINKING ? t("row.thinking") : l.verb);
    // a tool step running: its own time, as its row in the details counts it
    const step = runningStep(chat);
    // an approval or question open: the turn waits on the person (the activity line's static dot, no spinner)
    const waiting = asksOpen(chat!);
    return { kind: "live", verb, ...(l.code ? { code: l.code } : {}), ms: now - (step?.startedAt ?? turn.startedAt), ...(waiting ? { waiting } : {}) };
  }
  const d = doneNow(chat, now);
  if (!d) return null;
  const len = elapsed(d.ms);
  const text = d.outcome === "interrupted" ? t("work.nowStopped", { t: len }) : d.outcome === "error" ? t("work.nowFailed", { t: len }) : t("work.nowDone", { t: len });
  return { kind: "done", outcome: d.outcome, text };
}

/** Whether the live activity inside `scroller` is in view (below the bar), re-found as the timeline changes. With
 *  none drawn, it counts as in view while the box sits at its bottom. */
function useLiveInView(scroller: RefObject<HTMLDivElement | null>, on: boolean, rows: Chat["items"], now: number): boolean {
  const [seen, setSeen] = useState(true);
  const [atBottom, setAtBottom] = useState(true);
  const [target, setTarget] = useState<Element | null>(null);
  // Re-find a changed row (typing bubble → activity line) when the displayed
  // transcript changes. The existing clock still catches a late-mounted activity.
  useEffect(() => {
    const found = on ? (scroller.current?.querySelector(LIVE_SELECTOR) ?? null) : null;
    setTarget(found);
  }, [scroller, on, rows, now]);
  useEffect(() => {
    const root = scroller.current;
    if (!on || !root) return;
    const read = () => setAtBottom(root.scrollHeight - root.scrollTop - root.clientHeight < 40);
    read();
    root.addEventListener("scroll", read, { passive: true });
    return () => root.removeEventListener("scroll", read);
  }, [on, scroller]);
  useEffect(() => {
    const root = scroller.current;
    if (!target || !root || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((es) => setSeen(es[es.length - 1]!.isIntersecting), { root, rootMargin: `-${NOW_LINE_H}px 0px 0px 0px` });
    io.observe(target);
    return () => io.disconnect();
  }, [target, scroller]);
  return target ? seen : atBottom;
}

/** The bar for chat `chatKey`; `scroller` is the timeline's scroll box, `onJump` scrolls to the live activity. */
export function NowLine({ chatKey, scroller, onJump, rows }: { chatKey: string; scroller: RefObject<HTMLDivElement | null>; onJump: () => void; rows: Chat["items"] }) {
  const chat = useStore().chats[chatKey];
  const running = !!chat?.turn;
  // ticks while a turn runs or its Done moment lasts, then stops
  const on = running || !!doneNow(chat, Date.now());
  const now = useClock(on);
  const inView = useLiveInView(scroller, running, rows, now);
  const view = nowView(chat, now, inView);
  if (!view) return <div className="now-anchor" aria-hidden />;
  const liveRecall = view.kind === "live" && !view.code ? parseOmhRecallStatus(view.verb) : null;
  return (
    <div className="now-anchor">
      <button type="button" className={`now-line ${view.kind}`} data-testid="now-line" data-state={view.kind} data-waiting={(view.kind === "live" && view.waiting) || undefined} onClick={onJump} title={t("work.jump")}>
        {view.kind === "live" && view.waiting ? (
          <span className="now-ic waiting" data-testid="now-line-waiting" aria-hidden />
        ) : view.kind === "live" ? (
          // the sidebar's own ring (1.2 s a turn, still under reduced motion), not the generic 0.8 s spinner
          <LiveRing on size={7} gap={2} label={t("ui.working")} testId="now-line-ring" seed={chatKey}>
            <span className="now-ring-c" />
          </LiveRing>
        ) : view.kind === "quiet" ? (
          <span className="now-ic still" aria-hidden />
        ) : (
          <span className={`now-ic ${view.outcome === "done" || view.outcome === "ended" ? "ok" : "bad"}`} aria-hidden>
            {view.outcome === "done" || view.outcome === "ended" ? "✓" : "!"}
          </span>
        )}
        <span className="now-t" data-testid="now-line-text">
          {view.kind === "live" ? (
            liveRecall ? (
              <span className="omh-recall-status" data-testid="omh-recall-status">
                <OmhBookIcon size={12} className="omh-recall-ic" />
                <span className="omh-recall-t">{liveRecall.text}</span>
              </span>
            ) : (
              <>
                {view.verb}
                {view.code && (
                  <>
                    {" "}
                    <code>{view.code}</code>
                  </>
                )}
              </>
            )
          ) : (
            view.text
          )}
        </span>
        {view.kind !== "done" && (
          <span className="now-el" data-testid="now-line-elapsed">
            {elapsed(view.ms, true)}
          </span>
        )}
      </button>
    </div>
  );
}
