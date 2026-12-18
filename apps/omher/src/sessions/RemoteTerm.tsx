// A TERMINALS row on another computer (BOUNDARY rule 68), in the sidebar: the + menu's "On <computer>" items, the
// row's connection line, and End session's confirmation. The row itself is a TermRow (SessionsSection.tsx); sessions.ts
// starts, reconnects and ends it (rterm.ts holds the rules).
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { serverLabel, useServerMode } from "../app/remote";
import { usePeers } from "../peers/links";
import { getPeersHost } from "../peers/host";
import type { AttachSeed } from "../peers/AttachCard";
import { getSessions } from "./sessions";
import { onTermSettings, readTermSettings } from "./term/settings";
import { TermRowMark } from "./TermRowMark";
import { SERVER } from "./rterm";
import type { SessionRec } from "./agents";
import { ChevronRight } from "../ui/icons";
import { PlusIcon } from "../ui";
import { CloudGlyph, type CloudMachineEntry } from "../peers/CloudMachines";

export const LaptopGlyph = ({ size = 12 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="2.5" y="3" width="11" height="7.5" rx="1.2" />
    <path d="M1 12.5h14" />
  </svg>
);

export const MachineGlyph = ({ size = 12 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="2" y="2.5" width="12" height="8.5" rx="1.4" />
    <path d="M5.5 13.5h5M8 11v2.5" />
  </svg>
);

export const AddMachineGlyph = ({ size = 13 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M8.5 2.5H3.4A1.4 1.4 0 0 0 2 3.9v5.7A1.4 1.4 0 0 0 3.4 11h9.2a1.4 1.4 0 0 0 1.4-1.4V8" />
    <path d="M5.5 13.5h5M8 11v2.5" />
    <path d="M12.5 1.8v4.4M10.3 4h4.4" />
  </svg>
);

const BoltGlyph = () => (
  <svg width="11" height="11" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M7.8 1.5 3 8h4l-.8 4.5L11 6H7l.8-4.5Z" />
  </svg>
);

export interface RemoteDevice {
  on: string;
  label: string;
  host?: string;
  mode: "hermes" | "ssh" | "server";
  state: "connected" | "ready" | "connecting" | "reconnecting" | "failed";
  ready: boolean;
}

/** Where a new row on another computer can run now: each connected or SSH-ready Remote machine, or, in remote-only
 *  mode, the server; none while Settings › Terminal's switch is off. */
export function useRemotePlaces(): { on: string; label: string }[] {
  const peers = usePeers();
  const server = useServerMode();
  const on = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  if (!on) return [];
  if (server.mode === "remote") return [{ on: SERVER, label: serverLabel(server) || SERVER }];
  return peers.filter((p) => p.state === "connected" || p.state === "ready" || p.mode === "ssh").map((p) => ({ on: p.id, label: p.label }));
}

/** Full list of registered remote computers for the device selector (including offline/connecting Hermes peers). */
export function useRemoteDevices(): RemoteDevice[] {
  const peers = usePeers();
  const server = useServerMode();
  const on = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  if (!on) return [];
  if (server.mode === "remote") {
    return [{ on: SERVER, label: serverLabel(server) || SERVER, mode: "server", state: "connected", ready: true }];
  }
  return peers
    .filter((p) => p.state !== "removed")
    .map((p) => {
      const mode = p.mode === "ssh" ? "ssh" : "hermes";
      const state: RemoteDevice["state"] =
        mode === "ssh"
          ? "ready"
          : p.state === "connected" || p.state === "connecting" || p.state === "reconnecting" || p.state === "failed"
            ? p.state
            : "connecting";
      return {
        on: p.id,
        label: p.label,
        host: p.host,
        mode,
        state,
        ready: state === "connected" || state === "ready",
      };
    });
}

/** 1-depth horizontal device rail at the top of the centered Cmd+T launcher: every registered computer is 1 click
 *  (no nested drawer needed to switch devices), while the right-side trigger opens quick SSH connect / Add machine. */
export function RemoteDeviceRail({
  device,
  devices,
  cloudMachines = [],
  remoteOnlyMode,
  quickOpen,
  onPick,
  onToggleQuick,
}: {
  device: string;
  devices: RemoteDevice[];
  cloudMachines?: CloudMachineEntry[];
  remoteOnlyMode: boolean;
  quickOpen: boolean;
  onPick: (id: string) => void;
  onToggleQuick: () => void;
}) {
  return (
    <div className="ss-dev-rail" role="tablist" aria-label={t("rterm.pickDevice")} data-testid="session-device-rail">
      <div className="ss-dev-tabs">
        <button
          type="button"
          role="tab"
          aria-selected={device === "local"}
          className={`ss-dev-tab${device === "local" ? " on" : ""}`}
          onClick={() => onPick("local")}
          data-testid="session-device-local"
        >
          <LaptopGlyph size={12} />
          <span className="ss-dev-tab-nm">{t("rterm.thisComputer")}</span>
        </button>
        {devices.map((d) => (
          <button
            key={d.on}
            type="button"
            role="tab"
            aria-selected={device === d.on}
            className={`ss-dev-tab${device === d.on ? " on" : ""}${!d.ready ? " dim" : ""}`}
            title={d.host || d.label}
            onClick={() => onPick(d.on)}
            data-testid={`session-device-${d.on}`}
          >
            <span className={`ss-dev-dot ${d.state}`} aria-hidden="true" />
            <span className="ss-dev-tab-nm">{d.label}</span>
            {d.mode === "ssh" && <span className="ss-dev-tab-tag">{t("rterm.sshOnly")}</span>}
          </button>
        ))}
        {cloudMachines.map((c) => {
          const cid = `cloud:${c.machine.id}`;
          const linked = !!c.machine.connection_id && !c.machine.disconnected;
          const dot = c.machine.asleep ? "asleep" : linked ? "connected" : "ready";
          return (
            <button
              key={cid}
              type="button"
              role="tab"
              aria-selected={device === cid}
              className={`ss-dev-tab${device === cid ? " on" : ""}${c.machine.asleep ? " dim" : ""}`}
              title={[c.orgName, c.machine.name].filter(Boolean).join(" · ")}
              onClick={() => onPick(cid)}
              data-testid={`session-device-cloud-${c.machine.id}`}
            >
              <span className={`ss-dev-dot ${dot}`} aria-hidden="true" />
              <CloudGlyph size={11} />
              <span className="ss-dev-tab-nm">{c.machine.name}</span>
              <span className="ss-dev-tab-tag">{t("cloud.badge")}</span>
            </button>
          );
        })}
      </div>
      {!remoteOnlyMode && (
        <button
          type="button"
          className={`ss-dev-add-btn${quickOpen ? " on" : ""}`}
          aria-haspopup="menu"
          aria-expanded={quickOpen}
          aria-label={t("rterm.addMachine")}
          title={t("rterm.pickDeviceTip")}
          onClick={onToggleQuick}
          data-testid="session-device-trigger"
          data-device={device}
        >
          <PlusIcon size={11} />
          <span>{t("rterm.addMachine")}</span>
        </button>
      )}
    </div>
  );
}

/** Lightweight inline quick-connect strip inside the centered Cmd+T launcher: ~/.ssh/config shortcuts + Connect computer… */
export function RemoteQuickConnectStrip({
  devices,
  remoteOnlyMode,
  onConnect,
}: {
  devices: RemoteDevice[];
  remoteOnlyMode: boolean;
  onConnect: (seed: AttachSeed) => void;
}) {
  const [sshHosts, setSshHosts] = useState<string[]>([]);
  useEffect(() => {
    if (remoteOnlyMode) return;
    let live = true;
    void getPeersHost()
      .hosts()
      .then((h) => live && setSshHosts(h))
      .catch(() => live && setSshHosts([]));
    return () => {
      live = false;
    };
  }, [remoteOnlyMode]);

  if (remoteOnlyMode) return null;
  const savedHosts = new Set(devices.map((d) => (d.host ?? "").toLowerCase()));
  const quickHosts = sshHosts.filter((h) => !savedHosts.has(h.toLowerCase())).slice(0, 4);

  return (
    <div className="ss-dev-quickstrip" role="group" aria-label={t("rterm.sshConfigQuick")} data-testid="session-device-drawer">
      {quickHosts.length > 0 && (
        <div className="ss-dev-qhosts">
          <span className="ss-dev-qlabel">{t("rterm.sshConfigQuick")}</span>
          <div className="ss-dev-qchips">
            {quickHosts.map((h) => (
              <button
                key={h}
                type="button"
                className="ss-dev-qchip"
                onClick={() => onConnect({ host: h })}
                data-testid={`session-device-quick-${h}`}
              >
                <span className="ss-dev-ic bolt">
                  <BoltGlyph />
                </span>
                <span>{h}</span>
                <ChevronRight size={9} />
              </button>
            ))}
          </div>
        </div>
      )}
      <button type="button" className="ss-dev-qadd" onClick={() => onConnect({})} data-testid="session-device-add">
        <PlusIcon size={11} />
        <span>{t("rterm.addMachine")}</span>
      </button>
    </div>
  );
}

/** Legacy flat items kept as an empty export for compatibility; the device rail in the launcher replaces them. */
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
