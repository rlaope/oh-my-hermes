// Settings › Remote machines › Hermes Cloud (BOUNDARY rule 88): auto-discovered Cloud machines from this
// computer's local default Hermes gateway (`/api/cloud/machines`), with Refresh, Wake (for sleeping machines),
// and Connect. omher never touches Nous tokens or contacts Nous Cloud directly.
import { useEffect, useState } from "react";
import { t } from "../i18n";
import { useStore } from "../state/store";
import { useServerMode } from "../app/remote";
import type { CloudMachine, CloudMachinesResult } from "../lib/protocol";

export const CloudGlyph = ({ size = 12 }: { size?: number }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.4"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M4.5 12.2h7.3a2.7 2.7 0 0 0 .3-5.4 3.8 3.8 0 0 0-7.3-.8A2.5 2.5 0 0 0 4.5 12.2Z" />
  </svg>
);

export interface CloudMachineEntry {
  machine: CloudMachine;
  orgName: string;
  accountEmail: string;
  accountId: string;
  canConnect: boolean;
}

/** Flat list of non-self Hermes Cloud machines from the current snapshot. */
export function selectCloudMachines(cloud: CloudMachinesResult | null): CloudMachineEntry[] {
  if (!cloud?.supported) return [];
  const out: CloudMachineEntry[] = [];
  for (const acc of cloud.accounts) {
    for (const m of acc.machines) {
      if (m.self) continue;
      out.push({
        machine: m,
        orgName: acc.org_name,
        accountEmail: acc.email || acc.name,
        accountId: m.account_id || acc.id,
        canConnect: acc.can_connect,
      });
    }
  }
  return out;
}

export function CloudMachines() {
  const s = useStore();
  const remote = useServerMode().mode === "remote";
  const [busyId, setBusyId] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    if (!remote && s.cloud === null && !s.cloudLoading) {
      void s.loadCloud({ quiet: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [remote]);

  if (remote) return null;

  const cloud = s.cloud;
  const refreshing = s.cloudLoading;
  const accounts = cloud?.accounts ?? [];

  const onRefresh = async (accountId?: string) => {
    setErr("");
    setNote("");
    try {
      await s.loadCloud({ refresh: true, accountId });
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    }
  };

  const onWake = async (m: CloudMachine) => {
    setBusyId(`wake:${m.id}`);
    setErr("");
    setNote("");
    try {
      const r = await s.cloudStart(m.id, m.account_id || undefined);
      setNote(r.message || t("cloud.waking", { name: m.name }));
      await s.loadCloud({ quiet: true });
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    } finally {
      setBusyId(null);
    }
  };

  const onConnect = async (m: CloudMachine) => {
    setBusyId(`connect:${m.id}`);
    setErr("");
    setNote("");
    try {
      const r = await s.cloudConnect(m.id, m.account_id || undefined);
      setNote(r.message || t("cloud.connectedNote", { name: m.name }));
      await s.loadCloud({ quiet: true });
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="cloud-set" data-testid="cloud-machines">
      <div className="st-gh cloud-gh">
        <span>{t("cloud.title")}</span>
        <button
          type="button"
          className="st-btn cloud-ref"
          disabled={refreshing}
          onClick={() => void onRefresh()}
          data-testid="cloud-refresh"
        >
          {refreshing ? t("cloud.refreshing") : t("cloud.refresh")}
        </button>
      </div>
      <div className="st-grp">
        {!cloud ? (
          <div className="st-row">
            <div className="st-k">
              <span>{t("cloud.loading")}</span>
            </div>
          </div>
        ) : !cloud.supported ? (
          <div className="st-row" data-testid="cloud-unsupported">
            <div className="st-k">
              <b>{t("cloud.unsupportedTitle")}</b>
              <span>{cloud.line || t("cloud.unsupportedHint")}</span>
            </div>
          </div>
        ) : accounts.length === 0 ? (
          <div className="st-row" data-testid="cloud-empty">
            <div className="st-k">
              <b>{t("cloud.emptyTitle")}</b>
              <span>{cloud.line || t("cloud.emptyHint")}</span>
            </div>
          </div>
        ) : (
          accounts.map((acc) => {
            const label = [acc.org_name, acc.email || acc.name].filter(Boolean).join(" · ") || acc.id || t("cloud.account");
            return (
              <div key={acc.id || label} className="cloud-acc" data-testid={`cloud-account-${acc.id || "default"}`}>
                <div className="st-row cloud-acc-head">
                  <div className="st-k">
                    <b className="st-kt">
                      <CloudGlyph size={12} />
                      {label}
                    </b>
                    {acc.error && <span className="cloud-err-inline">{acc.error}</span>}
                  </div>
                </div>
                {acc.machines.length === 0 ? (
                  <div className="st-row">
                    <div className="st-k">
                      <span>{t("cloud.noMachines")}</span>
                    </div>
                  </div>
                ) : (
                  acc.machines.map((m) => {
                    const linked = !!m.connection_id && !m.disconnected;
                    const dotState = m.missing
                      ? "failed"
                      : m.asleep
                        ? "asleep"
                        : linked
                          ? "connected"
                          : "ready";
                    const statusLabel = m.self
                      ? t("cloud.thisMachine")
                      : m.missing
                        ? t("cloud.missing")
                        : m.asleep
                          ? t("cloud.asleep")
                          : linked
                            ? t("cloud.connected")
                            : t("cloud.running");
                    const waking = busyId === `wake:${m.id}`;
                    const connecting = busyId === `connect:${m.id}`;
                    return (
                      <div
                        key={m.id}
                        className="st-row peer-row cloud-row"
                        data-testid={`cloud-machine-${m.id}`}
                        data-asleep={m.asleep ? "true" : "false"}
                      >
                        <div className="st-k">
                          <b className="st-kt">
                            <CloudGlyph size={12} />
                            <span>{m.name}</span>
                            {m.self && <span className="cloud-tag">{t("cloud.thisMachine")}</span>}
                          </b>
                          <span className="peer-row-h">
                            <i className={`peer-dot ${dotState}`} aria-hidden="true" />
                            <span>{statusLabel}</span>
                            {m.gateway_state && m.gateway_state !== "unknown" && (
                              <span className="cloud-meta">· {m.gateway_state}</span>
                            )}
                          </span>
                        </div>
                        {!m.self && !m.missing && (
                          <div className="st-v peer-acts">
                            {m.asleep ? (
                              <button
                                type="button"
                                className="st-btn"
                                disabled={!!busyId}
                                onClick={() => void onWake(m)}
                                data-testid={`cloud-wake-${m.id}`}
                              >
                                {waking ? t("cloud.wakingBtn") : t("cloud.wake")}
                              </button>
                            ) : !linked && acc.can_connect ? (
                              <button
                                type="button"
                                className="st-btn"
                                disabled={!!busyId}
                                onClick={() => void onConnect(m)}
                                data-testid={`cloud-connect-${m.id}`}
                              >
                                {connecting ? t("cloud.connectingBtn") : t("cloud.connect")}
                              </button>
                            ) : null}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            );
          })
        )}
      </div>
      {note && (
        <p className="cloud-note" role="status" data-testid="cloud-note">
          {note}
        </p>
      )}
      {err && (
        <p className="peer-warn" role="alert" data-testid="cloud-error">
          {err}
        </p>
      )}
    </div>
  );
}
