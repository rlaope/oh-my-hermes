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
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Bot, LiveExpectation, VoiceChatMode, VoiceLiveStatus, VoiceSendOptions } from "../../lib/protocol";
import { askOpen, getStore, mustHold, subagentEnded, type Chat, type MessageItem } from "../../state/store";
import { useServerMode } from "../../app/remote";
import { t, type Key } from "../../i18n";
import { openTtsStream, type TtsStreamSession } from "./pcmPlayer";
import { startPcmCapture, type PcmCapture } from "./pcmCapture";
import { readAloud, setMicBusy, stopSpeech } from "./speech";
import { allowVoice, blobBase64, canRecord, micFailure, osOf, pickMime, voiceAllowed, voiceFailure } from "./voice";
import { AudibleWindow, isTtsEcho, isVoiceStopPhrase, unsentReplyDelta, type AudibleHandle } from "./voiceGuard";
import { LiveUtteranceHold } from "./liveUtteranceHold";
import { LiveStandby } from "./liveStandby";
import { toLiveHistory, VoiceLiveSession } from "./voiceLive";
import { canStartLive, VoiceCallCard } from "./VoiceCallCard";
import "./voice.css";

export type CallStatus = "idle" | "connecting" | "listening" | "transcribing" | "thinking" | "speaking";

// A write belongs to the bot, not to the lifetime of one card or composer.
const pendingSettings = new Map<string, { previous: VoiceLiveStatus; done: Promise<void> }>();
// Keep the last write across dismissal until Start or an explicit recheck. Null means unconfirmed.
const savedLive = new Map<string, LiveExpectation | null>();
const confirmedLive = new Map<string, LiveExpectation>();

function expectation({ picker, model, voice }: VoiceLiveStatus): LiveExpectation | undefined {
  if (!picker) return;
  const { auth, route, ready } = picker;
  return { auth, route, ready, model, voice };
}

function sameLive(a: LiveExpectation | undefined, b: LiveExpectation | undefined) {
  return a?.auth === b?.auth && a?.route === b?.route && a?.model === b?.model &&
    a?.voice === b?.voice && a?.ready.join() === b?.ready.join();
}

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
const TURN_POLL_MS = 140;
// Applies only after a terminal event names an answer not yet present in chat.
const FINAL_ROW_GRACE_MS = 15_000;

type Fail = { head: Key; said?: string; hint?: Key };

interface ChainedState {
  my: number;
  stream: MediaStream;
  capture: PcmCapture | null;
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
  request: MessageItem | null;
  unwatchAdmission?: () => void;
  turnId: string | null;
  lastTool: string | null;
  pollTimer: number | null;
  utterances: LiveUtteranceHold;
  standby?: LiveStandby;
}

function isTurnReply(row: MessageItem): boolean {
  return row.kind === "assistant" && !row.watch && !row.command && !row.id.startsWith("clarify-note-");
}

function hasLiveChildren(chat: Chat): boolean {
  const running = (turn: Chat["turn"]) => turn?.fanouts?.some(f => f.subs.some(sub => !subagentEnded(sub)));
  return !!running(chat.turn) || !!running(chat.lastTurn) ||
    chat.items.some(row => row.kind === "activity" && running(row.turn));
}

// Main and thread sends add a local row before turn.start. Even send.ok alone
// doesn't bind the next stream to an input. Don't let voice overtake that row.
function awaitingTurn(chat: Chat): boolean {
  if (chat.persistentStarts?.length) return true;
  // Hermes consumes paused rows FIFO. An older turn can end below a still waiting row.
  if (chat.items.some(m => m.kind === "user" && !m.error && !m.steered && m.wait !== "dropped" &&
    (m.waiting || m.wait === "queued" || m.goalWait))) return true;
  for (let i = chat.items.length - 1; i >= 0; i--) {
    const row = chat.items[i];
    if (row.kind === "activity" || (row.kind === "assistant" && isTurnReply(row) && !row.previewOnly)) break;
    if (row.kind !== "user" || row.error || row.wait === "dropped" || row.steered) continue;
    if (row.id.startsWith("local-") || row.inputId || (row.admissionKey && row.readAt !== undefined)) {
      // Persistent input is echoed after its receipt, sometimes after its own turn ended.
      if (row.admissionKey && chat.items.some(m => m.kind === "activity" && m.turn.admissionKey === row.admissionKey && m.turn.endedAt !== undefined)) return false;
      return !chat.unobservedEnd || chat.unobservedEnd.at <= row.ts * 1000;
    }
  }
  return false;
}

function canSeed(chat: Chat | undefined): chat is Chat {
  return !!chat?.loaded && !chat.stale && !chat.openError;
}

// Filter before budgeting: a queue of failed sends must not crowd out real conversation.
function settledLiveHistory(chat: Chat | undefined) {
  if (!canSeed(chat)) return [];
  const pending = new Set([chat.pendingTurn, chat.steering, ...(chat.queue ?? [])]);
  const excludedAnswers = new Set<string>();
  const turns: { role: MessageItem["kind"]; text: string }[] = [];
  let settled = 0;
  let beforeRequest: number | undefined;
  let interrupted = false;
  for (const row of chat.items) {
    if (row.kind === "activity") {
      // A retained outage marker can split a request from its saved clarification.
      // Keep the request provisional across repeated outages, never the preface.
      if (row.turn.connLost) {
        interrupted = true;
        settled = beforeRequest ?? settled;
        while (turns.length > settled && turns.at(-1)?.role === "assistant") turns.pop();
        continue;
      }
      const active = row.id === chat.turn?.id;
      const unfinished = active || row.turn.outcome !== "done" || row.turn.goalPending ||
        (row.turn.resumed && !chat.items.some(m => m.kind === "assistant" && m.id === row.turn.answerId &&
          isTurnReply(m) && !m.previewOnly && m.text.trim()));
      if (interrupted && !row.turn.resumed) turns.length = settled;
      if (unfinished && row.turn.resumed) settled = beforeRequest ?? settled;
      interrupted = false;
      beforeRequest = undefined;
      if (active) break;
      if (unfinished) {
        turns.length = settled;
        if (row.turn.answerId) excludedAnswers.add(row.turn.answerId);
      }
    } else if (row.kind === "user") {
      if (pending.has(row.id) || row.error || row.held || row.wait || row.waiting || row.goalWait || row.steerPending ||
          row.steerUnknown || row.steerUnused || (row.id.startsWith("local-") && row.readAt === undefined)) continue;
      if (!row.steered && !row.autoSteer) {
        if (interrupted) turns.length = settled;
        interrupted = false;
        beforeRequest = settled;
      }
      if (row.admissionKey && row.admissionKey === chat.turn?.admissionKey) continue;
      turns.push({ role: row.kind, text: row.text });
    } else if (row.kind === "assistant") {
      if (row.id === chat.turn?.answerId) break;
      if (interrupted || !isTurnReply(row) || excludedAnswers.has(row.id)) continue;
      if (row.previewOnly || !row.text.trim()) {
        turns.length = settled;
        continue;
      }
      turns.push({ role: row.kind, text: row.text });
      settled = turns.length;
    }
  }
  // If the active activity is missing, its apparent reply is no safer than a preface.
  if (chat.turn && beforeRequest !== undefined) settled = beforeRequest;
  // A receipt is not a reply. Never end the seed with an outstanding request.
  return toLiveHistory(turns.slice(0, settled));
}

function chatSnapshot(chatKey: string) {
  const chat = getStore().getState().chats[chatKey];
  if (!chat) return null;
  const messages = chat.items.filter((it): it is MessageItem => it.kind === "user" || it.kind === "assistant");
  const lastAssistant = [...messages].reverse().find((m) => m.kind === "assistant") ?? null;
  const activeTool = chat.turn?.steps
    ? [...chat.turn.steps].reverse().find((st) => st.endedAt === undefined)?.name ?? null
    : null;
  return {
    running: Boolean(chat.turn),
    turnId: chat.turn?.id,
    turnAdmission: chat.turn?.admissionKey,
    goalPending: chat.turn?.goalPending,
    pending: Boolean(chat.pendingTurn),
    lastTurn: chat.lastTurn,
    unobservedEnd: chat.unobservedEnd,
    streaming: chat.turn?.streaming ?? "",
    activeTool,
    assistantCount: messages.filter((m) => m.kind === "assistant").length,
    lastAssistant,
    messages,
  };
}

export function useVoiceCall({
  bot,
  chatKey,
  offline,
  onVoiceSend,
  onStop,
  cancelDictation,
  dictating = false,
}: {
  bot?: Bot;
  chatKey: string;
  offline: boolean;
  onVoiceSend?: (text: string, opts: VoiceSendOptions) => Promise<void> | void;
  onStop?: () => void;
  cancelDictation: () => void;
  dictating?: boolean;
}): VoiceCall {
  const store = getStore().actions;
  const remote = useServerMode().mode === "remote";
  const [supported] = useState(() => canRecord());
  const [status, setStatus] = useState<CallStatus>("idle");
  const [engine, setEngine] = useState<VoiceChatMode>("chained");
  const [muted, setMuted] = useState(false);
  const [liveWarning, setLiveWarning] = useState(false);
  const [standby, setStandby] = useState<"off" | "on" | "ended" | "unavailable">("off");
  const blocked = useRef(false);
  blocked.current = offline || dictating || remote || !!bot?.host || !bot || !onVoiceSend;
  const [caption, setCaption] = useState("");
  const [fail, setFail] = useState<Fail | null>(null);
  const [card, setCard] = useState<{ status: VoiceLiveStatus; selected: VoiceChatMode; checking: boolean; failed?: boolean } | null>(null);
  const [cachedStatus, setCachedStatus] = useState<VoiceLiveStatus | null>(null);

  const gen = useRef(0);
  const checkingStart = useRef(false);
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
  const botRef = useRef(bot);
  botRef.current = bot;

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
    if (cancelRemote && c.sttStreamId && botRef.current) {
      const sid = c.sttStreamId;
      c.sttStreamId = "";
      void store.voiceSttCancel(botRef.current.name, sid).catch(() => {});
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
    checkingStart.current = false;
    gen.current += 1;
    const c = chainedRef.current;
    chainedRef.current = null;
    if (c) {
      if (c.pollTimer !== null) window.clearInterval(c.pollTimer);
      stopChainedUtteranceResources(c, true);
      c.ttsAudibleHandle?.end();
      c.ttsAudibleHandle = null;
      c.ttsSession?.stop();
      c.ttsSession = null;
      stopSpeech();
      c.capture?.stop();
      c.capture = null;
      c.stream.getTracks().forEach((tr) => tr.stop());
      c.audible.clear();
      if (c.leases && botRef.current) {
        c.leases = false;
        void store.voiceLease(botRef.current.name, "stt", "omher-call", false).catch(() => {});
        void store.voiceLease(botRef.current.name, "tts", "omher-call", false).catch(() => {});
      }
    }
    const lv = liveRef.current;
    liveRef.current = null;
    if (lv) {
      lv.unwatchAdmission?.();
      if (lv.pollTimer !== null) window.clearInterval(lv.pollTimer);
      lv.utterances.dispose();
      lv.session.close();
    }
    setStandby("off");
    setCard(null);
    setLiveWarning(false);
    setMuted(false);
    setCaption("");
    setStatus("idle");
  };

  const teardownRef = useRef(teardown);
  teardownRef.current = teardown;

  useEffect(() => () => teardownRef.current(), [chatKey, bot?.name, remote]);
  useEffect(() => {
    // Status and Chained microphone requests can be pending before either session exists.
    const onHide = () => teardownRef.current();
    const onVis = () => {
      if (document.visibilityState === "hidden") onHide();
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
    checkingStart.current = false;
    gen.current += 1;
    setCard(null);
    requestAnimationFrame(() => callBtnRef.current?.focus());
  };
  const off: Key | null = bot.host ? "voice.offPeer" : remote ? "voice.offRemote" : !supported ? "voice.noApi" : null;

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
        if (c.my !== gen.current || !c.sttStreamId) return;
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
          if (c.my !== gen.current || !c.listening) {
            void store.voiceSttCancel(bot.name, res.stream_id).catch(() => {});
            return;
          }
          c.sttStreamId = res.stream_id;
        })
        .catch(() => {
          c.sttLiveFailed = true;
          c.sttUnsub?.();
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
          c.sttFinalResolve = resolve;
          const sid = c.sttStreamId;
          const timer = window.setTimeout(() => {
            if (c.sttFinalResolve === resolve) {
              c.sttFinalResolve = null;
              resolve(null);
            }
          }, 12_000);
          void store
            .voiceSttStop(bot.name, sid)
            .catch(() => {
              window.clearTimeout(timer);
              if (c.sttFinalResolve === resolve) {
                c.sttFinalResolve = null;
                resolve(null);
              }
            });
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
      setFail(voiceFailure(e));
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
      setFail(voiceFailure(e));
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
      stream,
      capture: null,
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
    });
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
          void openTtsStream(bot.name, store, () => {
            if (c.my !== gen.current || chainedRef.current !== c || c.ttsTurnSeq !== ttsTurn || c.listening) return;
            c.speaking = true;
            c.bargeArmedAt = Date.now() + BARGE_GRACE_MS;
            c.ttsAudibleHandle = c.audible.markStart(c.ttsSpokenBuffer);
            setStatus("speaking");
          }).then((sess) => {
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
  const startGptLive = async (expected?: LiveExpectation) => {
    teardown();
    cancelDictation();
    stopSpeech();
    setFail(null);
    setEngine("gpt-live");
    setStatus("connecting");
    const my = ++gen.current;

    let ready = false;
    let speaking = false;
    // Reconnect can reflect the chat's outstanding work, never adopt its delegation or reply.
    const busy = () => {
      const state = getStore().getState();
      const chat = state.chats[chatKey];
      return !!lv.delegationId || mustHold(state, chatKey) || !chat || (chat.bgWaiting ?? 0) > 0 ||
        hasLiveChildren(chat) || awaitingTurn(chat) || chat.items.some(row =>
          (row.kind === "approval" || row.kind === "clarify" || row.kind === "secure") && askOpen(chat.items, row));
    };
    let chatWork = false;
    const refreshStatus = () => {
      if (!ready || my !== gen.current) return;
      dotRef.current?.style.setProperty("--lvl", speaking ? "0.75" : "0.1");
      setStatus(speaking ? "speaking" : lv.delegationId || chatWork ? "thinking" : "listening");
    };
    let priorTurn: string | undefined;
    let priorEnd: number | undefined;
    let missingSince: number | undefined;
    // A new conversation can replace a bot's chat without changing its key.
    const initialChat = getStore().getState().chats[chatKey];
    const seedSessionId = initialChat?.sessionId;
    let sessionId = seedSessionId;
    const resetSeq = initialChat?.resetSeq;
    const current = () => {
      if (lv.my !== gen.current || liveRef.current !== lv || chatKeyRef.current !== chatKey) return false;
      const chat = getStore().getState().chats[chatKey];
      sessionId ??= chat?.sessionId;
      if ((sessionId && chat?.sessionId !== sessionId) || chat?.resetSeq !== resetSeq) {
        teardown();
        return false;
      }
      return true;
    };
    const settle = () => {
      lv.standby?.reset();
      lv.delegationId = null;
      lv.unwatchAdmission?.();
      lv.unwatchAdmission = undefined;
      lv.request = null;
      missingSince = undefined;
      lv.turnId = null;
      refreshStatus();
    };
    // Never replay an ambiguous partial send. The chat owns the durable result.
    const lost = () => {
      if (!current()) return;
      setFail({ head: "voice.liveEnded", said: t("voice.liveConnectionLost") });
      teardown();
    };
    const refused = (id: string) => {
      if (!current() || lv.delegationId !== id) return;
      if (!lv.session.speak(id, "I could not confirm the result. Please check the chat.")) return lost();
      settle();
    };
    const utterances = new LiveUtteranceHold({
      stop: () => { if (current()) teardown(); },
      watch: listener => getStore().subscribe(listener),
      busy,
      repeat: (id, busy) => {
        lv.standby?.reset();
        const message = busy ? "A task was still in progress. Please ask again." : "Please repeat the full request.";
        if (current() && !session.speak(id, message)) lost();
      },
      submit: (delegationId, { prompt, context }) => {
        if (!current()) return;
        const snap = chatSnapshot(chatKey);
        priorTurn = snap?.lastTurn?.id;
        priorEnd = snap?.unobservedEnd?.at;
        lv.delegationId = delegationId;
        lv.lastTool = null;
        setCaption(prompt);
        refreshStatus();
        try {
          // Main and thread sends insert a local user row synchronously, before bridge admission.
          const sent = sendRef.current?.(prompt, { surface: "voice-live", voice_context: context });
          void Promise.resolve(sent).catch(() => refused(delegationId));
          const row = chatSnapshot(chatKey)?.messages.at(-1);
          if (row?.kind !== "user" || row.text !== prompt || row.id === snap?.messages.at(-1)?.id) return refused(delegationId);
          lv.request = row;
          // send.ok can be followed by a history reload before the next poll. Capture the
          // admission while it still belongs to the optimistic row; never match by text.
          lv.unwatchAdmission = getStore().subscribe(() => {
            if (!current() || lv.delegationId !== delegationId) return;
            const stamped = getStore().getState().chats[chatKey]?.items.find(m => m.id === row.id);
            if (stamped?.kind !== "user" || !(stamped.admissionKey || stamped.inputId)) return;
            lv.request = stamped;
            lv.unwatchAdmission?.();
            lv.unwatchAdmission = undefined;
          });
        } catch {
          refused(delegationId);
        }
      },
    });
    const lv: LiveState = {
      my,
      session: null as unknown as VoiceLiveSession,
      delegationId: null,
      request: null,
      turnId: null,
      lastTool: null,
      pollTimer: null,
      utterances,
    };

    const session = new VoiceLiveSession(
      {
        onReady: () => {
          if (!current()) return;
          ready = true;
          chatWork = canSeed(getStore().getState().chats[chatKey]) && busy();
          refreshStatus();
        },
        onTranscript: (frag) => {
          if (!current()) return;
          if (frag.text) {
            lv.standby?.reset();
            setLiveWarning(false);
            setCaption((prev) => `${prev}${frag.text}`.slice(-180));
          }
          utterances.heard(frag);
        },
        onSpeakingChange: (isSpeaking) => {
          // Remote audio may already be playing when the data channel opens.
          lv.standby?.reset();
          speaking = isSpeaking;
          refreshStatus();
        },
        onDelegation: (id, context) => {
          lv.standby?.reset();
          if (current()) utterances.delegationCreated(id, context);
        },
        onError: (message, fatal) => {
          if (lv.my !== gen.current) return;
          if (!fatal) {
            setLiveWarning(true);
            return;
          }
          setFail({ head: "voice.errFailed", said: message });
          teardown();
        },
        onClosed: (reason) => {
          if (lv.my !== gen.current) return;
          if (reason !== "close_requested") {
            setFail({ head: "voice.liveEnded", said: reason === "connection_lost" ? t("voice.liveConnectionLost") : reason });
          }
          teardown();
        },
      },
      async (sdp, history) => {
        // Permission and ICE gathering can outlive the chat that supplied the seed.
        if (!current()) throw new DOMException("Chat changed", "AbortError");
        const chat = getStore().getState().chats[chatKey];
        // Polling can adopt a first ID, but it cannot rebind history captured before that load.
        if (history.length && (!chat || chat.sessionId !== seedSessionId)) {
          teardown();
          throw new DOMException("Chat changed", "AbortError");
        }
        const seed = canSeed(chat) ? history : [];
        return expected ? store.voiceLiveSession(bot.name, sdp, seed, expected) : store.voiceLiveSession(bot.name, sdp, seed);
      },
    );
    lv.session = session;
    liveRef.current = lv;

    // Stream tool progress, but send only the settled reply to the speech channel.
    lv.pollTimer = window.setInterval(() => {
      if (lv.standby && ready && current()) {
        const state = getStore().getState();
        const chat = state.chats[chatKey];
        const quiet = !blocked.current && !speaking && !lv.delegationId && !utterances.pending &&
          chat?.loaded && !mustHold(state, chatKey) && !chat.bgWaiting && !chat.lastTurn?.goalPending &&
          !hasLiveChildren(chat) && !awaitingTurn(chat) && !chat.items.some(row =>
            (row.kind === "approval" || row.kind === "clarify" || row.kind === "secure") && askOpen(chat.items, row)) &&
          session.isQuietForStandby();
        if (lv.standby.poll(performance.now(), !!quiet)) {
          teardown();
          setStandby("ended");
          return;
        }
      }
      const id = lv.delegationId;
      if (!current()) return;
      if (chatWork && !busy()) {
        chatWork = false;
        refreshStatus();
      }
      if (!id || !lv.request) return;
      const snap = chatSnapshot(chatKey);
      if (!snap) return refused(id);
      const recent = [...snap.messages].reverse();
      const request = recent.find(m => m.kind === "user");
      if (!request) return refused(id);
      const same = lv.request.admissionKey && request.admissionKey
        ? lv.request.admissionKey === request.admissionKey
        : lv.request.inputId && request.inputId ? lv.request.inputId === request.inputId : lv.request.id === request.id;
      if (!same) return settle();
      if (request.error || request.wait === "dropped") return refused(id);
      if (request.wait === "queued" || request.waiting || snap.pending) return;
      // A start (even a whole short answer) may arrive before chat.send returns.
      const finished = !snap.running && snap.lastTurn?.id !== priorTurn ? snap.lastTurn : null;
      if (snap.goalPending || finished?.goalPending) return;
      const owner = snap.turnAdmission ?? finished?.admissionKey;
      if (owner) {
        const receipt = request.admissionKey ?? lv.request.admissionKey;
        if (!receipt) {
          missingSince ??= Date.now();
          if (Date.now() - missingSince >= FINAL_ROW_GRACE_MS) refused(id);
          return;
        }
        if (owner !== receipt) return refused(id);
      }
      if (snap.turnId) {
        if (lv.turnId && lv.turnId !== snap.turnId) return refused(id);
        lv.turnId = snap.turnId;
      }
      if (snap.running && snap.activeTool && snap.activeTool !== lv.lastTool) {
        if (!session.think(id, `Hermes is working: ${snap.activeTool}`)) return lost();
        lv.lastTool = snap.activeTool;
      }
      // Even a complete sentence can be reversed by a tool that hasn't started yet.
      if (snap.running) return;
      // A quiet interval isn't a completion signal. Only use a reply following this exact user row.
      const ended = snap.lastTurn?.id !== priorTurn ? snap.lastTurn : null;
      const missed = snap.unobservedEnd?.at !== priorEnd ? snap.unobservedEnd : null;
      const answerId = missed?.answerId ?? ended?.answerId;
      if (ended && lv.turnId && ended.id !== lv.turnId) return settle();
      if (ended?.outcome && ended.outcome !== "done") return refused(id);
      const final = recent.slice(0, recent.indexOf(request)).find(m =>
        isTurnReply(m) && (!answerId || m.id === answerId) &&
        (!m.previewOnly || (ended?.outcome === "done" && ended.answerId === m.id)));
      if (!final) {
        if (ended || missed) {
          missingSince ??= Date.now();
          if (!answerId || Date.now() - missingSince >= FINAL_ROW_GRACE_MS) refused(id);
        }
        return;
      }
      if (final.text.trim() && !session.speak(id, final.text)) return lost();
      settle();
    }, TURN_POLL_MS);

    try {
      await session.start(settledLiveHistory(initialChat));
      if (lv.my !== gen.current || liveRef.current !== lv) {
        session.close();
        return;
      }
    } catch (e: unknown) {
      if (lv.my !== gen.current) return;
      teardown();
      setFail(e instanceof DOMException ? micFailure(e, osOf()) : voiceFailure(e));
    }
  };

  // Bind each asynchronous picker check to the conversation that requested it.
  // Snapshot fields, not the mutable chat; even first assignment can bring new history.
  const pickerCheck = (my: number) => {
    const initial = getStore().getState().chats[chatKey];
    const { sessionId, resetSeq } = initial ?? {};
    return () => {
      if (my !== gen.current) return false; // A newer card owns its own checking state.
      const chat = getStore().getState().chats[chatKey];
      if (chatKeyRef.current === chatKey && botRef.current?.name === bot.name &&
          !!chat === !!initial && chat?.sessionId === sessionId && chat?.resetSeq === resetSeq) return true;
      setCard(null);
      return false;
    };
  };

  const launchMode = async (mode: VoiceChatMode, liveInfo: VoiceLiveStatus) => {
    if (blocked.current || document.visibilityState === "hidden" || checkingStart.current || pendingSettings.has(bot.name)) return;
    const expected = expectation(liveInfo);
    if (mode === "gpt-live" && card) {
      if (card.failed || card.checking || !canStartLive(liveInfo)) return;
      checkingStart.current = true;
      const my = gen.current;
      const current = pickerCheck(my);
      setCard({ ...card, checking: true });
      try {
        const fresh = await store.voiceLiveStatus(bot.name);
        if (!current()) return;
        setCachedStatus(fresh);
        if (blocked.current || document.hidden || pendingSettings.has(bot.name) ||
            !canStartLive(fresh) || !sameLive(expected, expectation(fresh))) {
          setCard({ ...card, status: fresh, checking: false });
          return;
        }
      } catch {
        if (current()) setCard({ ...card, checking: false, failed: true });
        return;
      } finally {
        if (my === gen.current) checkingStart.current = false;
      }
    }
    allowVoice("call", bot.name);
    setCard(null);
    if (mode !== liveInfo.mode && liveInfo.supported) {
      void store
        .voiceSetMode(bot.name, mode)
        .then((next) => setCachedStatus(next))
        .catch(() => {});
    }
    if (mode === "gpt-live") {
      if (!canStartLive(liveInfo)) {
        setCard({ status: liveInfo, selected: "gpt-live", checking: false });
        return;
      }
      savedLive.delete(bot.name);
      if (expected) confirmedLive.set(bot.name, expected);
      await startGptLive(expected);
    } else {
      await startChained(liveInfo);
    }
  };

  const openModeCard = async (forceCard = false) => {
    if (off) {
      setFail({ head: off, hint: off === "voice.noApi" && osOf() === "linux" ? "voice.noApiLinux" : undefined });
      return;
    }
    if (blocked.current) return;
    setFail(null);
    const current = pickerCheck(++gen.current);
    let info: VoiceLiveStatus;
    const pending = pendingSettings.get(bot.name);
    try {
      if (pending) {
        setCard({ status: pending.previous, selected: "gpt-live", checking: true });
        await pending.done;
        if (!current()) return;
      }
      info = await store.voiceLiveStatus(bot.name);
      if (!current()) return;
      setCachedStatus(info);
    } catch (e: unknown) {
      if (!current()) return;
      if (pending) {
        setCard(prev => prev && { ...prev, checking: false, failed: true });
        return;
      }
      setFail(voiceFailure(e));
      return;
    }
    const preferred: VoiceChatMode = info.mode === "gpt-live" ? "gpt-live" : "chained";
    const saved = savedLive.get(bot.name);
    // An unconfirmed write needs review, but a fresh picker can be confirmed
    // directly. A confirmed write contradicted by status needs a recheck.
    const failed = saved === null ? !info.picker : saved !== undefined && !sameLive(saved, expectation(info));
    const needsCard = pending || forceCard || standby === "ended" || !voiceAllowed("call", bot.name) ||
      (preferred === "gpt-live" && (saved !== undefined || !canStartLive(info) || !sameLive(confirmedLive.get(bot.name), expectation(info))));
    if (needsCard) {
      // A reopened card is already interactive while the write settles.
      if (pending) {
        setCard(prev => prev && { ...prev, status: info, checking: false, failed });
      } else {
        setCard({ status: info, selected: preferred, checking: false, failed });
      }
      return;
    }
    await launchMode(preferred, info);
  };

  const toggleStandby = () => {
    const lv = liveRef.current;
    if (!lv) return;
    if (lv.standby) {
      lv.standby = undefined;
      lv.session.disableIdleProbe();
      setStandby("off");
    } else if (lv.session.enableIdleProbe()) {
      lv.standby = new LiveStandby();
      setStandby("on");
    } else setStandby("unavailable");
  };

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    if (chainedRef.current) {
      chainedRef.current.muted = next;
      for (const tr of chainedRef.current.stream.getAudioTracks()) tr.enabled = !next;
    }
    if (liveRef.current) {
      liveRef.current.standby?.reset();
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
        aria-disabled={off || offline || (!active && dictating) ? true : undefined}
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
      {!active && !off && !offline && !dictating && (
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
      status={card.status}
      selected={card.selected}
      checking={card.checking}
      failed={card.failed}
      onSetting={(setting) => {
        if (blocked.current || card.checking || checkingStart.current || pendingSettings.has(bot.name)) return;
        const my = gen.current;
        confirmedLive.delete(bot.name);
        savedLive.set(bot.name, null);
        setCard({ ...card, checking: true, failed: false });
        const done = store.voiceSetMode(bot.name, "gpt-live", setting).then((next) => {
          savedLive.set(bot.name, expectation(next) ?? null);
          if (my !== gen.current) return;
          setCachedStatus(next);
          setCard(prev => prev && { ...prev, status: next, checking: false });
        }).catch(() => {
          if (my === gen.current) setCard(prev => prev && { ...prev, checking: false, failed: true });
        }).finally(() => { pendingSettings.delete(bot.name); });
        pendingSettings.set(bot.name, { previous: card.status, done });
      }}
      onSelect={(mode) => {
        if (checkingStart.current && mode !== card.selected) {
          // Changing engines withdraws the pending Start, not a setting write.
          gen.current += 1;
          checkingStart.current = false;
          setCard({ ...card, selected: mode, checking: false });
          return;
        }
        setCard(prev => prev && { ...prev, selected: mode });
      }}
      onRecheck={() => {
        const my = gen.current;
        setCard((prev) => (prev ? { ...prev, checking: true } : prev));
        void store
          .voiceLiveStatus(bot.name)
          .then((next) => {
            if (my !== gen.current) return;
            savedLive.delete(bot.name);
            setCachedStatus(next);
            setCard((prev) => (prev ? { ...prev, status: next, checking: false, failed: false } : prev));
          })
          .catch(() => { if (my === gen.current) setCard((prev) => (prev ? { ...prev, checking: false, failed: true } : prev)); });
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
      {liveWarning && <span role="alert" className="voice-partial">{t("voice.errFailed")}</span>}
      {standby === "unavailable" && !liveWarning && <span role="alert" className="voice-partial">{t("voice.standbyUnavailable")}</span>}
      {caption && !liveWarning && standby !== "unavailable" && (
        <span className="voice-partial" data-testid="voice-call-caption">
          {caption}
        </span>
      )}
      <div className="voice-call-actions">
        {engine === "gpt-live" && status !== "connecting" && (
          <button type="button" className={`voice-call-act${standby === "on" ? " on" : ""}`}
            aria-label={t("voice.standby")} title={t("voice.standby")} aria-pressed={standby === "on"}
            onClick={toggleStandby} data-testid="voice-call-standby">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <circle cx="8" cy="8" r="6" /><path d="M8 4v4l3 2" />
            </svg>
          </button>
        )}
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
  ) : standby === "ended" && !dictating ? (
    <div className="voice-line" role="status" data-testid="voice-standby-ended">{t("voice.standbyEnded")}</div>
  ) : null;

  return { button, strip, active, cardOpen: Boolean(card), end: teardown, closeCard };
}