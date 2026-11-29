// Continue on another computer (BOUNDARY rule 70): a TERMINALS Claude Code row's menu item and its dialog. The dialog
// first has the shell check that computer (read-only), then says what the move does; only its Move button moves the
// conversation (sessions.ts `moveTo`). One dialog at a time, mounted once in the TERMINALS list; convMove.ts holds the
// rules.
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { remoteOnly } from "../app/remote";
import { peerList } from "../peers/links";
import { getSessions, useSessions } from "./sessions";
import { readTermSettings } from "./term/settings";
import { useAgentState } from "./agentState";
import { busyState, canMove, sizeText, type MoveChecked } from "./convMove";
import { pickTitle } from "./titles";
import { useRemotePlaces } from "./RemoteTerm";
import { termFallbackName, type SessionRec } from "./agents";

/** Whether row `rec`'s menu offers "Continue on another computer…" now (convMove.ts `canMove`), from the settings,
 *  the connected Remote machines and the mode, read when the menu's items are built. */
export function canMoveNow(rec: SessionRec): boolean {
  const term = readTermSettings();
  const places = peerList().filter((p) => p.state === "connected").length;
  return canMove(rec, { moveConv: term.moveConv, remoteTerms: term.remoteTerms, places, remoteOnly: remoteOnly() });
}

let asking: { rec: SessionRec; at: { x: number; y: number } | null } | null = null;
const subs = new Set<() => void>();
const tell = () => {
  for (const f of [...subs]) f();
};

/** Open the dialog for row `rec` (`at`: where its menu was, else the window's middle). */
export function askMoveConv(rec: SessionRec, at: { x: number; y: number } | null = null): void {
  asking = { rec, at };
  tell();
}

const W = 380;

/** The dialog, mounted once in the TERMINALS list. */
export function MoveConvAsk() {
  const now = useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => asking,
    () => asking,
  );
  if (!now) return null;
  return <MoveCard key={now.rec.id} rec={now.rec} at={now.at} />;
}

type Step = { kind: "checking" } | { kind: "ready"; got: MoveChecked } | { kind: "refused"; why: string } | { kind: "moving"; got: MoveChecked } | { kind: "failed"; why: string };

function MoveCard({ rec, at }: { rec: SessionRec; at: { x: number; y: number } | null }) {
  const ref = useRef<HTMLDivElement>(null);
  // Remote machines whose link is connected (rule 68's places; never the server: rule 70 moves only to Remote machines)
  const places = useRemotePlaces().filter((p) => p.on !== "server");
  const [on, setOn] = useState(places[0]?.on ?? "");
  const [step, setStep] = useState<Step>({ kind: "checking" });
  const state = useAgentState(rec.id);
  const busy = busyState(state);
  const close = () => {
    if (step.kind === "moving") return; // the move finishes first; the row says how it ended
    asking = null;
    tell();
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  const label = places.find((p) => p.on === on)?.label ?? on;
  useEffect(() => {
    if (!on) {
      setStep({ kind: "refused", why: t("cmove.noPlace") });
      return;
    }
    let live = true;
    setStep({ kind: "checking" });
    getSessions()
      .moveCheck(rec.id, on)
      .then(
        (got) => live && setStep({ kind: "ready", got }),
        (e: unknown) => live && setStep({ kind: "refused", why: e instanceof Error ? e.message : String(e) }),
      );
    return () => {
      live = false;
    };
  }, [rec.id, on]);
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) closeRef.current();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  // the name its row shows
  const agents = useSessions().agents;
  const name = pickTitle(rec, termFallbackName(rec, agents)).title;
  const left = Math.max(6, Math.min(at?.x ?? (window.innerWidth - W) / 2, window.innerWidth - W - 6));
  const top = Math.max(6, Math.min(at?.y ?? window.innerHeight / 4, window.innerHeight - 360));
  const move = async () => {
    if (step.kind !== "ready" || busy) return;
    setStep({ kind: "moving", got: step.got });
    const why = await getSessions().moveTo(rec.id, on, label);
    if (why === null) {
      asking = null;
      tell();
    } else setStep({ kind: "failed", why });
  };
  const got = step.kind === "ready" || step.kind === "moving" ? step.got : null;
  return createPortal(
    <div
      ref={ref}
      className="th-confirm cmove"
      role="dialog"
      aria-modal="false"
      aria-label={t("cmove.title")}
      style={{ left, top, width: W }}
      data-testid="cmove-dialog"
      data-step={step.kind}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          close();
        }
      }}
    >
      <p className="cmove-h">
        <b>{t("cmove.title")}</b>
      </p>
      {places.length > 1 && (
        <p>
          <label>
            {t("cmove.to")}{" "}
            <select value={on} disabled={step.kind === "moving"} onChange={(e) => setOn(e.target.value)} data-testid="cmove-place">
              {places.map((p) => (
                <option key={p.on} value={p.on}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
        </p>
      )}
      {step.kind === "checking" && <p data-testid="cmove-checking">{t("cmove.checking", { computer: label })}</p>}
      {(step.kind === "refused" || step.kind === "failed") && (
        <p className="cmove-why" data-testid="cmove-why">
          {step.kind === "failed" ? t("cmove.failed", { why: step.why }) : t("cmove.refused", { computer: label, why: step.why })}
        </p>
      )}
      {got && (
        <div data-testid="cmove-facts">
          <p data-testid="cmove-what">{t("cmove.what", { name, size: sizeText(got.bytes), computer: label, folder: got.cwd })}</p>
          <ul className="cmove-list">
            <li data-testid="cmove-text">{t("cmove.wholeText", { computer: label })}</li>
            <li>{t("cmove.onlyConv")}</li>
            <li>{t("cmove.login", { computer: label })}</li>
            <li data-testid="cmove-stop">{t("cmove.stopHere")}</li>
          </ul>
          {busy && (
            <p className="cmove-why" data-testid="cmove-busy">
              {t(busy === "working" ? "cmove.working" : "cmove.waiting")}
            </p>
          )}
        </div>
      )}
      <div className="th-confirm-b">
        <button type="button" onClick={close} disabled={step.kind === "moving"} data-default data-testid="cmove-cancel">
          {t(step.kind === "failed" ? "cmove.close" : "ss.cancel")}
        </button>
        {(step.kind === "ready" || step.kind === "moving") && (
          <button type="button" disabled={step.kind === "moving" || !!busy} onClick={() => void move()} data-testid="cmove-yes">
            {step.kind === "moving" ? t("cmove.moving") : t("cmove.yes", { computer: label })}
          </button>
        )}
      </div>
    </div>,
    document.body,
  );
}
