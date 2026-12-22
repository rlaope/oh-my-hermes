// A TERMINALS row's listening ports (termPorts.ts, BOUNDARY rule 61): up to two `:3000` chips on its second line
// (a click opens http://localhost:3000 in the system browser), "+N" for the rest, every port in the row's menu with
// its Stop, and the confirm a Stop asks first. The shell checks again before it ends anything: this side only names
// the row, the port and the program the person confirmed.
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { createPortal } from "react-dom";
import { useNarrow } from "../app/narrow";
import { t } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { isPhoneWeb } from "../preview/proxy";
import { openPreview } from "../preview/state";
import { getHost } from "./host";
import { getSessions } from "./sessions";
import { onTermSettings, readTermSettings } from "./term/settings";
import { chipsOf, clearPorts, drawnRows, ownerOfPort, portsOf, portUrl, setPorts, startPortsPoll, useDrawnRow, useTermPorts, type PortStop, type TermPort } from "./termPorts";

const NONE: TermPort[] = [];

/** The poll, started at the first row drawn and kept for the app's life (it asks nothing while nothing is drawn). */
let started = false;
function startPoll(): void {
  if (started || typeof window === "undefined") return;
  started = true;
  const host = getHost();
  startPortsPoll({
    on: () => readTermSettings().ports,
    inFront: () => !document.hidden && document.hasFocus(),
    rows: () => {
      const s = getSessions();
      const list = s.getState().list;
      return drawnRows().flatMap((id) => {
        const pty = s.ptyOf(id);
        return list.some((r) => r.id === id && r.status === "running") && pty !== null ? [{ id, pty }] : [];
      });
    },
    ...(host.termPorts ? { ask: (ptys: number[]) => host.termPorts!(ptys) } : {}),
  });
  // the switch going off takes every chip away at once, not at the next tick
  onTermSettings((s) => {
    if (!s.ports) clearPorts();
  });
}

/** Row `id`'s ports while it is drawn and runs (only then is it asked about); none otherwise. */
export function useRowPorts(id: string, live: boolean): TermPort[] {
  useDrawnRow(id, live, startPoll);
  const ports = useTermPorts(id);
  return live && ports[0] && ownerOfPort(id, ports[0]) === getSessions().ptyOf(id) ? ports : NONE;
}

/** Menu rows the ports add to a row's menu: one per port and the separator under them. */
export const portMenuRows = (ports: readonly TermPort[]): number => (ports.length ? ports.length + 0.5 : 0);

/** Room the chips take at the end of the row's second line, so its text stops before them. */
export function portsWidth(ports: readonly TermPort[]): number {
  const { shown, more } = chipsOf(ports);
  // 10px monospace is about 6px a character, plus the chip's padding (and the dot of a port others can reach)
  const chip = (text: string, wide = false) => text.length * 6 + 6 + (wide ? 6 : 0);
  return [...shown.map((p) => chip(`:${p.port}`, p.wide)), ...(more ? [chip(`+${more}`)] : [])].reduce((a, w) => a + w + 2, 6);
}

/** Open port `p` of this computer: in phone/narrow or remote-web mode, or when opt-in `term.preview` is enabled,
 *  opens the built-in preview inside omher; otherwise (desktop default OFF) opens `http://localhost:<port>` in the
 *  system browser (rule 22's link opener). */
const openPort = (p: TermPort, narrow: boolean) => {
  if (narrow || isPhoneWeb() || readTermSettings().preview) {
    openPreview(p.port, p.name);
    return;
  }
  void openExternal(portUrl(p.port));
};

const chipTip = (p: TermPort) => t("ports.chipTip", { name: p.name, port: p.port }) + (p.wide ? ` · ${t("ports.wide")}` : "");

/** The chips at the end of a row's second line: the first two ports by number, "+N" for the rest (it opens the
 *  row's menu, which lists them all). A port other computers can reach carries a dot. */
export function PortChips({ ports, onMore }: { ports: readonly TermPort[]; onMore: (e: MouseEvent<HTMLButtonElement>) => void }) {
  const narrow = useNarrow();
  if (!ports.length) return null;
  const { shown, more } = chipsOf(ports);
  return (
    // a press here is a click on a chip, never the start of dragging the row
    <span className="tr-ports" role="group" aria-label={t("ports.list")} data-testid="term-ports" onPointerDown={(e) => e.stopPropagation()}>
      {shown.map((p) => (
        <button key={p.port} type="button" className={`tr-port${p.wide ? " wide" : ""}`} data-testid="term-port" data-port={p.port} data-wide={p.wide ? "true" : undefined} title={chipTip(p)} aria-label={chipTip(p)} onClick={() => openPort(p, narrow)}>
          :{p.port}
        </button>
      ))}
      {more > 0 && (
        <button type="button" className="tr-port more" data-testid="term-port-more" title={t("ports.more", { n: more })} aria-label={t("ports.more", { n: more })} onClick={onMore}>
          +{more}
        </button>
      )}
    </span>
  );
}

/** Every port of the row at the top of its menu: the port and its program (opens it in the browser) and its Stop. */
export function PortMenuLines({ ports, dismiss, onStop }: { ports: readonly TermPort[]; dismiss: () => void; onStop: (p: TermPort) => void }) {
  const narrow = useNarrow();
  return (
    <div className="row-ports" data-testid="port-menu">
      {ports.map((p) => (
        <div className="row-port" key={p.port} data-port={p.port}>
          <button
            type="button"
            role="menuitem"
            className={`row-mi rp-open${p.wide ? " wide" : ""}`}
            data-testid="port-menu-open"
            title={chipTip(p)}
            aria-label={`${t("ports.open", { port: p.port })} · ${p.name}${p.wide ? ` · ${t("ports.wide")}` : ""}`}
            onClick={() => {
              dismiss();
              openPort(p, narrow);
            }}
          >
            <span className="rp-n">:{p.port}</span>
            <span className="rp-name">{p.name}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            className="row-mi rp-stop"
            data-testid="port-menu-stop"
            title={t("ports.stop", { name: p.name, port: p.port })}
            aria-label={t("ports.stop", { name: p.name, port: p.port })}
            onClick={() => {
              dismiss();
              onStop(p);
            }}
          >
            {t("ports.stopShort")}
          </button>
        </div>
      ))}
      <div className="row-sep" />
    </div>
  );
}

/** Ask the shell to stop the program of row `id` that holds `p` (it checks again first). A stopped one leaves the row's
 *  chips at once; the next look confirms it. */
export async function stopPort(id: string, p: TermPort): Promise<PortStop> {
  const host = getHost();
  const pty = ownerOfPort(id, p);
  if (pty === undefined || pty !== getSessions().ptyOf(id) || !host.termPortStop || !readTermSettings().ports) return "gone";
  const got = await host.termPortStop(pty, p.port, p.name);
  if (ownerOfPort(id, p) === pty && (got === "stopped" || got === "gone")) {
    setPorts(id, portsOf(id).filter((x) => x !== p), pty);
  }
  return got === "stopped" ? "stopped" : "gone";
}

const W = 248;

/** The confirm a Stop asks first, naming the program and the port. Cancel (the default, Escape, a press outside)
 *  sends nothing; Stop asks the shell, which ends the program only if it still holds that port in that row. When it
 *  does not, this says the program is gone and nothing was stopped. */
export function PortStopConfirm({ at, port, stop, back, onClose }: { at: { x: number; y: number }; port: TermPort; stop: () => Promise<PortStop>; back?: () => HTMLElement | null; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [st, setSt] = useState<"ask" | "busy" | "gone" | { error: string }>("ask");
  const close = () => {
    onClose();
    back?.()?.focus();
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) closeRef.current();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  useEffect(() => {
    if (st === "gone" || typeof st === "object") ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
  }, [st]);
  const vars = { name: port.name, port: port.port };
  const text = st === "gone" ? t("ports.gone", vars) : typeof st === "object" ? t("ports.failed", { error: st.error }) : t("ports.stopAsk", vars);
  const left = Math.max(6, Math.min(at.x, window.innerWidth - W - 6));
  const top = Math.max(6, Math.min(at.y, window.innerHeight - 120));
  return createPortal(
    <div
      ref={ref}
      className="th-confirm port-confirm"
      role="alertdialog"
      aria-modal="false"
      aria-label={t("ports.stop", vars)}
      style={{ left, top, width: W }}
      data-testid="port-confirm"
      data-state={typeof st === "object" ? "error" : st}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          close();
        }
      }}
    >
      <p data-testid="port-confirm-text">{text}</p>
      <div className="th-confirm-b">
        {st === "ask" || st === "busy" ? (
          <>
            <button type="button" onClick={close} data-default data-testid="port-cancel">
              {t("ports.cancel")}
            </button>
            <button
              type="button"
              className="danger"
              disabled={st === "busy"}
              data-testid="port-stop-yes"
              onClick={async () => {
                setSt("busy");
                try {
                  const got = await stop();
                  if (!ref.current) return;
                  if (got === "stopped") close();
                  else setSt("gone");
                } catch (e) {
                  setSt({ error: e instanceof Error ? e.message : String(e) });
                }
              }}
            >
              {t("ports.stopYes")}
            </button>
          </>
        ) : (
          <button type="button" onClick={close} data-default data-testid="port-ok">
            {t("ports.ok")}
          </button>
        )}
      </div>
    </div>,
    document.body,
  );
}
