// Realtime voice conversation controller (BOUNDARY rule 99):
// Supports BOTH Hermes v1.0.0 engines in one unified composer control:
// 1. Chained realtime (`chained`): continuous VAD capture -> `transcribe-stream` (or clean single-clip fallback) ->
//    `prompt.submit(voice_turn: true)` -> `speak-stream` PCM playback (or `voice.speak` fallback), with speaker
//    echo guard, barge-in + mid-turn interrupt, stop phrases, and local model leases.
// 2. GPT-Live (`gpt-live`): full-duplex OpenAI WebRTC (`RTCPeerConnection` + `oai-events` DataChannel) with SDP
//    exchanged through the bot's local Hermes gateway (`voice.live_session`; OpenAI key never leaves Hermes),
//    delegating real work to Hermes (`surface: "voice-live"`, `voice_context`) and streaming tool progress & reply
//    commentary back to the live voice.
// Before the first voice call per bot (or via the mode chevron, or when GPT-Live lacks a key), shows VoiceCallCard.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Bot, VoiceChatMode, VoiceLiveStatus, VoiceSendOptions } from "../../lib/protocol";
import { getStore } from "../../state/store";
import { chatMessages, chatSnapshot } from "./callChat";
import { t, type Key } from "../../i18n";
import { openTtsStream, type TtsStreamSession } from "./pcmPlayer";
import { startPcmCapture, type PcmCapture } from "./pcmCapture";
import { readAloud, setMicBusy, stopSpeech } from "./speech";
import { allowVoice, blobBase64, callConsentScope, canRecord, micFailure, osOf, pickMime, voiceAllowed, voiceFailure } from "./voice";
import { AudibleWindow, isTtsEcho, isVoiceStopPhrase, unsentReplyDelta, type AudibleHandle } from "./voiceGuard";
import { delegationPrompt, toLiveHistory, VoiceLiveSession } from "./voiceLive";
import { VoiceCallCard } from "./VoiceCallCard";
import { useVoiceTarget } from "./useVoiceTarget";
import "./voice.css";

export type CallStatus = "idle" | "connecting" | "listening" | "transcribing" | "thinking" | "speaking";

export interface VoiceCall {
  /** Voice Call toggle + mode chevron for the composer's right bar, or null when unsupported/absent. */
  button: ReactNode;
  /** Mode selection card, live call status/caption strip, or last error line above the composer. */
  strip: ReactNode;
  /** True while a voice call is active (connecting/listening/transcribing/thinking/speaking). */
  active: boolean;
  /** True while the mode selection card is open. */
  cardOpen: boolean;
  /** End the active voice call immediately. */
  end(): void;
  /** Dismiss the mode selection card and restore focus to the call button. */
  closeCard(): void;
}

const WaveIcon = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
    <path d="M4 10v4" />
    <path d="M8 6v12" />
    <path d="M12 3v18" />
    <path d="M16 7v10" />
    <path d="M20 10v4" />
  </svg>
);

const MuteIcon = ({ muted }: { muted: boolean }) =>
  muted ? (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <line x1="2" y1="2" x2="22" y2="22" />
      <path d="M9 9v3a3 3 0 0 0 5.12 2.12" />
      <path d="M15 9.34V6a3 3 0 0 0-5.94-.6" />
      <path d="M5.5 11a6.5 6.5 0 0 0 11 4.6" />
      <path d="M12 17.5V21" />
    </svg>
  ) : (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5.5 11a6.5 6.5 0 0 0 13 0" />
      <path d="M12 17.5V21" />
    </svg>
  );

const ChevronSmall = () => (
  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="m6 9 6 6 6-6" />
  </svg>
);

const SPEECH_RMS = 0.022;
const BARGE_RMS = 0.055;
const SPEECH_CONFIRM_MS = 250;
const SILENCE_END_MS = 1_500;
const MAX_UTTERANCE_MS = 60_000;
const NO_SPEECH_MS = 15_000;
const MAX_SILENT_CYCLES = 3;
const BARGE_GRACE_MS = 450;
const POST_PLAYBACK_ECHO_MS = 3_000;
const UTTERANCE_SETTLE_MS = 1_500;
const TURN_POLL_MS = 140;

type Fail = { head: Key; said?: string; hint?: Key };

interface ChainedState {
  my: number;
  bot: string;
  stream: MediaStream;
  capture: PcmCapture | null;
  captureAbort: AbortController;
  muted: boolean;
  listening: boolean;
  speaking: boolean;
  thinking: boolean;
  /** utterance capture state */
  recorder: MediaRecorder | null;
  recChunks: Blob[];
  recType: string;
  sttStreamId: string;
  sttUnsub: (() => void) | null;
  sttLiveFailed: boolean;
  sttFinalResolve: ((out: { transcript: string; provider: string } | null) => void) | null;
  heardSpeech: boolean;
  speechStartedAt: number | null;
  speechAboveMs: number;
  quietMs: number;
  utteranceStartedAt: number;
  silentCycles: number;
  closingUtterance: boolean;
  /** barge-in detection during thinking/speaking */
  bargeAboveMs: number;
  bargeArmedAt: number;
  /** active reply streaming TTS */
  ttsTurnSeq: number;
  ttsSession: TtsStreamSession | null;
  ttsOpening: boolean;
  ttsAbort: AbortController | null;
  ttsStartedForTurn: boolean;
  ttsPendingDeltas: string[];
  ttsPendingFinish: boolean;
  ttsAudibleHandle: AudibleHandle | null;
  ttsSpokenBuffer: string;
  turnBaselineCount: number;
  turnObserved: boolean;
  turnSubmittedAt: number;
  spokenText: string;
  pollTimer: number | null;
  audible: AudibleWindow;
  leases: boolean;
}

interface LiveState {
  my: number;
  session: VoiceLiveSession;
  delegationId: string | null;
  turnBaselineCount: number;
  turnObserved: boolean;
  turnSubmittedAt: number;
  spokenText: string;
  lastTool: string | null;
  pollTimer: number | null;
  utteranceBuf: string;
  utteranceTimer: number | null;
}

export function useVoiceCall({
  bot,
  chatKey,
  offline,
  onVoiceSend,
  onStop,
  cancelDictation,
}: {
  bot?: Bot;
  chatKey: string;
  offline: boolean;
  onVoiceSend?: (text: string, opts: VoiceSendOptions) => Promise<void> | void;
  onStop?: () => void;
  cancelDictation: () => void;
}): VoiceCall {
  const store = getStore().actions;
  const target = useVoiceTarget(bot);
  const [supported] = useState(() => canRecord());
  const [status, setStatus] = useState<CallStatus>("idle");
  const [engine, setEngine] = useState<VoiceChatMode>("chained");
  const [muted, setMuted] = useState(false);
  const [caption, setCaption] = useState("");
  const [fail, setFail] = useState<Fail | null>(null);
  const [card, setCard] = useState<{ status: VoiceLiveStatus; selected: VoiceChatMode; checking: boolean } | null>(null);
  const [cachedStatus, setCachedStatus] = useState<VoiceLiveStatus | null>(null);

  const gen = useRef(0);
  const checking = useRef(false);
  const previousScope = useRef(target.scope);
  const chainedRef = useRef<ChainedState | null>(null);
  const liveRef = useRef<LiveState | null>(null);
  const dotRef = useRef<HTMLSpanElement>(null);
  const callBtnRef = useRef<HTMLButtonElement>(null);
  const sendRef = useRef(onVoiceSend);
  sendRef.current = onVoiceSend;
  const stopRef = useRef(onStop);
  stopRef.current = onStop;
  const chatKeyRef = useRef(chatKey);
  chatKeyRef.current = chatKey;
  const active = status !== "idle";
  useEffect(() => {
    if (active) setMicBusy(true);
    return () => {
      if (active) setMicBusy(false);
    };
  }, [active]);

  const stopChainedUtteranceResources = (c: ChainedState, cancelRemote: boolean) => {
    if (c.recorder) {
      const r = c.recorder;
      c.recorder = null;
      r.ondataavailable = null;
      r.onstop = null;
      r.onerror = null;
      if (r.state !== "inactive") {
        try {
          r.stop();
        } catch {
          /* ignore */
        }
      }
    }
    c.recChunks.length = 0;
    if (c.sttUnsub) {
      c.sttUnsub();
      c.sttUnsub = null;
    }
    if (cancelRemote && c.sttStreamId) {
      const sid = c.sttStreamId;
      c.sttStreamId = "";
      void store.voiceSttCancel(c.bot, sid).catch(() => {});
    } else {
      c.sttStreamId = "";
    }
    if (c.sttFinalResolve) {
      const r = c.sttFinalResolve;
      c.sttFinalResolve = null;
      r(null);
    }
  };

  const teardown = () => {
    gen.current += 1;
    checking.current = false;
    const c = chainedRef.current;
    chainedRef.current = null;
    if (c) {
      if (c.pollTimer !== null) window.clearInterval(c.pollTimer);
      stopChainedUtteranceResources(c, true);
      c.ttsAudibleHandle?.end();
      c.ttsAudibleHandle = null;
      c.ttsAbort?.abort();
      c.ttsAbort = null;
      c.ttsSession?.stop();
      c.ttsSession = null;
      stopSpeech();
      c.captureAbort.abort();
      c.capture = null;
      c.stream.getTracks().forEach((tr) => tr.stop());
      c.audible.clear();
      if (c.leases) {
        c.leases = false;
        void store.voiceLease(c.bot, "stt", "omher-call", false).catch(() => {});
        void store.voiceLease(c.bot, "tts", "omher-call", false).catch(() => {});
      }
    }
    const lv = liveRef.current;
    liveRef.current = null;
    if (lv) {
      if (lv.pollTimer !== null) window.clearInterval(lv.pollTimer);
      if (lv.utteranceTimer !== null) window.clearTimeout(lv.utteranceTimer);
      lv.session.close();
    }
    setMuted(false);
    setCaption("");
    setStatus("idle");
  };

  const teardownRef = useRef(teardown);
  teardownRef.current = teardown;
  useLayoutEffect(() => {
    const switched = previousScope.current !== target.scope;
    previousScope.current = target.scope;
    if (!switched && !target.linkDown) return;
    const working = active || checking.current || !!card;
    teardown();
    setCard(null);
    setCachedStatus(null);
    if (target.linkDown && working) setFail({ head: "voice.errServerDisconnected", said: target.serverName });
    else if (switched) setFail(null);
  }, [target.scope, target.linkDown]);

  useEffect(() => () => teardownRef.current(), []);
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "hidden") onHide();
    };
    const onHide = () => {
      teardownRef.current();
      setCard(null);
    };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("pagehide", onHide);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("pagehide", onHide);
    };
  }, []);

  if (!bot || !onVoiceSend) {
    return { button: null, strip: null, active: false, cardOpen: false, end: () => {}, closeCard: () => {} };
  }
  const closeCard = () => {
    gen.current += 1;
    setCard(null);
    requestAnimationFrame(() => callBtnRef.current?.focus());
  };
  const off: Key | null = target.off ?? (target.linkDown ? "voice.errServerDisconnected" : !supported ? "voice.noApi" : null);

  // ── Chained realtime engine ────────────────────────────────────────────────────────────────────
  const beginChainedListening = (c: ChainedState, sttStreaming: boolean) => {
    if (c.my !== gen.current || chainedRef.current !== c) return;
    stopChainedUtteranceResources(c, true);
    c.ttsTurnSeq += 1;
    c.listening = true;
    c.speaking = false;
    c.thinking = false;
    c.closingUtterance = false;
    c.heardSpeech = false;
    c.speechStartedAt = null;
    c.speechAboveMs = 0;
    c.quietMs = 0;
    c.utteranceStartedAt = Date.now();
    c.sttLiveFailed = false;
    setCaption("");
    setStatus("listening");

    // Start one clean MediaRecorder clip for this utterance as fallback when streaming STT isn't active.
    try {
      const rec = new MediaRecorder(c.stream, c.recType ? { mimeType: c.recType } : undefined);
      c.recorder = rec;
      c.recChunks = [];
      rec.ondataavailable = (ev) => {
        if (c.my === gen.current && ev.data.size) c.recChunks.push(ev.data);
      };
      rec.start(1000);
    } catch {
      c.recorder = null;
    }

    if (sttStreaming && c.capture) {
      const rate = c.capture.sampleRate;
      const unsub = store.onBridgeEvent((ev) => {
        if (c.my !== gen.current || !c.sttStreamId || !("bot" in ev) || ev.bot !== bot.name) return;
        if (ev.event === "voice.stt.partial" && ev.stream_id === c.sttStreamId) {
          setCaption(ev.text);
        } else if (ev.event === "voice.stt.final" && ev.stream_id === c.sttStreamId) {
          const resolve = c.sttFinalResolve;
          c.sttFinalResolve = null;
          c.sttStreamId = "";
          c.sttUnsub?.();
          c.sttUnsub = null;
          resolve?.({ transcript: ev.transcript, provider: ev.provider });
        } else if (ev.event === "voice.stt.error" && ev.stream_id === c.sttStreamId) {
          c.sttLiveFailed = true;
          const resolve = c.sttFinalResolve;
          c.sttFinalResolve = null;
          c.sttStreamId = "";
          c.sttUnsub?.();
          c.sttUnsub = null;
          resolve?.(null);
        }
      });
      c.sttUnsub = unsub;
      void store
        .voiceSttStart(bot.name, rate)
        .then((res) => {
          if (c.my !== gen.current || c.sttUnsub !== unsub || !c.listening) {
            void store.voiceSttCancel(bot.name, res.stream_id).catch(() => {});
            return;
          }
          c.sttStreamId = res.stream_id;
        })
        .catch(() => {
          if (c.sttUnsub !== unsub) return;
          c.sttLiveFailed = true;
          unsub();
          c.sttUnsub = null;
        });
    }
  };

  const finishChainedUtterance = async (c: ChainedState, sttStreaming: boolean) => {
    if (c.closingUtterance || c.my !== gen.current || chainedRef.current !== c) return;
    c.closingUtterance = true;
    c.listening = false;
    const endedAt = Date.now();

    if (!c.heardSpeech) {
      stopChainedUtteranceResources(c, true);
      c.silentCycles += 1;
      if (c.silentCycles >= MAX_SILENT_CYCLES) {
        teardown();
        return;
      }
      beginChainedListening(c, sttStreaming);
      return;
    }

    c.silentCycles = 0;
    setStatus("transcribing");

    // Stop recorder and collect its blob cleanly.
    const blobPromise = new Promise<Blob>((resolve) => {
      const r = c.recorder;
      c.recorder = null;
      if (!r || r.state === "inactive") {
        const b = new Blob(c.recChunks, { type: c.recType || "audio/webm" });
        c.recChunks.length = 0;
        resolve(b);
        return;
      }
      r.onstop = () => {
        const b = new Blob(c.recChunks, { type: r.mimeType || c.recType || "audio/webm" });
        c.recChunks.length = 0;
        resolve(b);
      };
      try {
        r.stop();
      } catch {
        resolve(new Blob([], { type: c.recType || "audio/webm" }));
      }
    });

    let transcript = "";
    try {
      if (c.sttStreamId && !c.sttLiveFailed) {
        const liveOut = await new Promise<{ transcript: string; provider: string } | null>((resolve) => {
          const sid = c.sttStreamId;
          const finish = (out: { transcript: string; provider: string } | null) => {
            window.clearTimeout(timer);
            if (c.sttFinalResolve === finish) c.sttFinalResolve = null;
            resolve(out);
          };
          const timer = window.setTimeout(() => finish(null), 12_000);
          c.sttFinalResolve = finish;
          void store.voiceSttStop(bot.name, sid).catch(() => finish(null));
        });
        if (liveOut?.transcript) transcript = liveOut.transcript.trim();
      }

      const blob = await blobPromise;
      if (c.my !== gen.current || chainedRef.current !== c) return;

      if (!transcript && blob.size > 0) {
        const b64 = await blobBase64(blob);
        if (c.my !== gen.current || chainedRef.current !== c) return;
        const out = await store.voiceTranscribe(bot.name, b64, blob.type || c.recType || "audio/webm");
        transcript = out.transcript.trim();
      }
    } catch (e: unknown) {
      if (c.my !== gen.current) return;
      setFail(voiceFailure(e, target.serverName));
      beginChainedListening(c, sttStreaming);
      return;
    }

    if (c.my !== gen.current || chainedRef.current !== c) return;

    // Echo guard: compare against reply audio that was audible right before speech started.
    const heardAt = c.speechStartedAt ?? endedAt;
    const recentAudible = c.audible.audibleBetween(heardAt - POST_PLAYBACK_ECHO_MS, heardAt);
    if (!transcript || (recentAudible && isTtsEcho(transcript, recentAudible))) {
      beginChainedListening(c, sttStreaming);
      return;
    }

    if (isVoiceStopPhrase(transcript)) {
      teardown();
      return;
    }

    // Submit the spoken turn with `voice_turn: true` so Hermes uses auxiliary.voice_chat / reasoning off.
    const snap = chatSnapshot(chatKeyRef.current);
    c.turnBaselineCount = snap?.assistantCount ?? 0;
    c.turnObserved = false;
    c.turnSubmittedAt = Date.now();
    c.spokenText = "";
    c.ttsTurnSeq += 1;
    c.ttsStartedForTurn = false;
    c.ttsOpening = false;
    c.ttsPendingDeltas = [];
    c.ttsPendingFinish = false;
    c.ttsAudibleHandle?.end();
    c.ttsAudibleHandle = null;
    c.ttsSpokenBuffer = "";
    c.thinking = true;
    c.speaking = false;
    c.bargeAboveMs = 0;
    c.bargeArmedAt = Date.now() + BARGE_GRACE_MS;
    setCaption(transcript);
    setStatus("thinking");

    try {
      await sendRef.current?.(transcript, { voice_turn: true });
    } catch (e: unknown) {
      if (c.my !== gen.current) return;
      setFail(voiceFailure(e, target.serverName));
      beginChainedListening(c, sttStreaming);
    }
  };

  const startChained = async (liveInfo: VoiceLiveStatus) => {
    teardown();
    cancelDictation();
    stopSpeech();
    setFail(null);
    setEngine("chained");
    setStatus("connecting");
    const my = ++gen.current;

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (e: unknown) {
      if (my === gen.current) {
        setFail(micFailure(e, osOf()));
        setStatus("idle");
      }
      return;
    }
    if (my !== gen.current) {
      stream.getTracks().forEach((tr) => tr.stop());
      return;
    }

    const sttStreaming = Boolean(liveInfo.stt.streaming);
    const c: ChainedState = {
      my,
      bot: bot.name,
      stream,
      capture: null,
      captureAbort: new AbortController(),
      muted: false,
      listening: false,
      speaking: false,
      thinking: false,
      recorder: null,
      recChunks: [],
      recType: pickMime((x) => MediaRecorder.isTypeSupported(x)),
      sttStreamId: "",
      sttUnsub: null,
      sttLiveFailed: false,
      sttFinalResolve: null,
      heardSpeech: false,
      speechStartedAt: null,
      speechAboveMs: 0,
      quietMs: 0,
      utteranceStartedAt: Date.now(),
      silentCycles: 0,
      closingUtterance: false,
      bargeAboveMs: 0,
      bargeArmedAt: 0,
      ttsTurnSeq: 0,
      ttsSession: null,
      ttsOpening: false,
      ttsAbort: null,
      ttsStartedForTurn: false,
      ttsPendingDeltas: [],
      ttsPendingFinish: false,
      ttsAudibleHandle: null,
      ttsSpokenBuffer: "",
      turnBaselineCount: 0,
      turnObserved: false,
      turnSubmittedAt: 0,
      spokenText: "",
      pollTimer: null,
      audible: new AudibleWindow(),
      leases: true,
    };
    chainedRef.current = c;

    // Warm up local STT/TTS models off the critical path.
    void store.voiceLease(bot.name, "stt", "omher-call", true).catch(() => {});
    void store.voiceLease(bot.name, "tts", "omher-call", true).catch(() => {});

    let lastChunkAt = Date.now();
    const cap = await startPcmCapture(stream, (pcmBase64, level) => {
      if (c.my !== gen.current || chainedRef.current !== c) return;
      dotRef.current?.style.setProperty("--lvl", String(Math.min(1, level * 10)));
      const now = Date.now();
      const dt = Math.min(250, Math.max(20, now - lastChunkAt));
      lastChunkAt = now;
      if (c.muted) return;

      if (c.listening && !c.closingUtterance) {
        if (c.sttStreamId && !c.sttLiveFailed) {
          void store.voiceSttChunk(bot.name, c.sttStreamId, pcmBase64).catch(() => {
            c.sttLiveFailed = true;
          });
        }
        if (level >= SPEECH_RMS) {
          c.speechAboveMs += dt;
          c.quietMs = 0;
          if (!c.heardSpeech && c.speechAboveMs >= SPEECH_CONFIRM_MS) {
            c.heardSpeech = true;
            c.speechStartedAt = now - c.speechAboveMs;
          }
        } else {
          if (!c.heardSpeech) c.speechAboveMs = Math.max(0, c.speechAboveMs - dt);
          c.quietMs += dt;
        }
        const elapsed = now - c.utteranceStartedAt;
        if (c.heardSpeech && (c.quietMs >= SILENCE_END_MS || elapsed >= MAX_UTTERANCE_MS)) {
          void finishChainedUtterance(c, sttStreaming);
        } else if (!c.heardSpeech && elapsed >= NO_SPEECH_MS) {
          void finishChainedUtterance(c, sttStreaming);
        }
      } else if ((c.thinking || c.speaking) && now >= c.bargeArmedAt) {
        // Barge-in: user speaks clearly over generation or playback -> cut TTS & interrupt running turn!
        if (level >= BARGE_RMS) {
          c.bargeAboveMs += dt;
          if (c.bargeAboveMs >= SPEECH_CONFIRM_MS) {
            c.bargeAboveMs = 0;
            c.ttsTurnSeq += 1;
            c.ttsAudibleHandle?.end();
            c.ttsAudibleHandle = null;
            c.ttsSession?.stop();
            c.ttsSession = null;
            c.ttsOpening = false;
            c.ttsAbort?.abort();
            c.ttsAbort = null;
            c.ttsPendingDeltas = [];
            c.ttsPendingFinish = false;
            stopSpeech();
            if (c.thinking) stopRef.current?.();
            c.thinking = false;
            c.speaking = false;
            beginChainedListening(c, sttStreaming);
          }
        } else {
          c.bargeAboveMs = Math.max(0, c.bargeAboveMs - dt);
        }
      }
    }, c.captureAbort.signal);
    if (c.my !== gen.current || chainedRef.current !== c) {
      cap?.stop();
      return;
    }
    if (!cap) {
      teardown();
      setFail({ head: "voice.errAudioCapture" });
      return;
    }
    c.capture = cap;

    const speakBatchFallback = (ttsTurn: number) => {
      if (c.my !== gen.current || chainedRef.current !== c || c.ttsTurnSeq !== ttsTurn || c.listening) return;
      const finalSnap = chatSnapshot(chatKeyRef.current);
      const hasNewFinal = !!finalSnap && finalSnap.assistantCount > c.turnBaselineCount;
      const full = hasNewFinal ? (finalSnap.lastAssistant?.text?.trim() || "") : "";
      if (!full) {
        c.speaking = false;
        if (!c.listening) beginChainedListening(c, sttStreaming);
        return;
      }
      c.speaking = true;
      setStatus("speaking");
      const h = c.audible.markStart(full);
      c.ttsAudibleHandle = h;
      const r = readAloud(full, (w, p) => store.voiceSpeak(bot.name, w, p), () => {});
      void r.done.catch(() => {}).finally(() => {
        h.end();
        if (c.ttsAudibleHandle === h) c.ttsAudibleHandle = null;
        if (c.my === gen.current && chainedRef.current === c && c.ttsTurnSeq === ttsTurn && !c.listening) {
          c.speaking = false;
          beginChainedListening(c, sttStreaming);
        }
      });
    };

    // Poll the chat's streaming turn to feed `speak-stream` live as assistant tokens arrive.
    c.pollTimer = window.setInterval(() => {
      if (c.my !== gen.current || chainedRef.current !== c || !c.thinking) return;
      const snap = chatSnapshot(chatKeyRef.current);
      if (!snap) return;
      if (snap.running) c.turnObserved = true;
      const hasNewFinal = snap.assistantCount > c.turnBaselineCount && !snap.running;
      if (hasNewFinal) c.turnObserved = true;
      const currentText = snap.running ? snap.streaming : hasNewFinal ? (snap.lastAssistant?.text ?? "") : "";
      const ttsTurn = c.ttsTurnSeq;

      const delta = unsentReplyDelta(c.spokenText, currentText);
      if (delta) {
        c.spokenText = currentText;
        c.ttsSpokenBuffer += delta;
        if (c.ttsAudibleHandle) c.ttsAudibleHandle.append(delta);
        if (!c.ttsStartedForTurn) {
          c.ttsStartedForTurn = true;
          c.ttsOpening = true;
          c.ttsPendingDeltas = [delta];
          const abort = new AbortController();
          c.ttsAbort = abort;
          void openTtsStream(bot.name, store, () => {
            if (c.my !== gen.current || chainedRef.current !== c || c.ttsTurnSeq !== ttsTurn || c.listening) return;
            c.speaking = true;
            c.bargeArmedAt = Date.now() + BARGE_GRACE_MS;
            c.ttsAudibleHandle = c.audible.markStart(c.ttsSpokenBuffer);
            setStatus("speaking");
          }, abort.signal).then((sess) => {
            if (c.ttsTurnSeq === ttsTurn) c.ttsOpening = false;
            if (c.my !== gen.current || chainedRef.current !== c || c.ttsTurnSeq !== ttsTurn || c.listening) {
              sess?.stop();
              return;
            }
            if (!sess) {
              c.ttsSession = null;
              c.ttsPendingDeltas = [];
              if (!c.thinking && !c.listening) speakBatchFallback(ttsTurn);
              return;
            }
            c.ttsSession = sess;
            for (const queuedDelta of c.ttsPendingDeltas.splice(0)) sess.feed(queuedDelta);
            if (c.ttsPendingFinish || !c.thinking) {
              c.ttsPendingFinish = false;
              sess.finish();
            }
            void sess.done.then((outcome) => {
              if (c.ttsTurnSeq === ttsTurn) {
                c.ttsAudibleHandle?.end();
                c.ttsAudibleHandle = null;
              }
              if (c.my !== gen.current || chainedRef.current !== c || c.ttsTurnSeq !== ttsTurn || c.listening) return;
              c.ttsSession = null;
              if (outcome === "fallback") {
                speakBatchFallback(ttsTurn);
                return;
              }
              c.speaking = false;
              if (!c.thinking && !c.listening) beginChainedListening(c, sttStreaming);
            });
          });
        } else if (c.ttsSession) {
          c.ttsSession.feed(delta);
        } else if (c.ttsOpening) {
          c.ttsPendingDeltas.push(delta);
        }
      }

      const settled = (c.turnObserved && !snap.running) || (!c.turnObserved && Date.now() - c.turnSubmittedAt > 15_000);
      if (settled) {
        c.thinking = false;
        if (c.ttsSession) {
          c.ttsSession.finish();
        } else if (c.ttsOpening) {
          c.ttsPendingFinish = true;
        } else {
          speakBatchFallback(ttsTurn);
        }
      }
    }, TURN_POLL_MS);

    beginChainedListening(c, sttStreaming);
  };

  // ── GPT-Live full-duplex WebRTC engine ─────────────────────────────────────────────────────────
  const startGptLive = async () => {
    teardown();
    cancelDictation();
    stopSpeech();
    setFail(null);
    setEngine("gpt-live");
    setStatus("connecting");
    const my = ++gen.current;

    const lv: LiveState = {
      my,
      session: null as unknown as VoiceLiveSession,
      delegationId: null,
      turnBaselineCount: 0,
      turnObserved: false,
      turnSubmittedAt: 0,
      spokenText: "",
      lastTool: null,
      pollTimer: null,
      utteranceBuf: "",
      utteranceTimer: null,
    };

    const session = new VoiceLiveSession(
      {
        onTranscript: (frag) => {
          if (lv.my !== gen.current) return;
          if (frag.text) {
            setCaption((prev) => `${prev}${frag.text}`.slice(-180));
          }
          if (frag.speaker !== "user") return;
          lv.utteranceBuf += frag.text;
          if (lv.utteranceTimer !== null) window.clearTimeout(lv.utteranceTimer);
          lv.utteranceTimer = window.setTimeout(() => {
            lv.utteranceTimer = null;
            const utter = lv.utteranceBuf;
            lv.utteranceBuf = "";
            if (lv.my === gen.current && isVoiceStopPhrase(utter)) teardown();
          }, UTTERANCE_SETTLE_MS);
        },
        onSpeakingChange: (isSpeaking) => {
          if (lv.my !== gen.current) return;
          dotRef.current?.style.setProperty("--lvl", isSpeaking ? "0.75" : "0.1");
          setStatus(isSpeaking ? "speaking" : lv.delegationId ? "thinking" : "listening");
        },
        onDelegation: (delegationId, context) => {
          if (lv.my !== gen.current) return;
          const { prompt, context: voiceContext } = delegationPrompt(context);
          if (prompt && isVoiceStopPhrase(prompt)) {
            teardown();
            return;
          }
          const snap = chatSnapshot(chatKeyRef.current);
          if (snap?.running) stopRef.current?.();
          lv.delegationId = delegationId;
          lv.turnBaselineCount = snap?.assistantCount ?? 0;
          lv.turnObserved = false;
          lv.turnSubmittedAt = Date.now();
          lv.spokenText = "";
          lv.lastTool = null;
          setCaption(prompt);
          setStatus("thinking");
          void Promise.resolve(sendRef.current?.(prompt, { surface: "voice-live", voice_context: voiceContext })).catch(() => {
            if (lv.my !== gen.current) return;
            session.speak(delegationId, "Sorry, I could not reach Hermes for that request.");
            lv.delegationId = null;
            setStatus("listening");
          });
        },
        onError: (message, fatal) => {
          if (lv.my !== gen.current) return;
          setFail({ head: "voice.errFailed", said: message });
          if (fatal) teardown();
        },
        onClosed: (reason) => {
          if (lv.my !== gen.current) return;
          if (reason !== "close_requested") {
            setFail({ head: "voice.liveEnded", said: reason === "connection_lost" ? t("voice.liveConnectionLost") : reason });
          }
          teardown();
        },
      },
      (sdp, history) => store.voiceLiveSession(bot.name, sdp, history),
    );
    lv.session = session;
    liveRef.current = lv;

    // Drive Hermes' tool progress (`session.thinking.append`) and reply deltas (`session.commentary.append`)
    // back into GPT-Live while a delegation is in flight.
    lv.pollTimer = window.setInterval(() => {
      if (lv.my !== gen.current || liveRef.current !== lv || !lv.delegationId) return;
      const snap = chatSnapshot(chatKeyRef.current);
      if (!snap) return;
      if (snap.running) lv.turnObserved = true;
      const hasNewFinal = snap.assistantCount > lv.turnBaselineCount && !snap.running;
      if (hasNewFinal) lv.turnObserved = true;

      if (snap.running && snap.activeTool && snap.activeTool !== lv.lastTool) {
        lv.lastTool = snap.activeTool;
        session.think(lv.delegationId, `Hermes is working: ${snap.activeTool}`);
      }

      const currentText = snap.running ? snap.streaming : hasNewFinal ? (snap.lastAssistant?.text ?? "") : "";
      const unsent = unsentReplyDelta(lv.spokenText, currentText);
      if (unsent) {
        if (!snap.running) {
          lv.spokenText = currentText;
          session.speak(lv.delegationId, unsent);
        } else {
          // Stream up through the last completed sentence boundary during generation so GPT-Live speaks naturally.
          const match = unsent.match(/^([\s\S]*[.!?。！？](?:\s+|$))/);
          if (match) {
            lv.spokenText = currentText.slice(0, currentText.length - unsent.length + match[1].length);
            session.speak(lv.delegationId, match[1]);
          }
        }
      }

      const settled = (lv.turnObserved && !snap.running) || (!lv.turnObserved && Date.now() - lv.turnSubmittedAt > 15_000);
      if (settled) {
        lv.delegationId = null;
        setStatus("listening");
      }
    }, TURN_POLL_MS);

    try {
      const history = toLiveHistory(
        chatMessages(chatKeyRef.current).map((m) => ({ role: m.kind, text: m.text })),
      );
      await session.start(history);
      if (lv.my !== gen.current || liveRef.current !== lv) {
        session.close();
        return;
      }
      setStatus("listening");
    } catch (e: unknown) {
      if (lv.my !== gen.current) return;
      teardown();
      setFail(e instanceof DOMException ? micFailure(e, osOf()) : voiceFailure(e, target.serverName));
    }
  };

  const launchMode = async (mode: VoiceChatMode, liveInfo: VoiceLiveStatus) => {
    if (off || offline) return;
    if (mode === "gpt-live" && (!liveInfo.supported || !liveInfo.available)) {
      setCard({ status: liveInfo, selected: mode, checking: false });
      return;
    }
    allowVoice("call", callConsentScope(target.scope, mode));
    setCard(null);
    const call = mode === "gpt-live" ? startGptLive() : startChained(liveInfo);
    const my = gen.current;
    if (mode !== liveInfo.mode && liveInfo.supported) {
      void store
        .voiceSetMode(bot.name, mode)
        .then((next) => {
          if (my === gen.current) setCachedStatus(next);
        })
        .catch(() => {});
    }
    await call;
  };

  const openModeCard = async (forceCard = false) => {
    if (off) {
      setFail({ head: off, hint: off === "voice.noApi" && osOf() === "linux" ? "voice.noApiLinux" : undefined });
      return;
    }
    if (offline || checking.current) return;
    const my = gen.current;
    checking.current = true;
    setFail(null);
    let info: VoiceLiveStatus;
    try {
      info = await store.voiceLiveStatus(bot.name);
      if (my !== gen.current) return;
      setCachedStatus(info);
    } catch (e: unknown) {
      if (my === gen.current) setFail(voiceFailure(e, target.serverName));
      return;
    } finally {
      if (my === gen.current) checking.current = false;
    }
    const preferred: VoiceChatMode = info.mode === "gpt-live" ? "gpt-live" : "chained";
    const needsCard = forceCard || !voiceAllowed("call", callConsentScope(target.scope, preferred))
      || (preferred === "gpt-live" && (!info.supported || !info.available));
    if (needsCard) {
      setCard({ status: info, selected: preferred, checking: false });
      return;
    }
    await launchMode(preferred, info);
  };

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    if (chainedRef.current) {
      chainedRef.current.muted = next;
      for (const tr of chainedRef.current.stream.getAudioTracks()) tr.enabled = !next;
    }
    if (liveRef.current) {
      liveRef.current.session.setMuted(next);
    }
  };

  const statusText: Record<CallStatus, Key> = {
    idle: "voice.callStart",
    connecting: "voice.callConnecting",
    listening: "voice.callListening",
    transcribing: "voice.transcribing",
    thinking: "voice.callThinking",
    speaking: "voice.callSpeaking",
  };

  const modeLabel = (active ? engine : (cachedStatus?.mode ?? "chained")) === "gpt-live" ? "GPT-Live" : "Chained";
  const label = off ? t(off) : active ? t("voice.callEnd") : t("voice.callStart");

  const button = (
    <div className={`voice-call-split${active ? " on" : ""}`}>
      <button
        ref={callBtnRef}
        type="button"
        className={`att-plus voice-call-btn${active ? " on" : ""}`}
        aria-label={label}
        title={label}
        aria-pressed={active}
        aria-disabled={off || offline ? true : undefined}
        onClick={() => {
          if (active) teardown();
          else if (card) closeCard();
          else void openModeCard(false);
        }}
        data-testid="voice-call"
        data-state={off ? "off" : status}
      >
        <WaveIcon />
      </button>
      {!active && !off && !offline && (
        <button
          type="button"
          className="att-plus voice-call-chev"
          aria-label={t("voice.callModeLabel")}
          title={t("voice.callModeLabel")}
          aria-expanded={Boolean(card)}
          onClick={() => {
            if (card) closeCard();
            else void openModeCard(true);
          }}
          data-testid="voice-call-mode"
        >
          <ChevronSmall />
        </button>
      )}
    </div>
  );

  const strip: ReactNode = card ? (
    <VoiceCallCard
      botName={bot.display_name}
      serverName={target.serverName}
      status={card.status}
      selected={card.selected}
      checking={card.checking}
      onSelect={(mode) => setCard((prev) => (prev ? { ...prev, selected: mode } : prev))}
      onRecheck={() => {
        const my = gen.current;
        setCard((prev) => (prev ? { ...prev, checking: true } : prev));
        void store
          .voiceLiveStatus(bot.name)
          .then((next) => {
            if (my !== gen.current) return;
            setCachedStatus(next);
            setCard((prev) => (prev ? { ...prev, status: next, checking: false } : prev));
          })
          .catch(() => {
            if (my === gen.current) setCard((prev) => (prev ? { ...prev, checking: false } : prev));
          });
      }}
      onStart={(mode) => void launchMode(mode, card.status)}
      onCancel={closeCard}
    />
  ) : active ? (
    <div
      className="voice-call-strip"
      role="status"
      data-testid="voice-call-strip"
      data-engine={engine}
      data-status={status}
      data-muted={muted ? "true" : undefined}
    >
      <span ref={dotRef} className={`voice-dot${!muted && (status === "listening" || status === "speaking") ? " lvl" : ""}`} aria-hidden="true" />
      <span className="voice-call-badge">{modeLabel}</span>
      <span className="voice-call-state" data-testid="voice-call-status">
        {muted ? t("voice.callMuted") : t(statusText[status])}
      </span>
      {caption && (
        <span className="voice-partial" data-testid="voice-call-caption">
          {caption}
        </span>
      )}
      <div className="voice-call-actions">
        <button
          type="button"
          className={`voice-call-act${muted ? " on" : ""}`}
          aria-label={muted ? t("voice.unmute") : t("voice.mute")}
          title={muted ? t("voice.unmute") : t("voice.mute")}
          aria-pressed={muted}
          onClick={toggleMute}
          data-testid="voice-call-mute"
        >
          <MuteIcon muted={muted} />
        </button>
        <button type="button" className="voice-call-end" onClick={teardown} data-testid="voice-call-end">
          {t("voice.callEndShort")}
        </button>
      </div>
    </div>
  ) : fail ? (
    <div className="voice-line err" role="alert" data-testid="voice-call-error">
      <b>{t(fail.head)}</b>
      {fail.said && <span className="voice-said">{fail.said}</span>}
      {fail.hint && <span className="voice-said">{t(fail.hint)}</span>}
    </div>
  ) : null;

  return { button, strip, active, cardOpen: Boolean(card), end: teardown, closeCard };
}
