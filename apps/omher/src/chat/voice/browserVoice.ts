// Browser Web Speech API fallbacks (SpeechRecognition STT & speechSynthesis TTS) + local voice bot lookup (BOUNDARY rule 99).
// Offered with separate browser permission when Hermes cannot record or read aloud.
import type { Bot } from "../../lib/protocol";
import { registerSpeechStopper, type SpeechState } from "./speech";

export interface BrowserSpeechRecEvent {
  resultIndex: number;
  results: ArrayLike<{
    isFinal: boolean;
    0?: { transcript?: string };
  }>;
}

export interface BrowserSpeechRec {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((ev: BrowserSpeechRecEvent) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type SpeechRecCtor = new () => BrowserSpeechRec;

function recognitionCtor(w: Record<string, unknown> = globalThis as unknown as Record<string, unknown>): SpeechRecCtor | null {
  const ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  return typeof ctor === "function" ? (ctor as SpeechRecCtor) : null;
}

/** True when this browser exposes Web Speech API `SpeechRecognition` or `webkitSpeechRecognition`. */
export function canBrowserRecognize(w?: Record<string, unknown>): boolean {
  return recognitionCtor(w) !== null;
}

/** Maps omher UI language (`ko`, `ja`, `zh`, `en`) to a BCP-47 speech locale tag. */
export function speechLocaleFor(lang?: string): string {
  const low = (lang ?? "").toLowerCase();
  if (low.startsWith("ko")) return "ko-KR";
  if (low.startsWith("ja")) return "ja-JP";
  if (low.startsWith("zh")) return "zh-CN";
  return "en-US";
}

export interface BrowserRecSession {
  stop(): void;
  cancel(): void;
}

export const STOP_GRACE_MS = 5000;

export function startBrowserRecognition(opts: {
  lang?: string;
  onInterim: (text: string) => void;
  onDone: (finalText: string) => void;
  onError: (code: string) => void;
  win?: Record<string, unknown>;
}): BrowserRecSession | null {
  const Ctor = recognitionCtor(opts.win);
  if (!Ctor) return null;
  let rec: BrowserSpeechRec;
  const startError = (e: unknown) =>
    e instanceof Error && (e.name === "NotAllowedError" || e.name === "SecurityError") ? "not-allowed" : "start-failed";
  try {
    rec = new Ctor();
    rec.lang = speechLocaleFor(opts.lang);
    rec.continuous = true;
    rec.interimResults = true;
  } catch (e) {
    opts.onError(startError(e));
    return null;
  }

  let settled = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let transcript = "";
  const close = (abort: boolean) => {
    if (settled) return false;
    settled = true;
    clearTimeout(timer);
    rec.onresult = rec.onerror = rec.onend = null;
    if (abort) {
      try {
        rec.abort();
      } catch {
        // Some browsers reject abort after the native recognizer has ended.
      }
    }
    return true;
  };
  const fail = (code: string) => {
    if (!close(true)) return;
    if (code === "no-speech") opts.onDone(transcript);
    else opts.onError(code);
  };
  rec.onresult = (ev) => {
    if (settled) return;
    transcript = Array.from(ev.results, row => row[0]?.transcript?.trim() ?? "").filter(Boolean).join(" ");
    opts.onInterim(transcript);
  };
  rec.onerror = ev => fail(ev.error || "failed");
  rec.onend = () => {
    if (close(false)) opts.onDone(transcript);
  };
  try {
    rec.start();
  } catch (e) {
    fail(startError(e));
  }
  if (settled) return null;
  return {
    stop() {
      if (settled || timer !== undefined) return;
      timer = setTimeout(() => fail("timeout"), STOP_GRACE_MS);
      try {
        rec.stop();
      } catch {
        fail("stop-failed");
      }
    },
    cancel() { close(true); },
  };
}

/** True when this browser exposes `window.speechSynthesis` and `SpeechSynthesisUtterance`. */
export function canBrowserSpeak(w: Record<string, unknown> = globalThis as unknown as Record<string, unknown>): boolean {
  const synth = w.speechSynthesis as { speak?: unknown; cancel?: unknown } | undefined;
  return typeof synth?.speak === "function" && typeof synth?.cancel === "function" && typeof w.SpeechSynthesisUtterance === "function";
}

/** Strips fenced code blocks and splits long text into short readable sentences for browser `speechSynthesis`. */
export function splitBrowserSpeech(raw: string, maxChars = 4000): { parts: string[]; cut: boolean } {
  const noFences = raw.replace(/```[\s\S]*?```|~~~[\s\S]*?~~~/g, " ").replace(/`([^`]+)`/g, "$1");
  const compact = noFences.replace(/\s+/g, " ").trim();
  if (!compact) return { parts: [], cut: false };
  const cut = compact.length > maxChars;
  const bounded = cut ? compact.slice(0, maxChars) : compact;
  const sentences = bounded.split(/(?<=[.!?…。！？])\s+/).map((s) => s.trim()).filter(Boolean);
  const parts: string[] = [];
  let buf = "";
  for (const s of sentences) {
    if (!buf) {
      buf = s;
    } else if (buf.length + 1 + s.length <= 420) {
      buf = `${buf} ${s}`;
    } else {
      parts.push(buf);
      buf = s;
    }
  }
  if (buf) parts.push(buf);
  return { parts: parts.length ? parts : [bounded], cut };
}

/** Speaks text using browser `window.speechSynthesis`, coordinated with `stopSpeech()` so mic/new answers cancel cleanly. */
export function readAloudBrowser(
  text: string,
  opts: {
    lang?: string;
    onState: (s: SpeechState) => void;
    owner?: AbortSignal;
    win?: Record<string, unknown>;
  },
): { stop(): void; done: Promise<void> } {
  const w = opts.win ?? (globalThis as unknown as Record<string, unknown>);
  const synth = w.speechSynthesis as SpeechSynthesis | undefined;
  const UtteranceCtor = w.SpeechSynthesisUtterance as (new (t: string) => SpeechSynthesisUtterance) | undefined;
  if (!synth || typeof UtteranceCtor !== "function") {
    return {
      stop: () => {},
      done: Promise.reject(new Error("speechSynthesis unavailable")),
    };
  }

  const { parts, cut } = splitBrowserSpeech(text);
  if (!parts.length) {
    return {
      stop: () => {},
      done: Promise.reject({ code: "voice_empty", message: "" }),
    };
  }

  let stopped = false;
  let activeResolve: (() => void) | null = null;

  const stop = () => {
    if (stopped) return;
    stopped = true;
    try {
      synth.cancel();
    } catch {
      // ignore cancel errors on detached windows
    }
    activeResolve?.();
  };

  const unregister = registerSpeechStopper(stop, opts.owner);

  const done = (async () => {
    opts.onState({ kind: "loading" });
    const locale = speechLocaleFor(opts.lang);
    for (let i = 0; i < parts.length; i += 1) {
      if (stopped) return;
      opts.onState({
        kind: "playing",
        part: i,
        parts: parts.length,
        cut,
        textMax: 4000,
        provider: "browser",
      });
      await new Promise<void>((resolve, reject) => {
        if (stopped) return resolve();
        const utter = new UtteranceCtor(parts[i]);
        utter.lang = locale;
        const finish = (error?: Error) => {
          if (activeResolve !== end) return;
          activeResolve = null;
          utter.onend = utter.onerror = null;
          if (error) reject(error);
          else resolve();
        };
        const end = () => finish();
        activeResolve = end;
        utter.onend = end;
        utter.onerror = (ev) => {
          if (stopped || ev.error === "canceled" || ev.error === "interrupted") {
            stopped = true;
            end();
          } else finish(new Error(ev.error || "playback failed"));
        };
        try {
          synth.cancel();
          synth.speak(utter);
        } catch (e) {
          finish(e instanceof Error ? e : new Error("playback failed"));
        }
      });
    }
  })().finally(unregister);

  return { stop, done };
}

/** Finds the preferred local online Hermes bot (default profile first) for TermChat/TermKeys server STT/TTS. */
export function resolveLocalVoiceBot(bots: readonly Bot[]): Bot | undefined {
  const localOnline = bots.filter((b) => !b.host && b.status === "online");
  return localOnline.find((b) => b.is_default) ?? localOnline[0];
}

/** True when a bridge voice refusal indicates server STT/TTS is unavailable and browser Web Speech fallback should take over. */
export function isVoiceFallbackCode(code: string): boolean {
  return (
    code === "voice_no_provider" ||
    code === "voice_disabled" ||
    code === "voice_unsupported" ||
    code === "voice_not_ready" ||
    code === "no_voice_bot" ||
    code === "bot_offline" ||
    code === "disconnected"
  );
}
