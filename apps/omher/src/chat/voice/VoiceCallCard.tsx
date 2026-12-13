// Voice Call mode selection & first-use consent card (BOUNDARY rule 99):
// Shown once per bot before starting the first realtime voice call, whenever the user opens the mode picker,
// or when GPT-Live is selected without an OpenAI key on Hermes. Lets the person choose between:
// - Chained (Hermes STT + streaming TTS, zero extra fee, works offline/local or with any configured provider)
// - GPT-Live (full-duplex OpenAI WebRTC, $0.05/min, tool execution & memory stay on Hermes; shows setup guidance
//   and a Re-check button when no OpenAI key resolves on Hermes — omher never asks for or stores an API key).
import { useRef, type KeyboardEvent } from "react";
import type { VoiceChatMode, VoiceLiveStatus } from "../../lib/protocol";
import { t } from "../../i18n";
import { STT_WHERE, TTS_WHERE } from "./voice";

export function VoiceCallCard({
  botName,
  serverName,
  status,
  selected,
  checking,
  onSelect,
  onRecheck,
  onStart,
  onCancel,
}: {
  botName: string;
  serverName: string;
  status: VoiceLiveStatus;
  selected: VoiceChatMode;
  checking: boolean;
  onSelect: (mode: VoiceChatMode) => void;
  onRecheck: () => void;
  onStart: (mode: VoiceChatMode) => void;
  onCancel: () => void;
}) {
  const liveReady = status.supported && status.available;
  const canStartSelected = selected === "chained" || liveReady;
  const chainedRef = useRef<HTMLButtonElement>(null);
  const liveRef = useRef<HTMLButtonElement>(null);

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
      {serverName && <p className="voice-keep voice-server">{t("voice.serverRoute", { server: serverName })}</p>}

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
          <div className="voice-mode-desc">{t("voice.modeLiveDesc", { model: status.model || "gpt-live-1" })}</div>
          <div className="voice-mode-meta">{t("voice.modeLiveCost")}</div>
        </button>
      </div>

      {selected === "gpt-live" && !liveReady && (
        <div className="voice-live-setup" data-testid="voice-live-setup">
          <div className="voice-live-setup-reason">{status.reason || t("voice.modeLiveMissingKey")}</div>
          <div className="voice-live-setup-hint">{t("voice.modeLiveSetupHint")}</div>
          <div className="voice-live-setup-actions">
            <button type="button" className="voice-btn" onClick={onRecheck} disabled={checking} data-testid="voice-recheck">
              {checking ? t("voice.rechecking") : t("voice.recheck")}
            </button>
            <button
              type="button"
              className="voice-btn"
              onClick={() => {
                onSelect("chained");
                onStart("chained");
              }}
              data-testid="voice-fallback-chained"
            >
              {t("voice.startChainedNow")}
            </button>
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
        <button
          type="button"
          className="voice-btn primary"
          disabled={!canStartSelected}
          onClick={() => onStart(selected)}
          data-testid="voice-call-start"
        >
          {selected === "gpt-live" ? t("voice.startLive") : t("voice.startChained")}
        </button>
      </div>
    </div>
  );
}
