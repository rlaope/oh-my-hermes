// Voice Call mode selection & first-use consent card (BOUNDARY rule 99):
// Shown once per bot before starting the first realtime voice call, whenever the user opens the mode picker,
// or when GPT-Live needs setup. Voice access is independent of the chat model.
// Hermes owns credentials, catalogs and billing fallback; the card edits preferences only.
import { useLayoutEffect, useRef, type KeyboardEvent } from "react";
import type { LiveSetting, VoiceChatMode, VoiceLiveStatus } from "../../lib/protocol";
import { t } from "../../i18n";
import { STT_WHERE, TTS_WHERE } from "./voice";
import { guardedButton } from "../../ui/actionButton";

function needsVoice({ picker, voice }: VoiceLiveStatus) {
  return picker?.choose_voice || (picker?.route === "subscription" && !!voice && !picker.voices.includes(voice));
}

function explicitAuth(value: string) {
  return value === "subscription" || value === "api_key";
}

function needsAuth({ picker }: VoiceLiveStatus) {
  return picker && (picker.choose_auth || !explicitAuth(picker.auth) || !picker.modes.includes(picker.auth));
}

export function canStartLive(status: VoiceLiveStatus) {
  const { picker } = status;
  return status.supported && status.available && !needsVoice(status) && !needsAuth(status) &&
    (!picker || (!picker.model_unconfirmed && !picker.voice_unconfirmed && picker.route === picker.auth));
}

export function VoiceCallCard({
  botName,
  status,
  selected,
  checking,
  failed,
  onSetting,
  onSelect,
  onRecheck,
  onStart,
  onCancel,
}: {
  botName: string;
  status: VoiceLiveStatus;
  selected: VoiceChatMode;
  checking: boolean;
  failed?: boolean;
  onSetting: (setting: LiveSetting) => void;
  onSelect: (mode: VoiceChatMode) => void;
  onRecheck: () => void;
  onStart: (mode: VoiceChatMode) => void;
  onCancel: () => void;
}) {
  const liveReady = !checking && !failed && canStartLive(status);
  const canStartSelected = !checking && (selected === "chained" || liveReady);
  const picker = status.picker;
  const authNames = { auto: t("voice.liveAuto"), subscription: "ChatGPT", api_key: "OpenAI API", nous: "Nous" };
  const choice = (field: LiveSetting["field"], label: string, current: string | null, options: string[]) => (
    <label>{label}
      <select data-testid={`live-${field}`} value={current !== null && (field === "auth" || options.includes(current)) ? current : ""}
        disabled={checking} onChange={e => {
          // Keep Escape local while the native select is disabled. Don't take
          // focus back if the user has since moved to another control.
          if (document.activeElement === e.currentTarget) {
            restore.current = e.currentTarget;
            liveRef.current?.focus();
          }
          onSetting({ field, value: e.target.value, route: picker?.route ?? null });
        }}>
        {current === null ? (
          <option disabled value="">{field === "model" ? t("voice.liveChooseModel") : t("voice.liveChoose")}</option>
        ) : !options.includes(current) && <option disabled value={field === "auth" ? current : ""}>
          {field === "auth" && picker ? authNames[picker.auth] :
            field === "voice" && needsVoice(status) ? t("voice.liveChoose") : current || t("voice.liveDefault")}
        </option>}
        {options.map(value => <option key={value} value={value}>
          {field === "auth" && picker ? `${authNames[value as keyof typeof authNames]}${
            picker.ready.includes(value as keyof typeof authNames) ? ` · ${t("voice.modeReady")}` : ""}` : value}
        </option>)}
      </select>
    </label>
  );
  const chainedRef = useRef<HTMLButtonElement>(null);
  const liveRef = useRef<HTMLButtonElement>(null);

  const restore = useRef<HTMLSelectElement>(null);
  useLayoutEffect(() => {
    if (checking) return;
    if (document.activeElement === liveRef.current) restore.current?.focus();
    restore.current = null;
  }, [checking]);

  const recheck = () => {
    liveRef.current?.focus();
    onRecheck();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onCancel();
    }
  };

  const onRadioKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "ArrowRight" || e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      const next: VoiceChatMode = selected === "chained" ? "gpt-live" : "chained";
      onSelect(next);
      requestAnimationFrame(() => (next === "chained" ? chainedRef.current : liveRef.current)?.focus());
    }
  };

  return (
    <div
      className="voice-notice voice-call-card"
      role="dialog"
      aria-modal="false"
      aria-label={t("voice.callCardTitle")}
      data-testid="voice-call-card"
      onKeyDown={onKeyDown}
    >
      <div className="voice-notice-h">{t("voice.callCardTitle")}</div>
      <p className="voice-keep">{t("voice.callCardBody", { bot: botName })}</p>

      <div className="voice-mode-grid" role="radiogroup" aria-label={t("voice.callModeLabel")}>
        <button
          ref={chainedRef}
          type="button"
          role="radio"
          aria-checked={selected === "chained"}
          tabIndex={selected === "chained" ? 0 : -1}
          autoFocus={selected === "chained"}
          className={`voice-mode-opt${selected === "chained" ? " on" : ""}`}
          onClick={() => onSelect("chained")}
          onKeyDown={onRadioKeyDown}
          data-testid="voice-mode-chained"
        >
          <div className="voice-mode-head">
            <span className="voice-mode-title-wrap">
              <span className={`voice-mode-radio${selected === "chained" ? " on" : ""}`} aria-hidden="true" />
              <span className="voice-mode-name">{t("voice.modeChainedTitle")}</span>
            </span>
            <span className="voice-mode-tag ok">{t("voice.modeReady")}</span>
          </div>
          <div className="voice-mode-desc">{t("voice.modeChainedDesc")}</div>
          <div className="voice-mode-meta-list">
            <div className="voice-mode-meta">{t(STT_WHERE[status.stt.where], { provider: status.stt.provider || "auto" })}</div>
            <div className="voice-mode-meta">{t(TTS_WHERE[status.tts.where], { provider: status.tts.provider || "edge" })}</div>
          </div>
        </button>

        <button
          ref={liveRef}
          type="button"
          role="radio"
          aria-checked={selected === "gpt-live"}
          tabIndex={selected === "gpt-live" ? 0 : -1}
          autoFocus={selected === "gpt-live"}
          className={`voice-mode-opt${selected === "gpt-live" ? " on" : ""}${!liveReady ? " unavail" : ""}`}
          onClick={() => onSelect("gpt-live")}
          onKeyDown={onRadioKeyDown}
          data-testid="voice-mode-live"
        >
          <div className="voice-mode-head">
            <span className="voice-mode-title-wrap">
              <span className={`voice-mode-radio${selected === "gpt-live" ? " on" : ""}`} aria-hidden="true" />
              <span className="voice-mode-name">{t("voice.modeLiveTitle")}</span>
            </span>
            <span className={`voice-mode-tag${liveReady ? " ok" : " warn"}`}>
              {liveReady ? t("voice.modeReady") : t("voice.modeKeyNeeded")}
            </span>
          </div>
          <div className="voice-mode-desc">{t("voice.modeLiveDesc")}</div>
          <div className="voice-mode-meta">{t("voice.modeLiveCost")}</div>
        </button>
      </div>

      {selected === "gpt-live" && picker && (
        <>
          <div className="voice-live-picker" aria-busy={checking}>
            {choice("auth", t("voice.liveAuth"), picker.auth, picker.modes.filter(explicitAuth))}
            {!!picker.voices.length && choice("voice", t("voice.liveVoice"), picker.voice_unconfirmed ? null : status.voice, picker.voices)}
            {!!picker.models.length && choice("model", t("voice.liveModel"), picker.model_unconfirmed ? null : status.model, picker.models)}
          </div>
          {needsAuth(status) && !failed && <p className="voice-keep" role="alert">{t("voice.liveChooseAuth")}</p>}
          <p className="voice-keep" role="status">
            {!needsAuth(status) && picker.route && `${authNames[picker.route]} · `}
            {!needsAuth(status) && picker.route && !picker.model_unconfirmed && `${status.model} · `}
            {t("voice.liveSave")}
          </p>
        </>
      )}
      {selected === "gpt-live" && failed && (
        <div role="alert">{t("voice.liveFailed")} <button type="button" className="voice-btn" disabled={checking}
          data-testid="voice-recheck" onClick={recheck}>{t("voice.recheck")}</button></div>
      )}
      {selected === "gpt-live" && (!status.supported || !status.available) && (
        <div className="voice-live-setup" data-testid="voice-live-setup">
          {picker?.route && !needsAuth(status) ? (
            <div className="voice-live-setup-reason">
              {t(picker.model_unconfirmed && !picker.models.length ? "voice.liveModelUnavailable" : "voice.liveRepair")}
            </div>
          ) : (
            <>
              <div className="voice-live-setup-reason">{(!picker && status.reason) || t("voice.modeLiveMissingKey")}</div>
              <div className="voice-live-setup-hint">{t(picker ? "voice.livePickerSetup" : "voice.modeLiveSetupHint")}</div>
            </>
          )}
          <div className="voice-live-setup-actions">
            {!failed && (
              <button type="button" className="voice-btn" onClick={recheck} disabled={checking} data-testid="voice-recheck">
                {checking ? t("voice.rechecking") : t("voice.recheck")}
              </button>
            )}
            {guardedButton(
              "voice-btn", checking,
              () => {
                onSelect("chained");
                onStart("chained");
              },
              "voice-fallback-chained", t("voice.startChainedNow"),
            )}
          </div>
        </div>
      )}

      {selected === "gpt-live" && liveReady && (
        <p className="voice-keep">{t("voice.modeLiveConsent", { bot: botName })}</p>
      )}
      {selected === "chained" && <p className="voice-keep">{t("voice.keepsNothing")}</p>}

      <div className="voice-notice-row">
        <button type="button" className="voice-btn" onClick={onCancel} data-testid="voice-call-cancel">
          {t("voice.cancel")}
        </button>
        {guardedButton(
          "voice-btn primary", !canStartSelected,
          () => {
            if (selected === "gpt-live") liveRef.current?.focus();
            onStart(selected);
          },
          "voice-call-start", selected === "gpt-live" ? t("voice.startLive") : t("voice.startChained"),
        )}
      </div>
    </div>
  );
}
