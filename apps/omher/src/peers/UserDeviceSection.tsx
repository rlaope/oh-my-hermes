// Settings › General › Your computer (OMHER-BOUNDARY rule 92): opt-in control for letting
// remote or Hermes Cloud agents act on this computer through the Rust execution authority.
// Default is Off; switching Off or pressing "Revoke all & Stop" clears grants and kills children.

import { useEffect, useState } from "react";
import { t, type Key } from "../i18n";
import type { DeviceMode } from "../lib/protocol";
import { revokeAllUserDevice, setUserDeviceMode, useUserDevice } from "../lib/userDevice";
import { Seg } from "../chat/model/Seg";
import { useStore } from "../state/store";
import "./userDevice.css";

function formatTtl(seconds: number): string {
  const clamped = Math.max(0, seconds);
  if (clamped < 60) return `${clamped}s`;
  const m = Math.ceil(clamped / 60);
  return `${m}m`;
}

const OUTCOME_KEY: Record<string, Key> = {
  ok: "ud.outcome.ok",
  nonzero: "ud.outcome.nonzero",
  timeout: "ud.outcome.timeout",
  cancelled: "ud.outcome.cancelled",
  refused: "ud.outcome.refused",
  revoked: "ud.outcome.revoked",
  spawn_failed: "ud.outcome.spawnFailed",
};

function outcomeLabel(outcome: string): string {
  const key = OUTCOME_KEY[outcome];
  return key ? t(key) : outcome;
}

export function UserDeviceSection() {
  const s = useStore();
  const { state, refresh } = useUserDevice();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [elapsed, setElapsed] = useState(0);

  const mode: DeviceMode = state?.mode ?? "off";
  const grants = state?.grants ?? [];
  const audit = state?.audit ?? [];
  const running = state?.running_count ?? 0;

  // Keep grant TTL countdown live while grants exist and re-sync when any expires.
  useEffect(() => {
    setElapsed(0);
    if (grants.length === 0) return;
    const minTtl = Math.min(...grants.map((g) => g.expires_in_s));
    let secs = 0;
    const id = window.setInterval(() => {
      secs += 1;
      setElapsed(secs);
      if (secs >= Math.max(1, minTtl)) {
        void refresh();
      }
    }, 1000);
    return () => window.clearInterval(id);
  }, [grants, refresh]);

  const onMode = async (next: string) => {
    if (busy || next === mode) return;
    if (next !== "off" && next !== "ask" && next !== "always") return;
    setBusy(true);
    setErr("");
    try {
      await setUserDeviceMode(next, s.declareDevice);
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const onRevokeAll = async () => {
    if (busy) return;
    setBusy(true);
    setErr("");
    try {
      await revokeAllUserDevice(s.declareDevice);
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const canRevoke = mode !== "off" || grants.length > 0 || running > 0;

  return (
    <div data-testid="user-device-section">
      <div className="st-gh">{t("ud.section")}</div>
      <div className="st-grp">
        <div className="st-row">
          <div className="st-k">
            <b>{t("ud.modeTitle")}</b>
            <span>{t("ud.modeHint")}</span>
          </div>
          <div className="st-v">
            <Seg
              small
              label={t("ud.modeTitle")}
              value={mode}
              onChange={(v: string) => void onMode(v)}
              options={[
                { value: "off", label: t("ud.modeOff") },
                { value: "ask", label: t("ud.modeAsk") },
                { value: "always", label: t("ud.modeAlways") },
              ]}
              testId="ud-mode"
            />
          </div>
        </div>

        {mode === "always" && (
          <p className="ud-warn" role="note" data-testid="ud-always-warn">
            {t("ud.alwaysWarn")}
          </p>
        )}

        {state && !state.shell_available && (
          <p className="ud-warn" role="note" data-testid="ud-no-shell">
            {t("ud.noShell")}
          </p>
        )}

        <div className="st-row">
          <div className="st-k">
            <b>{t("ud.grantsTitle")}</b>
            <span>
              {grants.length > 0 || running > 0
                ? t("ud.grantsActive", { grants: grants.length, running })
                : t("ud.grantsNone")}
            </span>
          </div>
          <div className="st-v">
            <button
              type="button"
              className="ud-revoke-btn"
              disabled={!canRevoke || busy}
              onClick={() => void onRevokeAll()}
              data-testid="device-revoke-all"
            >
              {t("ud.revokeAll")}
            </button>
          </div>
        </div>

        {grants.length > 0 && (
          <ul className="ud-list" data-testid="ud-grants-list">
            {grants.map((g) => (
              <li key={g.id_prefix} className="ud-item">
                <div className="ud-item-main">
                  <span className="ud-badge">{g.scope === "session" ? t("ud.scopeSession") : t("ud.scopeOnce")}</span>
                  <span className="ud-badge">{g.tool}</span>
                  <span className="ud-summary" title={g.summary}>{g.summary}</span>
                </div>
                <span className="ud-meta">{formatTtl(g.expires_in_s - elapsed)}</span>
              </li>
            ))}
          </ul>
        )}

        {audit.length > 0 && (
          <div data-testid="ud-audit-section">
            <div className="st-row">
              <div className="st-k">
                <b>{t("ud.auditTitle")}</b>
                <span>{t("ud.auditHint")}</span>
              </div>
            </div>
            <ul className="ud-list" data-testid="ud-audit-list">
              {audit.slice(0, 10).map((entry) => (
                <li key={`${entry.at_ms}-${entry.exec_id}`} className="ud-item">
                  <div className="ud-item-main">
                    <span className={`ud-badge ${entry.outcome === "ok" ? "ok" : "bad"}`}>
                      {entry.exit_code !== null ? t("ud.exitCode", { code: entry.exit_code }) : outcomeLabel(entry.outcome)}
                    </span>
                    <span className="ud-badge">{entry.tool}</span>
                    <span className="ud-summary" title={entry.summary}>{entry.summary}</span>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        {err && (
          <p className="ud-err" role="alert" data-testid="ud-error">
            {err}
          </p>
        )}
      </div>
    </div>
  );
}
