// The small confirmation under a peer bot's localhost link (BOUNDARY rule 63): "Open port 5173 on Mac mini through
// SSH?" with Open, Open here instead and Cancel. Cancel (or Escape, or a press outside) opens nothing. Open asks the
// shell to forward that one port and open the link on it, and says why in one line when it could not, opening
// nothing; "Don't ask again" keeps Open for that computer until omher restarts. Open here instead opens the link as
// written, through the same opener as any link. A remembered Open shows only that it is opening, and every answer
// closes only the card that asked (an Open that ends late never closes a newer one).
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { openLink } from "../chat/parts/LinkChip";
import { closeAsk, failLine, openForward, peerLabel, remember, useForwardAsk, type ForwardAskReq } from "./forward";
import "./peers.css";

const W = 300;

export function ForwardAsk() {
  const req = useForwardAsk();
  if (!req) return null;
  return <ForwardCard key={`${req.peer}|${req.port}|${req.url}|${req.opening ? "o" : ""}`} req={req} />;
}

function ForwardCard({ req }: { req: ForwardAskReq }) {
  const ref = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(!!req.opening);
  const [keep, setKeep] = useState(false);
  const [err, setErr] = useState(req.error ?? "");
  const label = peerLabel(req.peer);
  const busyRef = useRef(false);
  busyRef.current = busy;
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node) && !busyRef.current) closeAsk(req);
    };
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("mousedown", onDown);
      if (back && document.contains(back)) back.focus();
    };
  }, [req]);
  const at = req.at;
  const left = at ? Math.max(6, Math.min(at.left, window.innerWidth - W - 6)) : Math.max(6, (window.innerWidth - W) / 2);
  const top = at ? Math.max(6, Math.min(at.bottom + 4, window.innerHeight - 190)) : Math.max(6, window.innerHeight / 3);
  const ask = t("fwd.ask", { port: req.port, label });
  // a remembered Open under way: only that it is opening (no answers to give)
  if (req.opening) {
    return createPortal(
      <div className="fwd-ask" role="status" style={{ left, top, width: W }} data-testid="fwd-opening">
        <p className="fwd-q">{t("fwd.openingOn", { port: req.port, label })}</p>
      </div>,
      document.body,
    );
  }
  return createPortal(
    <div
      ref={ref}
      className="fwd-ask"
      role="alertdialog"
      aria-modal="false"
      aria-label={ask}
      style={{ left, top, width: W }}
      data-testid="fwd-ask"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !busy) {
          e.preventDefault();
          e.stopPropagation();
          closeAsk(req);
        }
      }}
    >
      <p className="fwd-q">{ask}</p>
      <p className="fwd-sub">{t("fwd.sub")}</p>
      <label className="fwd-keep">
        <input type="checkbox" checked={keep} disabled={busy} onChange={(e) => setKeep(e.target.checked)} data-testid="fwd-keep" />
        {t("fwd.remember", { label })}
      </label>
      {err && (
        <p className="peer-warn fwd-err" role="alert" data-testid="fwd-error">
          {t("fwd.failed", { port: req.port, label, line: err })}
        </p>
      )}
      <div className="fwd-b">
        <button type="button" onClick={() => closeAsk(req)} disabled={busy} data-default data-testid="fwd-cancel">
          {t("fwd.cancel")}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            closeAsk(req);
            void openLink(req.url);
          }}
          data-testid="fwd-here"
        >
          {t("fwd.here")}
        </button>
        <button
          type="button"
          className="fwd-go"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setErr("");
            try {
              await openForward(req.peer, req.url, req.port);
              if (keep) remember(req.peer);
              closeAsk(req);
            } catch (e) {
              setErr(failLine(e));
              setBusy(false);
            }
          }}
          data-testid="fwd-open"
        >
          {busy ? t("fwd.opening") : t("fwd.open")}
        </button>
      </div>
    </div>,
    document.body,
  );
}
