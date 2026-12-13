import { isValidElement, useId, useRef, type ComponentProps, type KeyboardEvent, type ReactNode } from "react";
import { t } from "../../omher/src/i18n";
import type { VoiceChatMode } from "../../omher/src/lib/protocol";
import { VoiceCallCard } from "../../omher/src/chat/voice/VoiceCallCard";
import { STT_WHERE, TTS_WHERE } from "../../omher/src/chat/voice/voice";
import { Dialog } from "./Dialog";
import { m } from "./strings";

type VoiceModeProps = ComponentProps<typeof VoiceCallCard>;

// Use the same mode state, consent handlers and server route as the shared voice hook.
export function voiceModeProps(strip: ReactNode) {
  return isValidElement<VoiceModeProps>(strip) && strip.type === VoiceCallCard ? strip.props : null;
}

export function VoiceModeSheet({
  botName, serverName, status, selected, checking, onSelect, onRecheck, onStart, onCancel, shortcutNotice,
}: VoiceModeProps & { shortcutNotice?: ReactNode }) {
  const chained = useRef<HTMLButtonElement>(null);
  const live = useRef<HTMLButtonElement>(null);
  const setupId = useId();
  const liveReady = status.supported && status.available;
  const fallback = selected === "gpt-live" && !liveReady;
  const startLabel = fallback ? "voice.startChainedNow" : selected === "chained" ? "voice.startChained" : "voice.startLive";

  function onModeKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.nativeEvent.isComposing || !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const next: VoiceChatMode = selected === "chained" ? "gpt-live" : "chained";
    onSelect(next);
    (next === "chained" ? chained : live).current?.focus();
  }

  return (
    <Dialog sheet title={t("voice.callCardTitle")} onClose={onCancel} testId="voice-call-card">
      {shortcutNotice}
      <div className="voice-sheet-body">
        <p className="muted">{botName}{serverName && <> · {t("voice.serverRoute", { server: serverName })}</>}</p>
        <div className="voice-sheet-options" role="radiogroup" aria-label={t("voice.callModeLabel")}>
          <div className="voice-sheet-option" data-selected={selected === "chained"}>
            <button ref={chained} type="button" role="radio" aria-checked={selected === "chained"}
              tabIndex={selected === "chained" ? 0 : -1} data-testid="voice-mode-chained" onClick={() => onSelect("chained")} onKeyDown={onModeKey}>
              <span className={`voice-mode-radio${selected === "chained" ? " on" : ""}`} aria-hidden="true" />
              <span className="voice-sheet-option-name">{t("voice.modeChainedTitle")}</span>
              <span className="voice-mode-tag ok">{t("voice.modeReady")}</span>
            </button>
            <div className="voice-sheet-detail">
              <p>{t("voice.modeChainedDesc")}</p>
              <p className="muted">{t(STT_WHERE[status.stt.where], { provider: status.stt.provider || "auto" })}</p>
              <p className="muted">{t(TTS_WHERE[status.tts.where], { provider: status.tts.provider || "edge" })}</p>
            </div>
          </div>
          <div className="voice-sheet-option" data-selected={selected === "gpt-live"}>
            <button ref={live} type="button" role="radio" aria-checked={selected === "gpt-live"} aria-describedby={!liveReady ? setupId : undefined}
              tabIndex={selected === "gpt-live" ? 0 : -1} data-testid="voice-mode-live" onClick={() => onSelect("gpt-live")} onKeyDown={onModeKey}>
              <span className={`voice-mode-radio${selected === "gpt-live" ? " on" : ""}`} aria-hidden="true" />
              <span className="voice-sheet-option-name">{t("voice.modeLiveTitle")}</span>
              <span className={`voice-mode-tag ${liveReady ? "ok" : "warn"}`}>{liveReady ? t("voice.modeReady") : m("voiceUnavailable")}</span>
            </button>
            {liveReady ? (
              <div className="voice-sheet-detail">
                <p>{t("voice.modeLiveDesc", { model: status.model || "gpt-live-1" })}</p>
                <p className="muted">{t("voice.modeLiveCost")}</p>
              </div>
            ) : (
              <div className="voice-sheet-detail" data-testid="voice-live-setup">
                <div id={setupId} className="voice-sheet-guidance">
                  <p className="warning">{status.reason || (status.supported ? t("voice.modeLiveMissingKey") : m("voiceUnavailable"))}</p>
                  {status.supported && <p>{t("voice.modeLiveSetupHint")}</p>}
                </div>
                <button type="button" onClick={onRecheck} disabled={checking} data-testid="voice-recheck">
                  {checking ? t("voice.rechecking") : t("voice.recheck")}
                </button>
              </div>
            )}
          </div>
        </div>
        <p className="muted">{selected === "gpt-live" && liveReady ? t("voice.modeLiveConsent", { bot: botName }) : t("voice.keepsNothing")}</p>
      </div>
      <footer className="voice-sheet-actions">
        <button type="button" data-testid="voice-call-cancel" onClick={onCancel}>{t("voice.cancel")}</button>
        <button type="button" className="primary" data-testid={fallback ? "voice-fallback-chained" : "voice-call-start"}
          onClick={() => onStart(fallback ? "chained" : selected)}>{t(startLabel)}</button>
      </footer>
    </Dialog>
  );
}
