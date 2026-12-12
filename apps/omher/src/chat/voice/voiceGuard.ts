// Conversational voice hygiene (BOUNDARY rule 99): whole-utterance stop commands and speaker-echo filtering
// (mirroring Hermes Desktop's voice-stop-word.ts, voice-tts-echo.ts and voice-audible-speech.ts).

const STOP_PHRASES = new Set([
  "stop",
  "stop voice",
  "stop listening",
  "end voice",
  "end call",
  "goodbye",
  "bye",
  "never mind",
  "nevermind",
  "cancel",
  "그만",
  "그만해",
  "종료",
  "음성 종료",
  "대화 종료",
  "통화 종료",
  "멈춰",
  "취소",
]);

function normalizeText(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** True only when the whole utterance is a bare stop phrase (so "stop the server" still reaches the bot). */
export function isVoiceStopPhrase(text: string): boolean {
  const norm = normalizeText(text);
  return Boolean(norm) && STOP_PHRASES.has(norm);
}

/** Minimum characters before a transcript can be dropped as speaker echo (keeps short "yes" / "네" replies). */
export const MIN_ECHO_CHARS = 8;

function bigrams(s: string): Set<string> {
  const compact = s.replace(/\s+/g, "");
  const out = new Set<string>();
  for (let i = 0; i + 1 < compact.length; i += 1) out.add(compact.slice(i, i + 2));
  return out;
}

/** True when `transcript` substantially overlaps `audible` (reply text that actually played on the speaker). */
export function isTtsEcho(transcript: string, audible: string): boolean {
  const t = normalizeText(transcript);
  const a = normalizeText(audible);
  if (t.length < MIN_ECHO_CHARS || !a) return false;
  if (a.includes(t)) return true;
  // Token overlap for space-delimited languages (English, Korean phrases)
  const tWords = t.split(" ").filter((w) => w.length >= 2);
  const aSet = new Set(a.split(" ").filter((w) => w.length >= 2));
  if (tWords.length >= 3) {
    let hits = 0;
    for (const w of tWords) if (aSet.has(w)) hits += 1;
    if (hits / tWords.length >= 0.6) return true;
  }
  // Character bigram overlap handles CJK/Korean spacing differences
  const tBg = bigrams(t);
  const aBg = bigrams(a);
  if (tBg.size >= 4 && aBg.size > 0) {
    let hits = 0;
    for (const g of tBg) if (aBg.has(g)) hits += 1;
    if (hits / tBg.size >= 0.65) return true;
  }
  return false;
}

interface AudibleSpan {
  startedAt: number;
  endedAt: number | null;
  text: string;
}

export interface AudibleHandle {
  append(text: string): void;
  end(endNow?: number): void;
}

/** Tracks only reply text whose playback actually started, so post-playback echo checks never drop real turns. */
export class AudibleWindow {
  private spans: AudibleSpan[] = [];

  markStart(text: string, now = Date.now()): AudibleHandle {
    const clean = text.trim();
    const span: AudibleSpan = { startedAt: now, endedAt: null, text: clean };
    this.spans.push(span);
    if (this.spans.length > 24) this.spans.splice(0, this.spans.length - 16);
    return {
      append(more: string) {
        const piece = more.trim();
        if (!piece) return;
        span.text = span.text ? `${span.text} ${piece}` : piece;
      },
      end(endNow = Date.now()) {
        if (span.endedAt === null) span.endedAt = endNow;
      },
    };
  }

  endAll(now = Date.now()): void {
    for (const s of this.spans) {
      if (s.endedAt === null) s.endedAt = now;
    }
  }

  clear(): void {
    this.spans = [];
  }

  audibleBetween(fromMs: number, toMs: number): string {
    return this.spans
      .filter((s) => s.text && s.startedAt <= toMs && (s.endedAt === null || s.endedAt >= fromMs))
      .map((s) => s.text)
      .join(" ");
  }
}
