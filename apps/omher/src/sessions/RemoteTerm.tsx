// A TERMINALS row on another computer (BOUNDARY rule 68), in the sidebar: the + menu's "On <computer>" items, the
// row's connection line, and End session's confirmation. The row itself is a TermRow (SessionsSection.tsx); sessions.ts
// starts, reconnects and ends it (rterm.ts holds the rules).
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { serverLabel, useServerMode } from "../app/remote";
import { usePeers } from "../peers/links";
import { getSessions } from "./sessions";
import { onTermSettings, readTermSettings } from "./term/settings";
import { TermRowMark } from "./TermRowMark";
import { SERVER } from "./rterm";
import type { SessionRec } from "./agents";

/** Where a new row on another computer can run now: each Remote machine whose link is connected, or, in remote-only
 *  mode, the server; none while Settings › Terminal's switch is off. */
export function useRemotePlaces(): { on: string; label: string }[] {
  const peers = usePeers();
  const server = useServerMode();
  const on = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  if (!on) return [];
  if (server.mode === "remote") return [{ on: SERVER, label: serverLabel(server) || SERVER }];
  return peers.filter((p) => p.state === "connected").map((p) => ({ on: p.id, label: p.label }));
}

/** The + menu's "On <computer>" items (after Shell): picking one opens a terminal there. */
export function RemoteTermItems({ onPick }: { onPick: () => void }) {
  const places = useRemotePlaces();
  if (!places.length) return null;
  return (
    <>
      {places.map((p) => (
        <button
          key={p.on}
          type="button"
          role="menuitem"
          className="ss-item"
          title={t("rterm.tip")}
          onClick={() => {
            onPick();
            getSessions().startRemote(p.on, p.label);
          }}
          data-testid="session-remote"
          data-on={p.on}
        >
          <span className="ss-ic">
            <TermRowMark agent={null} size={16} />
          </span>
          <span className="ss-n ss-n-as">
            <span className="ss-l">{t("rterm.name", { computer: p.label })}</span>
          </span>
        </button>
      ))}
    </>
  );
}

/** What a row on another computer's second line says of its connection; "" once connected (its last line shows). A
 *  start that was refused (the computer gone, another mode, the switch off, the `ssh -G` look) says its reason. */
export function remoteStateLine(rec: Pick<SessionRec, "remote" | "status" | "error">, now: number): string {
  const r = rec.remote;
  if (!r) return "";
  if (r.state === "refused") return rec.error ?? "";
  if (r.state === "connecting") return t("rterm.connecting");
  if (r.state === "waiting") return t("rterm.waiting", { n: Math.max(0, Math.ceil(((r.retryAt ?? now) - now) / 1000)), k: r.attempt ?? 1 });
  if (r.state === "ended") return t("rterm.endedShort");
  if (r.state === "stopped") return t("rterm.stoppedShort");
  if (r.state === "notmux") return t("rterm.noTmuxShort");
  return "";
}

/** While `on`, the time now, stepping every second (a row's reconnect countdown); 0 while off. */
export function useRemoteTick(on: boolean): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (!on) return setNow(0);
    setNow(Date.now());
    const h = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(h);
  }, [on]);
  return now;
}

// ---- End session's confirmation: one at a time, asked from a row's menu or a split card cell's -----------------------

let asking: { rec: SessionRec; at: { x: number; y: number } | null; back: (() => HTMLElement | null) | null } | null = null;
const subs = new Set<() => void>();
const tell = () => {
  for (const f of [...subs]) f();
};

/** Ask whether to end the tmux session of row `rec` on its computer (`at`: where the menu was, else the window's
 *  middle; `back`: what takes the keyboard when the card closes, the row's face). */
export function askEndRemote(rec: SessionRec, at: { x: number; y: number } | null = null, back: (() => HTMLElement | null) | null = null): void {
  asking = { rec, at, back };
  tell();
}

const W = 260;

/** The confirmation, mounted once in the TERMINALS list. Cancel is the default; End session runs the one fixed `ssh`
 *  (sessions.ts `endRemote`), and the row closes when it is done, or the card says why it could not. */
export function RemoteEndAsk() {
  const now = useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => asking,
    () => asking,
  );
  if (!now) return null;
  return <EndCard key={now.rec.id} rec={now.rec} at={now.at} back={now.back} />;
}

/** A non-modal confirmation beside the row, as Stop on a port is (PortStopConfirm): `topDialog.ts` orders the modal
 *  dialogs, which this is not. It keeps the keyboard itself: its default button on open and after an answer. */
function EndCard({ rec, at, back }: { rec: SessionRec; at: { x: number; y: number } | null; back: (() => HTMLElement | null) | null }) {
  const ref = useRef<HTMLDivElement>(null);
  const [st, setSt] = useState<"ask" | "busy" | "none" | { error: string }>("ask");
  /** Close this row's card only: an answer that comes after the card was dismissed and another row's opened leaves
   *  that one alone. The keyboard goes back to the row (or the New terminal button once the row is gone). */
  const close = (refocus = true) => {
    if (asking?.rec.id !== rec.id) return;
    asking = null;
    tell();
    // a click elsewhere put the keyboard where it went (perhaps a dialog above): it is not pulled back to the row
    if (refocus) (back?.()?.isConnected ? back() : document.querySelector<HTMLElement>('[data-testid="session-new"]'))?.focus();
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) closeRef.current(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  // an answer replaces the buttons: the default one takes the keyboard again, so Esc and Enter still reach the card
  useEffect(() => {
    if (st !== "ask" && st !== "busy") ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
  }, [st]);
  const computer = rec.onLabel || rec.on || "";
  const left = Math.max(6, Math.min(at?.x ?? (window.innerWidth - W) / 2, window.innerWidth - W - 6));
  const top = Math.max(6, Math.min(at?.y ?? window.innerHeight / 3, window.innerHeight - 140));
  return createPortal(
    <div
      ref={ref}
      className="th-confirm port-confirm"
      role="alertdialog"
      aria-modal="false"
      aria-label={t("rterm.endYes")}
      style={{ left, top, width: W }}
      data-testid="rterm-end-confirm"
      data-state={typeof st === "object" ? "error" : st}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          close();
        }
      }}
    >
      <p data-testid="rterm-end-text">{typeof st === "object" ? st.error : st === "none" ? t("rterm.endNone", { computer }) : t("rterm.endAsk", { computer })}</p>
      <div className="th-confirm-b">
        <button type="button" onClick={() => close()} data-default data-testid="rterm-end-cancel">
          {st === "none" ? t("ports.ok") : t("ss.cancel")}
        </button>
        {(st === "ask" || st === "busy") && (
          <button
            type="button"
            className="danger"
            disabled={st === "busy"}
            data-testid="rterm-end-yes"
            onClick={async () => {
              setSt("busy");
              // the row closes either way it ended; when there was nothing to end there, the card says so
              const got = await getSessions().endRemote(rec.id);
              // the card was dismissed meanwhile: its answer goes nowhere (another row's card may be open now)
              if (asking?.rec.id !== rec.id) return;
              if (!got.ok) setSt({ error: got.why });
              else if (got.none) setSt("none");
              else close();
            }}
          >
            {st === "busy" ? t("rterm.ending") : t("rterm.endYes")}
          </button>
        )}
      </div>
    </div>,
    document.body,
  );
}
