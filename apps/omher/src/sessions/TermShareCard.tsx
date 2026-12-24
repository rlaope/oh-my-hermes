// The card a bot's request to type into a TERMINALS session shows on that session's terminal: "<bot> wants to type
// into <title>", the prompt as it would be typed, then Deny and Allow once (the approval cards' order, weight and
// colours). Only Allow types it, and each request asks on its own card (termShare.ts). Several wait one under another.
// A prompt longer than the card shows must be read to its end (scrolled, or Show all) before Allow can be pressed. Once
// allowed, the card says why the prompt waits ("Waiting: a dialog is on screen") and offers Send now for the waits
// that are the person's to skip; a delivery that ends without typing it says so and is put away with Dismiss.
// A session that cannot take input now (paused, ended) shows the card on its idle view with Deny and "Resume and
// send" only; a prompt that could not be typed keeps its card with a line saying so.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { t, tx, type Key } from "../i18n";
import { koText } from "../chat/parts/textLang";
import { getSessions, useSessions } from "./sessions";
import { getTermShare, promptFlag, usePendingRequests, type PendingRequest } from "./termShare";
import { agentDef } from "./agents";
import type { Hold } from "./termDeliver";
import "../chat/cards/cards.css";

/** The waits Send now may skip: the agent's turn, the previous prompt being taken, the quiet after the person typed. */
const SKIPPABLE: readonly Hold[] = ["working", "taking", "typing"];

function ShareCard({ r, title, live, first }: { r: PendingRequest; title: string; live: boolean; first: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const pre = useRef<HTMLPreElement>(null);
  const [long, setLong] = useState(false);
  const [read, setRead] = useState(false);
  const [all, setAll] = useState(false);
  // a new card takes focus on its Deny (the first button), so a key press never allows it by accident
  useEffect(() => {
    if (first) ref.current?.querySelector<HTMLButtonElement>("button")?.focus({ preventScroll: true });
  }, [first]);
  // a prompt the card cannot show whole: Allow waits until it was read to its end
  // (measured again when its box changes: in a narrower window the same prompt can need more lines than it shows)
  useLayoutEffect(() => {
    const p = pre.current;
    if (!p) return;
    const look = () => setLong(p.scrollHeight > p.clientHeight + 1);
    look();
    const seen = new ResizeObserver(look);
    seen.observe(p);
    return () => seen.disconnect();
  }, [r.prompt]);
  const onScroll = () => {
    const p = pre.current;
    if (p && p.scrollTop + p.clientHeight >= p.scrollHeight - 2) setRead(true);
  };
  const share = getTermShare();
  const d = r.deliver;
  const hidden = long && !read && !all;
  return (
    <div ref={ref} className="card tshare-card" role="alertdialog" aria-label={t("tshare.wants", { bot: r.from || "?", title })} data-testid="term-share-card" data-request={r.id}>
      <div className="card-title">{tx("tshare.wants", { bot: r.from || "?", title: <span lang={koText(title)}>{title}</span> })}</div>
      <pre ref={pre} className={`card-cmd${all ? " tshare-all" : ""}`} data-testid="term-share-prompt" onScroll={onScroll}>
        {r.prompt}
      </pre>
      {!d && promptFlag(r.bound.agent, r.prompt) && (
        <span className="card-err" role="note" data-testid="term-share-flag" data-flag={promptFlag(r.bound.agent, r.prompt)!}>
          {t(promptFlag(r.bound.agent, r.prompt) === "shell" ? "tshare.flag.shell" : "tshare.flag.command", { agent: agentDef(r.bound.agent).label })}
        </span>
      )}
      {r.failed && (
        <span className="card-err" role="status" data-testid="term-share-failed">
          {t("tshare.notTyped")}
        </span>
      )}
      {d?.phase === "waiting" && (
        <span className="card-note" role="status" data-testid="term-share-wait" data-hold={d.hold}>
          {t(`tshare.wait.${d.hold}` as Key)}
        </span>
      )}
      {d?.phase === "typing" && (
        <span className="card-note" role="status" data-testid="term-share-wait" data-hold="typing-now">
          {t("tshare.typing")}
        </span>
      )}
      {d?.phase === "done" && d.outcome !== "typed" && (
        <span className="card-err" role="status" data-testid="term-share-outcome" data-outcome={d.outcome} data-why={d.why}>
          {t(`tshare.${d.outcome}.${d.why}` as Key)}
          {d.outcome === "pasted" && d.dropped && ` ${t("tshare.keysDropped")}`}
        </span>
      )}
      <div className="card-acts">
        {d?.phase === "done" ? (
          <button type="button" className="card-btn soft" data-choice="dismiss" onClick={() => void share.answer(r.key, "dismiss")}>
            {t("tshare.dismiss")}
          </button>
        ) : (
          <>
            <button type="button" className="card-btn soft deny" data-choice="deny" disabled={r.busy || d?.phase === "typing"} onClick={() => void share.answer(r.key, "deny")}>
              {t("card.deny")}
            </button>
            {d?.phase === "waiting" ? (
              SKIPPABLE.includes(d.hold) && (
                <button type="button" className="card-btn soft once" data-choice="now" title={t("tshare.sendNowTip")} onClick={() => void share.answer(r.key, "now")}>
                  {t("tshare.sendNow")}
                </button>
              )
            ) : d ? null : (
              <>
                {hidden && (
                  <button type="button" className="card-btn soft" data-choice="all" onClick={() => setAll(true)}>
                    {t("tshare.showAll")}
                  </button>
                )}
                {live ? (
                  <button type="button" className="card-btn soft once" data-choice="once" disabled={hidden} title={hidden ? t("tshare.readAll") : undefined} onClick={() => void share.answer(r.key, "once")}>
                    {t("card.allowOnce")}
                  </button>
                ) : (
                  <button type="button" className="card-btn soft once" data-choice="resume" disabled={r.busy || hidden} title={hidden ? t("tshare.readAll") : undefined} onClick={() => void share.answer(r.key, "resume")}>
                    {t("tshare.resumeSend")}
                  </button>
                )}
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export function TermShareCards({ sessionId, title }: { sessionId: string; title: string }) {
  const mine = usePendingRequests().filter((r) => r.sessionId === sessionId);
  useSessions(); // a session that starts or ends changes the buttons
  const live = getSessions().canType(sessionId);
  if (!mine.length) return null;
  return (
    <div className="tshare-cards" data-testid="term-share-cards">
      {mine.map((r, i) => (
        <ShareCard key={r.key} r={r} title={title} live={live} first={i === 0} />
      ))}
    </div>
  );
}
