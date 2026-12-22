// The composer's microphone (BOUNDARY rule 54): press to record in this window, press again (or Enter) to stop,
// Cancel (or Escape) to discard what is not in the draft yet. While it records, the recording goes to the bot's own
// Hermes slice by slice (voice.ts SLICE_*), each slice a whole file of its own and one request at a time, and each
// transcript lands in the draft at the caret as it comes, never sent by omher. While a slice is with Hermes the next
// one keeps recording (it is cut only once that answer is back), so no slices queue up when Hermes is slower than
// speech: a stop waits for what is on its way plus the last slice, about one transcription.
// The microphone opens only on the press and every track is stopped on stop, cancel, an error, a chat switch, the
// window being hidden and the composer going away.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Bot, VoiceInfo } from "../../lib/protocol";
import { useStore } from "../../state/store";
import { useServerMode } from "../../app/remote";
import { lang, t, type Key } from "../../i18n";
import { setMicBusy, stopSpeech, voiceInfoOnce } from "./speech";
import { startPcmCapture, type PcmCapture } from "./pcmCapture";
import {
  allowVoice,
  blobBase64,
  browserVoiceChoice,
  canRecord,
  clock,
  micFailure,
  osOf,
  pickMime,
  RECORD_MAX_BYTES,
  RECORD_MAX_MS,
  rms,
  serial,
  sliceDue,
  QUIET_LEVEL,
  STT_WHERE,
  voiceAllowed,
  voiceFailure,
} from "./voice";
import { startStreamVad, VAD_BAR_COUNT } from "./vad";
import { readVoiceTidy, tidyTranscript, writeVoiceTidy } from "./tidy";
import { canBrowserRecognize, isVoiceFallbackCode, startBrowserRecognition } from "./browserVoice";
import { SquareIcon } from "./ReadAloud";
import { BrowserVoiceNotice, VoiceNotice } from "./VoiceNotice";
import "./voice.css";

const MicIcon = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="9" y="3" width="6" height="11" rx="3" />
    <path d="M5.5 11a6.5 6.5 0 0 0 13 0" />
    <path d="M12 17.5V21" />
  </svg>
);

type Phase = { kind: "idle" } | { kind: "opening" } | { kind: "recording"; started: number; mode?: "server" | "browser" } | { kind: "transcribing" };
type Line =
  | { kind: "done"; provider: string; limit: boolean; tidied?: boolean }
  | { kind: "silent"; limit: boolean }
  | { kind: "fail"; head: Key; said?: string; hint?: Key };
/** One slice of a recording: its own MediaRecorder, so its bytes are a whole file Hermes can read alone. */
type Slice = { recorder: MediaRecorder; chunks: Blob[] };
type Take = {
  my: number;
  stream: MediaStream;
  slice: Slice;
  type: string;
  /** bytes of the whole recording so far, against RECORD_MAX_BYTES */
  bytes: number;
  limit: boolean;
  timers: ReturnType<typeof setTimeout>[];
  /** the sound level, when the webview gives one (pause detection and the dot) */
  meter: { ctx: AudioContext; analyser: AnalyserNode; buf: Float32Array<ArrayBuffer> } | null;
  vadStop?: (() => void) | null;
  sliceAt: number;
  quietMs: number;
  /** when the last answer for a slice came back (0: none yet) */
  backAt: number;
  /** recorders started and not yet ended, slices on their way to Hermes, whether stop was asked */
  live: number;
  pending: number;
  stopping: boolean;
  /** optional live streaming STT relay (`/api/audio/transcribe-stream`) */
  liveStt: { streamId: string; capture: PcmCapture; unsub: () => void; failed: boolean } | null;
  /** buffered MediaRecorder clip kept until live streaming STT produces a final transcript, for error fallback */
  liveFallbackBlob: Blob | null;
  /** true while waiting for `voice.stt.final` or `voice.stt.error` after `voiceSttStop` */
  liveSttStopPending: boolean;
  /** true once live streaming STT already delivered a final result for this take */
  liveSttDone: boolean;
  liveSttStopTimer: ReturnType<typeof setTimeout> | null;
  /** warm-up lease acquired for this take */
  leased: boolean;
  /** non-overlapping recorder handoff pending on stop (for audio/mp4 on macOS WKWebView) */
  cutAfterStop: boolean;
  settled: boolean;
  heard: boolean;
  provider: string;
};

/** One request at a time from this window to Hermes: slices of a recording (and of a recording cancelled a moment ago,
 *  still running in Hermes) wait their turn instead of piling up there (they would slow each other down). */
const lane = serial();
const TICK_MS = 100;

/** A sound meter on the stream, or null where the webview has no Web Audio for it (then slices are cut by time). */
function meterOf(stream: MediaStream): Take["meter"] {
  const AC = (globalThis as { AudioContext?: typeof AudioContext }).AudioContext;
  if (!AC) return null;
  let ctx: AudioContext | null = null;
  try {
    ctx = new AC();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(analyser);
    void ctx.resume().catch(() => {}); // a webview may start it suspended when the press is a moment past
    return { ctx, analyser, buf: new Float32Array(analyser.fftSize) };
  } catch {
    void ctx?.close().catch(() => {});
    return null;
  }
}

export interface VoiceMic {
  /** The button for the composer's row, or null when this chat has no microphone. */
  button: ReactNode;
  /** The recording's state, the first-use notice or the last outcome, for above the text. */
  line: ReactNode;
  /** A recording runs: Enter stops it instead of sending. */
  recording: boolean;
  /** Something can be cancelled (opening, recording, transcribing): Escape cancels it. */
  busy: boolean;
  stop(): void;
  cancel(): void;
}

export function useVoiceMic({
  bot,
  offline,
  insert,
  focusBox,
  target,
  allowBrowserFallback = false,
  promptHint,
  defaultTidy = false,
  compact = false,
}: {
  bot?: Bot;
  offline: boolean;
  insert: (words: string) => void;
  /** Put the keyboard in the composer's text box (after Continue, so Enter stops and Escape cancels the recording). */
  focusBox: () => void;
  /** Optional stable target identity (e.g., terminal session id) for cancelling capture on switch. */
  target?: string;
  /** Allow Web Speech API fallback when Hermes STT is unavailable. */
  allowBrowserFallback?: boolean;
  /** Optional domain/vocabulary prompt hint for STT. */
  promptHint?: string;
  /** Default code-preserving filler tidy setting. */
  defaultTidy?: boolean;
  /** Compact toolbar presentation (e.g., mobile terminal keybar). */
  compact?: boolean;
}): VoiceMic {
  const s = useStore();
  const remote = useServerMode().mode === "remote";
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [line, setLine] = useState<Line | null>(null);
  const [warmup, setWarmup] = useState<Key | null>(null);
  const [partial, setPartial] = useState("");
  const [ask, setAsk] = useState<VoiceInfo | "browser" | null>(null);
  const [now, setNow] = useState(0);
  const [vadPaused, setVadPaused] = useState(false);
  const [bars, setBars] = useState<number[]>(() => Array.from({ length: VAD_BAR_COUNT }, () => 0.16));
  const [tidyOn, setTidyOn] = useState(() => readVoiceTidy(defaultTidy));
  const tidyRef = useRef(tidyOn);
  tidyRef.current = tidyOn;
  const take = useRef<Take | null>(null);
  const browserStop = useRef<(() => void) | null>(null);
  const gen = useRef(0);
  const [supported] = useState(() => canRecord());
  const [browserSupported] = useState(() => canBrowserRecognize());
  const insertRef = useRef(insert);
  insertRef.current = insert;
  const btn = useRef<HTMLButtonElement>(null);
  const dot = useRef<HTMLSpanElement>(null);
  // read aloud is off while this composer's microphone opens, records or waits for its transcript (speech.ts)
  const busyNow = phase.kind !== "idle";
  useEffect(() => setMicBusy(busyNow), [busyNow]);
  useEffect(() => {
    if (target === undefined) return;
    return () => {
      gen.current += 1;
      releaseRef.current();
      setAsk(null);
      setPhase({ kind: "idle" });
    };
  }, [target]);
  useEffect(() => () => setMicBusy(false), []);

  /** Stop every track, timer, live STT capture and the meter of a take. */
  const closeMic = (k: Take, cancelStream = false) => {
    k.timers.forEach((x) => clearTimeout(x));
    k.timers.length = 0;
    if (k.liveSttStopTimer !== null) {
      clearTimeout(k.liveSttStopTimer);
      k.liveSttStopTimer = null;
    }
    k.liveFallbackBlob = null;
    k.liveSttStopPending = false;
    k.stream.getTracks().forEach((tr) => tr.stop());
    void k.meter?.ctx.close().catch(() => {});
    if (k.vadStop) {
      k.vadStop();
      k.vadStop = null;
    }
    k.meter = null;
    if (k.liveStt) {
      k.liveStt.capture.stop();
      if (cancelStream) {
        k.liveStt.unsub();
        const sid = k.liveStt.streamId;
        k.liveStt = null;
        if (bot) void s.voiceSttCancel(bot.name, sid).catch(() => {});
      }
    }
    if (k.leased && bot) {
      k.leased = false;
      void s.voiceLease(bot.name, "stt", "omher-dictation", false).catch(() => {});
    }
  };
  /** Stop every track and timer of the take and let go of it (its bytes too). */
  const release = () => {
    const stopBrowser = browserStop.current;
    browserStop.current = null;
    stopBrowser?.();
    const k = take.current;
    take.current = null;
    setPartial("");
    setVadPaused(false);
    setBars(Array.from({ length: VAD_BAR_COUNT }, () => 0.16));
    if (!k) return;
    const r = k.slice.recorder;
    r.ondataavailable = null;
    r.onstop = null;
    r.onerror = null;
    if (r.state !== "inactive") {
      try {
        r.stop();
      } catch {
        /* already stopped */
      }
    }
    k.slice.chunks.length = 0;
    closeMic(k, true);
  };
  const cancel = () => {
    gen.current += 1;
    release();
    setPhase({ kind: "idle" });
  };
  const releaseRef = useRef(release);
  releaseRef.current = release;
  // the composer goes (a chat switch, Settings): the microphone closes and an answer still on its way is dropped
  useEffect(
    () => () => {
      gen.current += 1;
      releaseRef.current();
    },
    [],
  );
  // the window is hidden or the page unloads: nothing records in the background
  useEffect(() => {
    const away = () => {
      if (document.visibilityState === "hidden" && take.current) {
        gen.current += 1;
        releaseRef.current();
        setPhase({ kind: "idle" });
      }
    };
    const gone = () => {
      gen.current += 1;
      releaseRef.current();
    };
    document.addEventListener("visibilitychange", away);
    window.addEventListener("pagehide", gone);
    return () => {
      document.removeEventListener("visibilitychange", away);
      window.removeEventListener("pagehide", gone);
    };
  }, []);

  const browserOk = allowBrowserFallback && browserSupported;
  if (!bot && !browserOk) return { button: null, line: null, recording: false, busy: false, stop: () => {}, cancel: () => {} };
  const botOff: Key | null = bot ? (bot.host ? "voice.offPeer" : remote ? "voice.offRemote" : !supported ? "voice.noApi" : null) : null;
  const off: Key | null = bot && !botOff ? null : browserOk ? null : (botOff ?? "voice.noApi");

  const startBrowser = (confirmed = false) => {
    if (!browserOk) return;
    if (!confirmed && browserVoiceChoice("mic") !== "allow") {
      setAsk("browser");
      return;
    }
    stopSpeech();
    setAsk(null);
    setLine(null);
    setPartial("");
    const my = ++gen.current;
    const started = Date.now();
    setNow(started);
    setPhase({ kind: "recording", started, mode: "browser" });
    const handle = startBrowserRecognition({
      lang: lang(),
      onInterim: (txt) => {
        if (my === gen.current) setPartial(txt);
      },
      onDone: (txt) => {
        if (my !== gen.current) return;
        browserStop.current = null;
        setPartial("");
        setPhase({ kind: "idle" });
        const outText = txt.trim() ? (tidyRef.current ? tidyTranscript(txt) : txt) : "";
        if (outText.trim()) {
          insertRef.current(outText);
          setLine({ kind: "done", provider: t("voice.browserListening"), limit: false, tidied: tidyRef.current });
        } else {
          setLine({ kind: "silent", limit: false });
        }
      },
      onError: (code) => {
        if (my !== gen.current) return;
        browserStop.current = null;
        setPartial("");
        setPhase({ kind: "idle" });
        setLine({ kind: "fail", head: code === "not-allowed" ? "voice.micDenied" : "voice.errFailed", said: code });
      },
    });
    if (!handle) {
      setPhase({ kind: "idle" });
      setLine({ kind: "fail", head: "voice.noApi" });
      return;
    }
    browserStop.current = handle.stop;
  };

  /** The take is over (stopped, every slice ended and transcribed): how it went, in one line. */
  const settle = (k: Take) => {
    if (k.my !== gen.current || !k.stopping || k.live || k.pending || k.settled) return;
    k.settled = true;
    if (k.leased && bot) {
      k.leased = false;
      void s.voiceLease(bot.name, "stt", "omher-dictation", false).catch(() => {});
    }
    setLine(k.heard ? { kind: "done", provider: k.provider, limit: k.limit, tidied: tidyRef.current } : { kind: "silent", limit: k.limit });
    setPhase({ kind: "idle" });
  };

  /** Something failed: the take ends with one line, and what is still waiting for its turn is dropped. */
  const fail = (k: Take, failure: Omit<Extract<Line, { kind: "fail" }>, "kind">) => {
    if (k.my !== gen.current) return;
    gen.current += 1;
    if (take.current === k) release();
    else closeMic(k);
    setLine({ kind: "fail", ...failure });
    setPhase({ kind: "idle" });
  };

  /** A slice's bytes to Hermes, in this window's one lane; its words go into the draft as they come. */
  const send = (k: Take, blob: Blob) => {
    k.pending += 1;
    const stale = () => k.my !== gen.current;
    lane(async () => {
      if (stale() || !bot) return null; // cancelled while it waited: nothing goes out
      const data = await blobBase64(blob);
      return stale() ? null : s.voiceTranscribe(bot.name, data, blob.type, { prompt_hint: promptHint, tidy: tidyRef.current });
    }).then(
      (out) => {
        if (!out || stale()) return;
        if (out.transcript.trim()) {
          const text = tidyRef.current && !out.tidied ? tidyTranscript(out.transcript) : out.transcript;
          if (text.trim()) {
            insertRef.current(text);
            k.heard = true;
            k.provider = out.provider;
          }
        }
      },
      (e: unknown) => {
        const code = typeof e === "object" && e !== null && "code" in e ? String((e as { code?: unknown }).code ?? "") : "";
        if (browserOk && isVoiceFallbackCode(code)) {
          gen.current += 1;
          release();
          setPhase({ kind: "idle" });
          startBrowser();
          return;
        }
        fail(k, voiceFailure(e));
      },
    ).finally(() => {
      k.pending -= 1;
      k.backAt = Date.now();
      settle(k);
    });
  };

  /** Finalize the pending `voiceSttStop` wait once, falling back to the buffered MediaRecorder clip on error/timeout. */
  const finishLiveSttStop = (k: Take, useFallback: boolean) => {
    if (k.liveSttStopTimer !== null) {
      clearTimeout(k.liveSttStopTimer);
      k.liveSttStopTimer = null;
    }
    if (!k.liveSttStopPending) return;
    k.liveSttStopPending = false;
    const fb = k.liveFallbackBlob;
    k.liveFallbackBlob = null;
    k.pending = Math.max(0, k.pending - 1);
    if (useFallback && fb && fb.size) send(k, fb);
    else settle(k);
  };

  /** A new slice on the take's stream: a fresh recorder, so the slice is a file of its own. */
  const begin = (k: Take): Slice => {
    const recorder = new MediaRecorder(k.stream, k.type ? { mimeType: k.type } : undefined);
    const sl: Slice = { recorder, chunks: [] };
    recorder.ondataavailable = (ev) => {
      if (k.my !== gen.current || !ev.data.size) return;
      sl.chunks.push(ev.data);
      k.bytes += ev.data.size;
      if (k.bytes >= RECORD_MAX_BYTES) stopTake(true);
    };
    recorder.onstop = () => {
      if (k.my !== gen.current) return;
      k.live -= 1;
      const blob = new Blob(sl.chunks, { type: recorder.mimeType || k.type || "audio/webm" });
      sl.chunks.length = 0;
      if (blob.size && !k.liveSttDone && (!k.liveStt || k.liveStt.failed)) send(k, blob);
      if (k.cutAfterStop && !k.stopping && take.current === k) {
        k.cutAfterStop = false;
        try {
          k.slice = begin(k);
        } catch (e) {
          fail(k, micFailure(e, osOf()));
        }
        return;
      }
      if (k.stopping && !k.live) {
        // the last slice has its bytes: the microphone closes, and only what is still on its way is waited for
        if (take.current === k) take.current = null;
        if (k.liveStt && !k.liveStt.failed) {
          k.liveStt.capture.stop();
          k.timers.forEach((x) => clearTimeout(x));
          k.timers.length = 0;
          k.stream.getTracks().forEach((tr) => tr.stop());
          void k.meter?.ctx.close().catch(() => {});
          if (k.vadStop) {
            k.vadStop();
            k.vadStop = null;
          }
          k.meter = null;
          k.liveFallbackBlob = blob;
          k.liveSttStopPending = true;
          k.pending += 1;
          setPhase({ kind: "transcribing" });
          const sid = k.liveStt.streamId;
          k.liveSttStopTimer = setTimeout(() => {
            if (k.my !== gen.current || !k.liveSttStopPending) return;
            setPartial("");
            if (k.liveStt) {
              k.liveStt.failed = true;
              k.liveStt.unsub();
              k.liveStt = null;
            }
            if (bot) void s.voiceSttCancel(bot.name, sid).catch(() => {});
            finishLiveSttStop(k, true);
          }, 12_000);
          if (bot) {
            void s.voiceSttStop(bot.name, sid).catch(() => {
              if (k.liveStt) {
                k.liveStt.failed = true;
                k.liveStt.unsub();
                k.liveStt = null;
              }
              finishLiveSttStop(k, true);
            });
          } else {
            finishLiveSttStop(k, true);
          }
          return;
        }
        closeMic(k);
        if (k.pending) setPhase({ kind: "transcribing" });
        settle(k);
      }
    };
    recorder.onerror = (ev) => fail(k, micFailure((ev as Event & { error?: unknown }).error, osOf()));
    recorder.start(1000); // a chunk a second, so the size limit is seen while it records
    k.live += 1;
    k.sliceAt = Date.now();
    k.quietMs = 0;
    return sl;
  };

  /** The running slice ends and the next starts: for audio/mp4 (macOS WKWebView) stop old first to avoid
   *  overlapping MediaRecorders on one MediaStream; for webm/ogg start the next first so no sound falls between them. */
  const cut = (k: Take) => {
    if (k.stopping || take.current !== k) return;
    const old = k.slice;
    if (k.type.includes("mp4")) {
      k.cutAfterStop = true;
      if (old.recorder.state !== "inactive") old.recorder.stop();
      return;
    }
    try {
      k.slice = begin(k);
    } catch (e) {
      return fail(k, micFailure(e, osOf()));
    }
    if (old.recorder.state !== "inactive") old.recorder.stop();
  };

  const stopTake = (limit = false) => {
    const k = take.current;
    if (!k || k.stopping) return;
    k.limit = k.limit || limit;
    k.stopping = true;
    if (k.slice.recorder.state !== "inactive") k.slice.recorder.stop();
  };

  const open = async () => {
    if (!bot) return;
    const myBot = bot;
    stopSpeech(); // an answer being read aloud would be recorded with the voice
    const my = ++gen.current;
    setLine(null);
    setWarmup(null);
    setPhase({ kind: "opening" });
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      if (my === gen.current) {
        setLine({ kind: "fail", ...micFailure(e, osOf()) });
        setPhase({ kind: "idle" });
      }
      return;
    }
    if (my !== gen.current) return stream.getTracks().forEach((tr) => tr.stop());
    const type = pickMime((x) => MediaRecorder.isTypeSupported(x));
    const k: Take = {
      my, stream, type, slice: null as unknown as Slice, bytes: 0, limit: false, timers: [], meter: null,
      sliceAt: 0, quietMs: 0, backAt: 0, live: 0, pending: 0, stopping: false,
      liveStt: null, liveFallbackBlob: null, liveSttStopPending: false, liveSttDone: false, liveSttStopTimer: null,
      leased: true, cutAfterStop: false, settled: false, heard: false, provider: "",
    };
    setPartial("");
    void s.voiceLease(myBot.name, "stt", "omher-dictation", true).then(({ warning }) => {
      if (gen.current !== my || take.current !== k || k.settled || !k.leased) return;
      if (warning === "failed" || warning === "missing_msvcp") {
        setWarmup(warning === "missing_msvcp" && osOf() === "windows" ? "voice.warmupRuntime" : "voice.warmupFailed");
      }
    }).catch(() => {});
    try {
      k.slice = begin(k);
    } catch (e) {
      stream.getTracks().forEach((tr) => tr.stop());
      if (k.leased) {
        k.leased = false;
        void s.voiceLease(myBot.name, "stt", "omher-dictation", false).catch(() => {});
      }
      setLine({ kind: "fail", ...micFailure(e, osOf()) });
      return setPhase({ kind: "idle" });
    }
    take.current = k;
    k.meter = meterOf(stream);
    // Try live streaming STT (`/api/audio/transcribe-stream`) when the bot has it enabled; any refusal or error falls
    // back seamlessly to the recorded blob without losing the take.
    void voiceInfoOnce(myBot.name, s.voiceInfo)
      .then(async (info) => {
        if (!info.stt.streaming || k.my !== gen.current || k.stopping || take.current !== k) return;
        let streamId = "";
        let ready = false;
        const cap = await startPcmCapture(stream, (pcmBase64) => {
          if (!ready || !streamId || k.my !== gen.current || k.stopping) return;
          void s.voiceSttChunk(myBot.name, streamId, pcmBase64).catch(() => {});
        });
        if (!cap || k.my !== gen.current || k.stopping || take.current !== k) {
          cap?.stop();
          return;
        }
        const unsub = s.onBridgeEvent((ev) => {
          if (k.my !== gen.current || !streamId) return;
          if (ev.event === "voice.stt.partial" && ev.stream_id === streamId) {
            setPartial(ev.text);
          } else if (ev.event === "voice.stt.final" && ev.stream_id === streamId) {
            setPartial("");
            unsub();
            k.liveStt = null;
            k.liveSttDone = true;
            if (ev.transcript.trim()) {
              const text = tidyRef.current ? tidyTranscript(ev.transcript) : ev.transcript;
              if (text.trim()) {
                insertRef.current(text);
                k.heard = true;
                k.provider = ev.provider;
              }
            }
            finishLiveSttStop(k, false);
          } else if (ev.event === "voice.stt.error" && ev.stream_id === streamId) {
            setPartial("");
            unsub();
            if (k.liveStt) {
              k.liveStt.failed = true;
              k.liveStt.capture.stop();
              k.liveStt = null;
            }
            if (k.stopping) {
              finishLiveSttStop(k, true);
            }
          }
        });
        try {
          const started = await s.voiceSttStart(myBot.name, cap.sampleRate);
          if (k.my !== gen.current || k.stopping || take.current !== k) {
            unsub();
            cap.stop();
            void s.voiceSttCancel(myBot.name, started.stream_id).catch(() => {});
            return;
          }
          streamId = started.stream_id;
          ready = true;
          k.liveStt = { streamId, capture: cap, unsub, failed: false };
        } catch {
          unsub();
          cap.stop();
        }
      })
      .catch(() => {});
    const vadHandle = startStreamVad(stream, {
      onPause: () => {
        if (take.current === k && !k.stopping) setVadPaused(true);
      },
      onResume: () => {
        if (take.current === k && !k.stopping) setVadPaused(false);
      },
      onLevels: (nextBars) => {
        if (take.current === k && !k.stopping) setBars(nextBars);
      },
    });
    k.vadStop = vadHandle?.stop ?? null;
    const started = Date.now();
    k.timers.push(setTimeout(() => stopTake(true), RECORD_MAX_MS));
    let ticks = 0;
    const tick = () => {
      if (take.current !== k || k.stopping) return;
      const m = k.meter;
      if (m) {
        m.analyser.getFloatTimeDomainData(m.buf);
        const level = rms(m.buf);
        k.quietMs = level < QUIET_LEVEL ? k.quietMs + TICK_MS : 0;
        dot.current?.style.setProperty("--lvl", String(Math.min(1, level * 10)));
      }
      // a slice is cut only when not using live streaming STT and the prior request is back
      const at = Date.now();
      if (!k.liveStt && !k.cutAfterStop && !k.pending && k.live === 1 && sliceDue(at - k.sliceAt, m ? k.quietMs : null, k.backAt ? at - k.backAt : null)) cut(k);
      if (ticks++ % 5 === 0) setNow(Date.now());
      if (take.current === k) k.timers.push(setTimeout(tick, TICK_MS));
    };
    tick();
    setPhase({ kind: "recording", started });
  };

  const press = () => {
    if (off) return setLine({ kind: "fail", head: off, hint: off === "voice.noApi" && osOf() === "linux" ? "voice.noApiLinux" : undefined });
    if (offline && !browserOk) return;
    if (phase.kind === "recording") {
      if (phase.mode === "browser") {
        browserStop.current?.();
        return;
      }
      return stopTake();
    }
    if (phase.kind !== "idle") return cancel();
    if (ask) return setAsk(null);
    setLine(null);
    if (!bot || botOff || offline) return startBrowser();
    if (voiceAllowed("mic", bot.name)) return void open();
    voiceInfoOnce(bot.name, s.voiceInfo).then(
      (info) => {
        if (info.supported) setAsk(info);
        else if (browserOk) startBrowser();
        else setLine({ kind: "fail", head: "voice.errUnsupported", said: info.line });
      },
      (e: unknown) => {
        const code = typeof e === "object" && e !== null && "code" in e ? String((e as { code?: unknown }).code ?? "") : "";
        if (browserOk && isVoiceFallbackCode(code)) startBrowser();
        else setLine({ kind: "fail", ...voiceFailure(e) });
      },
    );
  };

  const toggleTidy = () => {
    const next = !tidyOn;
    setTidyOn(next);
    writeVoiceTidy(next);
  };

  const recording = phase.kind === "recording";
  const label = off
    ? t(off)
    : recording
      ? t("voice.stopRecording")
      : phase.kind === "transcribing"
        ? t("voice.cancelTranscribing")
        : t("voice.record");
  const button = (
    <button
      ref={btn}
      type="button"
      className={`att-plus voice-mic${compact ? " compact" : ""}${recording ? " on" : ""}`}
      aria-label={label}
      title={label}
      aria-pressed={recording}
      aria-disabled={off || (offline && !browserOk) ? true : undefined}
      onClick={press}
      data-testid="mic"
      data-state={off ? "off" : phase.kind}
    >
      {recording ? <SquareIcon /> : <MicIcon />}
    </button>
  );
  const cancelBtn = (
    <button type="button" className="voice-link" onClick={cancel} data-testid="mic-cancel">
      {t("voice.cancel")}
    </button>
  );
  const tidyBtn = (
    <button
      type="button"
      className={`voice-tidy-chip${tidyOn ? " on" : ""}`}
      aria-pressed={tidyOn}
      onClick={toggleTidy}
      data-testid="mic-tidy-toggle"
    >
      {t("voice.tidyToggle")}
    </button>
  );
  const limitNote = (limit: boolean) => limit && <span className="voice-by">{t("voice.limit", { max: clock(RECORD_MAX_MS) })}</span>;
  const shown: ReactNode = ask === "browser" ? (
    <BrowserVoiceNotice
      use="mic"
      onContinue={() => {
        setAsk(null);
        startBrowser(true);
        requestAnimationFrame(focusBox);
      }}
      onCancel={() => {
        setAsk(null);
        requestAnimationFrame(() => btn.current?.focus());
      }}
    />
  ) : ask && bot ? (
    <VoiceNotice
      testId="mic-notice"
      title={t("voice.micTitle")}
      body={t("voice.micBody", { bot: bot.display_name })}
      where={t(STT_WHERE[ask.stt.where], { provider: ask.stt.provider })}
      onContinue={() => {
        allowVoice("mic", bot.name);
        setAsk(null);
        void open();
        // the keyboard goes to the text box, where Enter stops the recording and Escape cancels it
        requestAnimationFrame(focusBox);
      }}
      onCancel={() => {
        setAsk(null);
        requestAnimationFrame(() => btn.current?.focus());
      }}
    />
  ) : phase.kind === "opening" ? (
    <div className="voice-line" role="status" data-testid="mic-opening">
      {t("voice.opening")} {cancelBtn}
    </div>
  ) : phase.kind === "recording" ? (
    <div className={`voice-line rec${vadPaused ? " paused" : ""}`} data-testid="mic-recording">
      <span ref={dot} className={`voice-dot${take.current?.meter ? " lvl" : ""}`} aria-hidden="true" data-testid="mic-level" />
      <span className="voice-wave" aria-hidden="true" data-testid="mic-wave">
        {bars.map((b, i) => (
          <span key={i} className="voice-bar" style={{ transform: `scaleY(${Math.max(0.16, Math.min(1, b)).toFixed(2)})` }} />
        ))}
      </span>
      {/* the live region holds the words only: the clock changes every second and is not read out each time */}
      <span role="status" data-testid="mic-recording-status">
        {vadPaused ? t("voice.pausedSilence") : t("voice.recording")} {warmup && t(warmup)}
      </span>
      <span className="voice-time" aria-hidden="true" data-testid="mic-elapsed">
        {clock(Math.max(0, now - phase.started))}
      </span>
      <span className="voice-by" aria-hidden="true">
        / {clock(RECORD_MAX_MS)}
      </span>
      {partial && (
        <span className="voice-partial voice-interim" data-testid="mic-partial">
          {partial}
        </span>
      )}
      {tidyBtn}
      <span className="voice-by">{t("voice.stopHint")}</span>
      {cancelBtn}
    </div>
  ) : phase.kind === "transcribing" ? (
    <div className="voice-line" role="status" data-testid="mic-transcribing">
      {t("voice.transcribing")} {warmup && t(warmup)} {cancelBtn}
    </div>
  ) : line?.kind === "done" ? (
    <div className="voice-line quiet" role="status" data-testid="mic-done">
      {line.provider ? t("voice.transcribedBy", { provider: line.provider }) : t("voice.transcribed")}
      {limitNote(line.limit)}
    </div>
  ) : line?.kind === "silent" ? (
    <div className="voice-line" role="status" data-testid="mic-silent">
      {t("voice.noSpeech")}
      {limitNote(line.limit)}
    </div>
  ) : line?.kind === "fail" ? (
    <div className="voice-line err" role="alert" data-testid="mic-error">
      <b>{t(line.head)}</b>
      {line.said && <span className="voice-said">{line.said}</span>}
      {line.hint && <span className="voice-said">{t(line.hint)}</span>}
    </div>
  ) : null;
  const stop = () => {
    if (phase.kind === "recording" && phase.mode === "browser") browserStop.current?.();
    else stopTake();
  };
  return { button, line: shown, recording, busy: phase.kind !== "idle", stop, cancel };
}
