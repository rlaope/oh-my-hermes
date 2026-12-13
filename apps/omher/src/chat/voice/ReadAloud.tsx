// Read aloud on a bot's answer (BOUNDARY rule 54): beside the copy button, a quiet speaker that has the bot's own
// Hermes read the answer's text and plays it in this window, with Stop. One answer plays at a time; a chat switch or
// the bubble going away stops it. Before the first use per bot a notice says where the text goes.
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Bot, VoiceInfo } from "../../lib/protocol";
import { getStore } from "../../state/store";
import { t, type Key } from "../../i18n";
import { forgetVoiceInfo, readAloud, useMicBusy, voiceInfoOnce, type SpeechState } from "./speech";
import { openTtsStream } from "./pcmPlayer";
import { allowVoice, TTS_WHERE, voiceAllowed, voiceFailure } from "./voice";
import { VoiceNotice } from "./VoiceNotice";
import { useVoiceTarget } from "./useVoiceTarget";
import "./voice.css";

const SpeakIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z" />
    <path d="M15.5 9a4 4 0 0 1 0 6" />
    <path d="M18 6.5a7.5 7.5 0 0 1 0 11" />
  </svg>
);
/** The Stop square of read aloud and of the composer's microphone. */
export const SquareIcon = () => (
  <svg width="11" height="11" viewBox="0 0 24 24" aria-hidden="true">
    <rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor" />
  </svg>
);

type Fail = { head: Key; said: string };

/** The read-aloud control of one answer: its button (for inside the bubble, beside copy) and its line (under it). With
 *  no `bot` (a SESSIONS chat) there is neither. */
export function useReadAloud(bot: Bot | undefined, text: string): { button: ReactNode; note: ReactNode } {
  // Subscribe only to voice's link state, so the bubble stays memoized while chat tokens stream.
  const s = getStore().actions;
  const target = useVoiceTarget(bot);
  const [play, setPlay] = useState<SpeechState | null>(null);
  const [ask, setAsk] = useState<VoiceInfo | null>(null);
  const [fail, setFail] = useState<Fail | null>(null);
  const run = useRef<{ stop(): void } | null>(null);
  const gen = useRef(0);
  const checking = useRef(false);
  const previousScope = useRef(target.scope);
  const btn = useRef<HTMLButtonElement>(null);
  // the composer's microphone runs in this chat: what plays would be recorded with the voice, so read aloud waits
  const recording = useMicBusy();
  // the bubble goes (a chat switch, the chat closing): what it plays stops with it
  const stop = () => {
    run.current?.stop();
    run.current = null;
    setPlay(null);
  };
  useLayoutEffect(() => () => {
    gen.current += 1;
    run.current?.stop();
    run.current = null;
  }, []);
  useLayoutEffect(() => {
    const switched = previousScope.current !== target.scope;
    previousScope.current = target.scope;
    if (!switched && !target.linkDown) return;
    const working = !!run.current || checking.current || !!ask;
    if (target.linkDown) forgetVoiceInfo(target.scope);
    gen.current += 1;
    checking.current = false;
    stop();
    setAsk(null);
    if (target.linkDown && working) setFail({ head: "voice.errServerDisconnected", said: target.serverName });
    else if (switched) setFail(null);
  }, [target.scope, target.linkDown]);
  if (!bot) return { button: null, note: null };
  const off: Key | null =
    target.off ?? (target.linkDown ? "voice.errServerDisconnected" : recording ? "voice.offRecording" : null);
  /** The notice closed: the keyboard goes back to the button that opened it (Stop, after Continue). */
  const back = () => requestAnimationFrame(() => btn.current?.focus());

  const start = () => {
    setFail(null);
    setAsk(null);
    const r = readAloud(
      text,
      (words, part) => s.voiceSpeak(bot.name, words, part),
      setPlay,
      (signal) => openTtsStream(
        bot.name,
        s,
        () => setPlay({ kind: "playing", part: 0, parts: 1, cut: false, textMax: 20_000, provider: "" }),
        signal,
      ),
    );
    run.current = r;
    r.done
      .catch((e: unknown) => {
        if (run.current !== r) return;
        const bridge = typeof e === "object" && e !== null && "code" in e;
        setFail(bridge ? voiceFailure(e, target.serverName) : { head: "voice.errPlayback", said: "" });
      })
      .finally(() => {
        if (run.current !== r) return;
        run.current = null;
        setPlay(null);
      });
  };
  const press = () => {
    if (off) return setFail({ head: off, said: "" });
    if (run.current) return stop();
    if (ask) return setAsk(null);
    setFail(null);
    if (voiceAllowed("read", target.scope)) return start();
    if (checking.current) return;
    checking.current = true;
    const my = gen.current;
    void voiceInfoOnce(bot.name, s.voiceInfo, target.scope).then(
      (info) => {
        if (my !== gen.current) return;
        if (info.supported) setAsk(info);
        else setFail({ head: "voice.errUnsupported", said: info.line });
      },
      (e: unknown) => {
        if (my === gen.current) setFail(voiceFailure(e, target.serverName));
      },
    ).finally(() => {
      if (my === gen.current) checking.current = false;
    });
  };
  const busy = !!play;
  const label = off ? t(off) : busy ? t("voice.stopReading") : t("voice.readAloud");
  const button = (
    <button
      ref={btn}
      type="button"
      className={`copy-btn msg-speak${busy ? " on" : ""}`}
      aria-label={label}
      title={label}
      aria-pressed={busy}
      aria-disabled={off ? true : undefined}
      onClick={(e) => {
        e.stopPropagation();
        press();
      }}
      data-testid="read-aloud"
      data-state={play?.kind ?? (off ? "off" : "idle")}
    >
      {busy ? <SquareIcon /> : <SpeakIcon />}
    </button>
  );
  const note = ask ? (
    <VoiceNotice
      testId="read-notice"
      title={t("voice.readTitle")}
      body={t("voice.readBody", { bot: bot.display_name })}
      where={t(TTS_WHERE[ask.tts.where], { provider: ask.tts.provider })}
      serverName={target.serverName}
      onContinue={() => {
        if (off) return;
        allowVoice("read", target.scope);
        start();
        back();
      }}
      onCancel={() => {
        setAsk(null);
        back();
      }}
    />
  ) : fail ? (
    <div className="voice-line err" role="alert" data-testid="read-error">
      <b>{t(fail.head)}</b>
      {fail.said && <span className="voice-said">{fail.said}</span>}
    </div>
  ) : play ? (
    <div className="voice-line" role="status" data-testid="read-status">
      {play.kind === "loading"
        ? t("voice.preparing")
        : play.parts > 1
          ? t("voice.playingPart", { part: play.part + 1, parts: play.parts })
          : t("voice.playing")}
      {play.kind === "playing" && play.provider && <span className="voice-by">{t("voice.readBy", { provider: play.provider })}</span>}
      {play.kind === "playing" && play.cut && <span className="voice-by">{t("voice.cut", { n: play.textMax.toLocaleString() })}</span>}
    </div>
  ) : null;
  return { button, note };
}
