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

interface WordSpan {
  word: string;
  start: number;
  end: number;
}

function wordSpans(text: string): WordSpan[] {
  const out: WordSpan[] = [];
  for (const m of text.matchAll(/[\p{L}\p{N}]+/gu)) {
    if (m.index === undefined) continue;
    out.push({ word: m[0].toLowerCase(), start: m.index, end: m.index + m[0].length });
  }
  return out;
}

/**
 * Compute only the unspoken suffix of `currentText` given `alreadySpoken`, without mid-word character slicing
 * when Hermes' committed final message differs in whitespace, markdown, or stripped interim prefixes from
 * accumulated streaming deltas.
 */
export function unsentReplyDelta(alreadySpoken: string, currentText: string): string {
  if (!currentText) return "";
  if (!alreadySpoken) return currentText;
  if (currentText.startsWith(alreadySpoken)) return currentText.slice(alreadySpoken.length);

  const spoken = wordSpans(alreadySpoken);
  const current = wordSpans(currentText);
  if (!spoken.length) return currentText;
  if (!current.length) return "";

  const sliceAfter = (count: number) => (count < current.length ? currentText.slice(current[count].start) : "");

  // 1. Spoken words are a normalized prefix of current words (whitespace/markdown/punctuation changed).
  if (spoken.length <= current.length) {
    let prefixMatch = true;
    for (let i = 0; i < spoken.length; i += 1) {
      if (spoken[i].word !== current[i].word) {
        prefixMatch = false;
        break;
      }
    }
    if (prefixMatch) return sliceAfter(spoken.length);
  }

  // 2. A suffix of already-spoken words matches a prefix of current words (e.g. interim/think prefix stripped).
  const maxOverlap = Math.min(spoken.length, current.length);
  for (let k = maxOverlap; k >= 1; k -= 1) {
    if (k === 1 && spoken.length > 1 && current.length > 1 && current[0].word.length < 4) continue;
    let ok = true;
    for (let j = 0; j < k; j += 1) {
      if (spoken[spoken.length - k + j].word !== current[j].word) {
        ok = false;
        break;
      }
    }
    if (ok) return sliceAfter(k);
  }

  // 3. Tail anchor of already-spoken words appears inside current words.
  const anchorLen = Math.min(3, spoken.length);
  if (anchorLen >= 2 && current.length >= anchorLen) {
    for (let i = current.length - anchorLen; i >= 0; i -= 1) {
      let ok = true;
      for (let j = 0; j < anchorLen; j += 1) {
        if (spoken[spoken.length - anchorLen + j].word !== current[i + j].word) {
          ok = false;
          break;
        }
      }
      if (ok) return sliceAfter(i + anchorLen);
    }
  }

  // 4. Character-level normalized fallback for unspaced CJK markdown changes.
  let normSpoken = "";
  for (const w of spoken) normSpoken += w.word;
  let normCurrent = "";
  const normCurrentMap: number[] = [];
  for (let i = 0; i < currentText.length; i += 1) {
    const ch = currentText[i];
    if (/[\p{L}\p{N}]/u.test(ch)) {
      normCurrent += ch.toLowerCase();
      normCurrentMap.push(i);
    }
  }
  if (normCurrent.startsWith(normSpoken)) {
    return normCurrent.length > normSpoken.length ? currentText.slice(normCurrentMap[normSpoken.length]) : "";
  }
  if (normSpoken.endsWith(normCurrent)) return "";

  return currentText;
}
