import { useEffect, useId, useRef, useState } from "react";
import { useStore, type SuggestionProfileRead } from "../state/store";
import { t, type Key } from "../i18n";
import type { SuggestionProfileState } from "../lib/protocol";

export function SuggestionProfile({ bot, title }: { bot: string; title: string }) {
  const s = useStore();
  const { refreshSuggestionProfile } = s;
  useEffect(() => {
    const reread = () => { void refreshSuggestionProfile(bot); };
    window.addEventListener("focus", reread);
    return () => window.removeEventListener("focus", reread);
  }, [bot, refreshSuggestionProfile]);
  return (
    <SuggestionProfileControls
      title={title}
      bot={bot}
      connected={s.conn === "open"}
      entry={s.suggestionProfiles[bot]}
      pending={!!s.suggestionPending[bot]}
      refresh={() => void refreshSuggestionProfile(bot)}
      save={(enabled, expected) => void s.saveSuggestionProfile(bot, enabled, expected)}
    />
  );
}

function profileFailure(code: string): Key {
  switch (code) {
    case "suggestion_locked": return "sug.locked";
    case "unknown_op":
    case "suggestion_unsupported": return "sug.unsupported";
    case "forbidden": return "sug.forbidden";
    case "suggestion_conflict": return "sug.conflict";
    case "disconnected":
    case "timeout":
    case "suggestion_unverified": return "sug.unverified";
    default: return "sug.unknown";
  }
}

export function SuggestionProfileControls({ title, bot, connected, pending, entry, refresh, save }: {
  title: string;
  bot: string;
  connected: boolean;
  pending: boolean;
  entry?: SuggestionProfileRead;
  refresh(): void;
  save(enabled: boolean, expected: string): void;
}) {
  const heading = useId();
  const warning = useId();
  const question = useId();
  const chosenButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const [confirm, setConfirm] = useState<{ enabled: boolean; value: SuggestionProfileState }>();
  const busy = pending || !!entry?.busy;
  const value = connected && !busy ? entry?.value : undefined;
  // A refresh, profile change, or reconnect revokes consent based on the previous read.
  const reviewing = value?.writable && confirm?.value === value ? confirm : undefined;
  useEffect(() => {
    if (reviewing) cancelButton.current?.focus();
    else if (confirm) setConfirm(undefined);
    else if (restoreFocus.current) {
      restoreFocus.current = false;
      chosenButton.current?.focus();
    }
  }, [confirm, reviewing]);
  const cancel = () => { restoreFocus.current = true; setConfirm(undefined); };
  const sep = bot.indexOf(":");
  const host = sep < 0 && (!value || value.host === "local")
    ? t("sug.local") : t("sug.ssh", { host: value?.host ?? bot.slice(0, sep) });
  const profile = value?.profile ?? bot.slice(sep + 1);
  const effective = t(value?.effective ? "sug.on" : "sug.off");
  const notice = entry?.notice !== entry?.readError ? entry?.notice : undefined;
  const pinning = reviewing && value?.configured === null && reviewing.enabled === value.effective;
  const mismatch = value && value.configured !== null && value.configured !== value.effective;
  return (
    <section className="st-grp st-sug" aria-labelledby={heading} data-testid="suggestion-profile">
      <div className="st-row">
        <div className="st-k">
          <b id={heading}>{title}</b>
          <span>{t("sug.target", { host, profile })}</span>
        </div>
        <div role="status" className="st-sug-state">
          {value ? <>
            <strong>{effective}</strong>
            {value.configured === null && <span>{t("sug.unset")}</span>}
          </> : t(!connected ? "sug.disconnected" : pending || entry?.busy === "saving" ? "sug.saving"
            : entry?.readError ? profileFailure(entry.readError) : "sug.reading")}
        </div>
      </div>
      <div className="st-sug-body">
        {mismatch && <div>{t("sug.state", { configured: t(value.configured ? "sug.on" : "sug.off"), effective })}</div>}
        <div id={warning}>
          <div>{t("sug.scope")}</div>
          {value && <div>{t(reviewing && !reviewing.enabled ? "sug.inflight" : "sug.cost")}</div>}
        </div>
        <div role="status" className="st-sug-note">
          {value && !value.writable && <div>{t("sug.locked")}</div>}
          {notice && notice !== "saved" && <div>{t(profileFailure(notice))}</div>}
          {notice === "saved" && value && !reviewing && <div>{t("sug.saved")} {t("sug.runtime")}</div>}
        </div>
        {reviewing && (
          <div className="st-sug-review" role="group" aria-labelledby={question} aria-describedby={warning}
            onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancel(); } }}>
            <b id={question}>{t(pinning ? "sug.pin" : reviewing.enabled ? "sug.confirmOn" : "sug.confirmOff", { host, profile })}</b>
            <div className="st-sug-actions">
              <button type="button" className="st-btn" ref={cancelButton} onClick={cancel} data-testid="suggestion-profile-cancel">{t("sug.cancel")}</button>
              <button type="button" className="st-btn st-sug-apply" aria-describedby={warning} data-testid="suggestion-profile-confirm"
                onClick={() => { setConfirm(undefined); save(reviewing.enabled, reviewing.value.revision); }}>
                {pinning ? t(reviewing.enabled ? "sug.pinOn" : "sug.pinOff") : t(reviewing.enabled ? "sug.applyOn" : "sug.applyOff")}
              </button>
            </div>
          </div>
        )}
        <div hidden={!!reviewing}>
          <div className="st-sug-actions">
            {value?.writable && [true, false].map((enabled) => (
              <button type="button" className="st-btn" key={String(enabled)} aria-describedby={warning}
                disabled={value.configured === enabled} aria-pressed={value.configured === enabled}
                data-testid={enabled ? "suggestion-profile-enable" : "suggestion-profile-disable"}
                onClick={(e) => { chosenButton.current = e.currentTarget; setConfirm({ enabled, value }); }}>
                {value.configured === null && value.effective === enabled
                  ? t(enabled ? "sug.pinOn" : "sug.pinOff") : t(enabled ? "sug.enable" : "sug.disable")}
              </button>
            ))}
            <button type="button" className="st-btn" disabled={!connected || busy}
              data-testid="suggestion-profile-refresh" onClick={refresh}>{t("sug.refresh")}</button>
          </div>
        </div>
        {value && <details>
          <summary>{t("sug.details")}</summary>
          <div>{t("sug.about")}</div>
          <div>{t(reviewing && !reviewing.enabled ? "sug.cost" : "sug.inflight")}</div>
          {(notice !== "saved" || reviewing) && <div>{t("sug.runtime")}</div>}
        </details>}
      </div>
    </section>
  );
}