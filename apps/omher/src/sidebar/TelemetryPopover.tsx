// Wave 9: Read-only PC Health Telemetry Popover + SSH host discovery (BOUNDARY rule 101).
// Uses bridge `system.telemetry` (pure Python stdlib, 0 subprocesses, 0-bot peer forwarding)
// and existing `getPeersHost().hosts()` (reuses `src-tauri/src/peers.rs`).
import { useEffect, useRef, useState, type RefObject } from "react";
import "./telemetry.css";
import type { SystemTelemetry } from "../lib/protocol";
import { getStore, useBridgeConnection } from "../state/store";
import { Popover } from "../ui";
import { usePeers } from "../peers/links";
import { getPeersHost } from "../peers/host";
import { t } from "../i18n";

function fmtGB(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  return `${(bytes / 1e9).toFixed(1)} GB`;
}

const percent = (v: number | null) => v !== null && v >= 0 && v <= 100 && Number.isFinite(v) ? `${Math.round(v)}%` : "—";

const load = (v: number | null) => v !== null && v >= 0 && Number.isFinite(v) ? v.toFixed(2) : "—";

function fmtUptime(sec: number | null): string {
  if (sec === null || sec < 0 || !Number.isFinite(sec)) return "—";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

type Reading = { source: string; data?: SystemTelemetry; error?: string };

// A host switch invalidates the displayed reading synchronously. An effect cleanup also
// excludes earlier answers after a refresh, a closed popover or a replacement connection.
function useTelemetry(source: string | null, peer: string) {
  const [reading, setReading] = useState<Reading | null>(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    setReading(null);
    if (!source) return;
    let live = true;
    void getStore().actions.systemTelemetry(peer || undefined).then(
      data => {
        if (!live) return;
        if ((data?.peer ?? "") !== peer || !data) setReading({ source, error: t("tel.wrongPeer") });
        else setReading({ source, data });
      },
      e => {
        if (live) setReading({ source, error: e?.message || String(e) });
      },
    );
    return () => { live = false; };
  }, [source, peer, refresh]);

  const result = reading?.source === source ? reading : null;
  return { data: result?.data, err: result?.error, loading: !!source && !result, reload: () => setRefresh(n => n + 1) };
}

export function TelemetryPopover({ open, onClose, anchor }: {
  open: boolean; onClose: () => void; anchor: RefObject<HTMLElement | null>;
}) {
  const connection = useBridgeConnection();
  const connected = connection !== null;
  const peers = usePeers().filter(p => p.mode !== "ssh" && p.state === "connected");
  const [selectedPeer, setSelectedPeer] = useState("");
  const machine = peers.find(p => p.id === selectedPeer);
  const online = connected && (!selectedPeer || !!machine);
  const source = open && online ? JSON.stringify([connection, selectedPeer, machine?.host, machine?.connected_at]) : null;
  const { data, loading, err, reload } = useTelemetry(source, selectedPeer);
  const [sshHosts, setSshHosts] = useState<string[]>([]);

  useEffect(() => {
    setSshHosts([]);
    if (!open || !connected) return;
    let live = true;
    void getPeersHost().hosts().then(
      list => { if (live) setSshHosts(list); },
      () => {},
    );
    return () => { live = false; };
  }, [open, connected, connection]);

  return (
    <Popover anchor={anchor} side="top" open={open} onClose={onClose} width="min(320px, 92vw)" label={t("tel.title")} className="tel-pop">
      <div className="tel-card" data-testid="telemetry-popover">
        <div className="tel-head">
          <strong className="tel-title">{t("tel.title")}</strong>
          <button
            type="button"
            className="tel-ref"
            disabled={!online || loading}
            aria-label={t("tel.refresh")}
            onClick={reload}
            data-testid="telemetry-refresh"
          >
            ↻
          </button>
        </div>
        <div className="tel-peers" role="group" aria-label={t("tel.peers")} data-testid="telemetry-peers">
          <button
            type="button"
            aria-pressed={selectedPeer === ""}
            className={`tel-peer-btn${selectedPeer === "" ? " on" : ""}`}
            onClick={() => setSelectedPeer("")}
            data-testid="telemetry-peer-local"
          >
            {t("tel.local")}
          </button>
          {peers.map((p) => (
            <button
              key={p.id}
              type="button"
              aria-pressed={selectedPeer === p.id}
              className={`tel-peer-btn${selectedPeer === p.id ? " on" : ""}`}
              onClick={() => setSelectedPeer(p.id)}
              data-testid={`telemetry-peer-${p.id}`}
            >
              {p.label || p.host}
            </button>
          ))}
        </div>
        {!online && <p className="tel-note" role="status" data-testid="telemetry-offline">
          {t("tel.offline", { name: machine?.label || selectedPeer || t("tel.local") })}
        </p>}
        {loading && !data && <p className="tel-note" role="status">{t("tel.loading")}</p>}
        {err && (
          <p className="tel-err" role="alert" data-testid="telemetry-error">
            {t("tel.error", { error: err })}
          </p>
        )}
        {data && (
          <div className="tel-grid" data-testid="telemetry-metrics">
            <div className="tel-metric">
              <span className="tel-k">{t("tel.cpu")}</span>
              <span className="tel-v" data-testid="telemetry-cpu">
                {percent(data.cpu_percent)}
              </span>
            </div>
            <div className="tel-metric">
              <span className="tel-k">{t("tel.ram")}</span>
              <span className="tel-v" data-testid="telemetry-ram">
                {data.mem_total_bytes > 0 ? `${fmtGB(data.mem_used_bytes)} / ${fmtGB(data.mem_total_bytes)}` : "—"}
              </span>
            </div>
            <div className="tel-metric">
              <span className="tel-k">{t("tel.load")}</span>
              <span className="tel-v" data-testid="telemetry-load">
                {[data.load_1m, data.load_5m, data.load_15m].map(load).join(" · ")}
              </span>
            </div>
            <div className="tel-metric">
              <span className="tel-k">{t("tel.uptime")}</span>
              <span className="tel-v" data-testid="telemetry-uptime">
                {fmtUptime(data.uptime_s)}
              </span>
            </div>
            <div className="tel-metric tel-metric-wide">
              <span className="tel-k">{t("tel.disk")}</span>
              <span className="tel-v" data-testid="telemetry-disk">
                {data.disk_total_bytes > 0
                  ? `${fmtGB(data.disk_used_bytes)} / ${fmtGB(data.disk_total_bytes)} (${percent(data.disk_percent)})`
                  : "—"}
              </span>
            </div>
          </div>
        )}
        {!selectedPeer && connected && <div className="tel-ssh" data-testid="telemetry-ssh-hosts">
          <div className="tel-ssh-h">{t("tel.sshHosts")}</div>
          {sshHosts.length === 0 ? (
            <div className="tel-note">{t("tel.sshEmpty")}</div>
          ) : (
            <div className="tel-ssh-list">
              {sshHosts.slice(0, 12).map((h) => (
                <span key={h} className="tel-ssh-chip" data-testid="telemetry-ssh-host">
                  {h}
                </span>
              ))}
            </div>
          )}
        </div>}
      </div>
    </Popover>
  );
}

/** Compact PC telemetry trigger pill for sidebar / mobile header. */
export function TelemetryChip() {
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLButtonElement>(null);
  return (
    <span className="tel-wrap">
      <button
        type="button"
        ref={anchor}
        className="nav nav-i tel-trigger"
        aria-label={t("tel.open")}
        aria-expanded={open}
        title={t("tel.open")}
        onClick={() => setOpen((v) => !v)}
        data-testid="telemetry-trigger"
      >
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
          <rect x="2.5" y="3" width="11" height="8" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M5.5 13h5M8 11v2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        <span className="vh">{t("tel.open")}</span>
      </button>
      <TelemetryPopover anchor={anchor} open={open} onClose={() => setOpen(false)} />
    </span>
  );
}
