// Settings › General › Notifications: closed-app self-hosted Web Push diagnostics, test push, and alert filters.
import { useEffect, useState } from "react";
import { t, type Key } from "../i18n";
import { phonePage } from "../app/remote";
import { Toggle } from "../pages/kit";
import { useStore } from "../state/store";

export type PushAlertKind = "permission" | "question" | "done" | "error";

export interface PushPrefs {
  revision?: string;
  enabled: boolean;
  lang: "en" | "ko" | "ja" | "zh";
  kinds: Record<PushAlertKind, boolean>;
  mutedTargets: string[];
}

export interface PushHealth {
  stateError?: boolean;
  local?: boolean;
  registered?: boolean;
  details?: boolean;
  deviceRevision?: string;
  vapidOk: boolean;
  vapidError: string | null;
  publicKey: string | null;
  subscriptionCount: number;
  retiredCount: number;
  openAsks: number;
  recentDeliveries: { ts: number; channel: string; ok: boolean; status: number; error?: string }[];
}

export interface OmherPushBridge {
  supported: () => boolean;
  health: () => Promise<{ health: PushHealth; prefs: PushPrefs }>;
  prefs: () => Promise<PushPrefs>;
  savePrefs: (patch: Partial<PushPrefs>) => Promise<PushPrefs>;
  test: () => Promise<{ ok: boolean; health: PushHealth }>;
  focus: (state: { bot?: string; session?: string; focused: boolean }) => Promise<unknown>;
  setDeviceDetails: (details: boolean, deviceRevision: string) => Promise<{ ok: boolean }>;
  subscribe: (lang: string) => Promise<{ ok: boolean; count: number }>;
  unsubscribe: () => Promise<{ ok: boolean; count: number }>;
}

export function getPushBridge(): OmherPushBridge | null {
  if (typeof window === "undefined") return null;
  const b = (window as unknown as { __OMHER_PUSH__?: OmherPushBridge }).__OMHER_PUSH__;
  return b && typeof b.health === "function" ? b : null;
}

const KIND_ROWS: readonly { key: PushAlertKind; label: Key }[] = [
  { key: "permission", label: "push.kindPermission" },
  { key: "question", label: "push.kindQuestion" },
  { key: "done", label: "push.kindDone" },
  { key: "error", label: "push.kindError" },
];

function statusError(error: unknown): Key {
  const err = error as { code?: string; status?: number } | null;
  switch (err?.code) {
    case "prefs_changed":
      return "push.changed";
    case "no_delivery":
      return "push.noneAccepted";
    case "state_unavailable":
    case "storage_error":
      return "push.stateError";
    case "vapid_corrupt":
      return "push.vapidCorrupt";
    default:
      return err?.status === 400 ? "push.invalid" : "push.failed";
  }
}

export function PushSettingsRows() {
  const s = useStore();
  const bridge = getPushBridge();
  const isPhone = phonePage();
  const [health, setHealth] = useState<PushHealth | null>(null);
  const [prefs, setPrefs] = useState<PushPrefs | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Key | null>(null);
  const [err, setErr] = useState<Key | null>(null);

  useEffect(() => {
    if (!bridge) return;
    let alive = true;
    void bridge.health().then(
      (r) => {
        if (!alive) return;
        setHealth(r.health);
        setPrefs(r.prefs);
      },
      (e) => {
        if (alive) setErr(statusError(e));
      },
    );
    return () => {
      alive = false;
    };
  }, [bridge]);

  if (!isPhone && !bridge) return null;

  const run = async (action: (api: OmherPushBridge) => Promise<Key | void>) => {
    if (!bridge || busy) return;
    setBusy(true);
    setErr(null);
    setNote(null);
    try {
      setNote((await action(bridge)) || null);
    } catch (e) {
      setErr(statusError(e));
    } finally {
      setBusy(false);
    }
  };

  const refresh = async (api: OmherPushBridge) => {
    const r = await api.health();
    setHealth(r.health);
    setPrefs(r.prefs);
  };

  const onSubscribe = () =>
    run(async (api) => {
      if (typeof Notification !== "undefined" && Notification.permission !== "granted") {
        const perm = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
        if (perm !== "granted") {
          setErr("push.blocked");
          return;
        }
      }
      const result = await api.subscribe(s.ui.lang);
      if (!result.ok) throw new Error();
      await refresh(api);
      return "push.subscribed";
    });

  const changeDetails = (details: boolean) =>
    run(async (api) => {
      if (!health?.deviceRevision) return;
      if (!(await api.setDeviceDetails(details, health.deviceRevision)).ok) throw new Error();
      await refresh(api);
    });

  const onUnsubscribe = () =>
    run(async (api) => {
      const result = await api.unsubscribe();
      if (!result.ok) throw new Error();
      await refresh(api);
      return "push.unsubscribed";
    });

  const onTest = () =>
    run(async (api) => {
      const result = await api.test();
      if (!result.ok) throw new Error();
      setHealth((prev) => ({ ...prev, ...result.health }));
      return "push.testSent";
    });

  const save = (patch: Partial<PushPrefs>) =>
    run(async (api) => {
      const updated = await api.savePrefs({ ...patch, revision: prefs?.revision, lang: s.ui.lang });
      setPrefs(updated);
    });

  const supported = bridge?.supported() ?? false;
  const disabled = busy || !health || !!health.stateError || !health.vapidOk;
  const statusText = !bridge
    ? t("push.unavailable")
    : !health
      ? t("push.loading")
      : health.stateError
        ? t("push.stateError")
        : !health.vapidOk
          ? t("push.vapidCorrupt")
          : health.subscriptionCount > 0
            ? t("push.activeDevices", { n: health.subscriptionCount })
            : t("push.noDevices");

  return (
    <>
      <div className="st-row" data-testid="push-health-row">
        <div className="st-k">
          <b>{t("push.title")}</b>
          <span>{t("push.hint")}</span>
          <span className="st-upd-note" data-testid="push-health-status" aria-live="polite">
            {statusText}
          </span>
          {bridge && !supported && <span>{t("push.unsupported")}</span>}
          {health?.local && <span>{t(health.registered ? "push.subscribed" : "push.renew")}</span>}
          {note && (
            <span className="st-upd-note" data-testid="push-status-note" aria-live="polite">
              {t(note)}
            </span>
          )}
          {err && (
            <span className="st-upd-note err" role="alert" data-testid="push-status-err">
              {t(err)}
            </span>
          )}
        </div>
        <div className="st-v">
          <span className="st-pair">
            {bridge && (err || health?.stateError) && (
              <button type="button" className="st-btn" disabled={busy} onClick={() => void run(refresh)} data-testid="push-refresh">
                {t("plans.refresh")}
              </button>
            )}
            <button type="button" className="st-btn" disabled={disabled || !supported} onClick={() => void onSubscribe()} data-testid="push-subscribe">
              {t("push.enable")}
            </button>
            {health?.local && (
              <button type="button" className="st-btn" disabled={busy || !bridge} onClick={() => void onUnsubscribe()} data-testid="push-unsubscribe">
                {t("push.disable")}
              </button>
            )}
            <button type="button" className="st-btn" disabled={disabled} onClick={() => void onTest()} data-testid="push-test">
              {t("push.sendTest")}
            </button>
          </span>
        </div>
      </div>
      {health?.registered && health.deviceRevision && bridge?.setDeviceDetails && (
        <div className="st-row">
          <div className="st-k">
            <b>{t("push.details")}</b>
            <span id="push-details-hint">{t("push.detailsHint")}</span>
          </div>
          <div className="st-v">
            <Toggle
              label={t("push.details")}
              describedBy="push-details-hint"
              on={!!health.details}
              disabled={disabled}
              onChange={(v) => void changeDetails(v)}
              testId="push-details"
            />
          </div>
        </div>
      )}
      {prefs && (
        <div className="st-row" data-testid="push-kinds-row">
          <div className="st-k">
            <b>{t("push.kinds")}</b>
            <span>{t("push.kindsHint")}</span>
          </div>
          <div className="st-v">
            <span className="st-pair">
              {KIND_ROWS.map((r) => (
                <label key={r.key} className="st-check">
                  <Toggle
                    on={prefs.kinds[r.key]}
                    disabled={disabled}
                    label={t(r.label)}
                    onChange={(v) => void save({ kinds: { ...prefs.kinds, [r.key]: v } })}
                    testId={`push-kind-${r.key}`}
                  />
                  <span>{t(r.label)}</span>
                </label>
              ))}
            </span>
          </div>
        </div>
      )}
    </>
  );
}
