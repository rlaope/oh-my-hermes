// Which state the character is in, from what the app already knows, and what each state looks like. No model is asked:
// the state is read from the chat's turn, the open asks and whether the person is typing.
import type { Angles } from "./motion";

export type HerState = "idle" | "typing" | "working" | "done" | "error" | "needs";

export interface Signals {
  /** A turn of the open bot runs. */
  turn: boolean;
  /** When the person last typed in the composer (ms), or null. */
  typedAt: number | null;
  /** The composer's microphone is recording or waiting for its transcript. */
  listening?: boolean;
  /** Approvals and questions waiting on the person. */
  asks: number;
  /** How the open bot's last turn ended and when (ms), or null when none ended while the app ran. */
  ended: { ok: boolean; at: number } | null;
  now: number;
}

/** How long after the last keystroke the person still counts as typing. */
export const TYPING_MS = 2000;
/** How long a finished turn shows as done, and a failed one as an error. */
export const DONE_MS = 3500;
export const ERROR_MS = 6000;

export function herState(s: Signals): HerState {
  // typing and speaking into the microphone are the same to her: the person is saying something
  if (s.listening || (s.typedAt !== null && s.now - s.typedAt < TYPING_MS)) return "typing";
  if (s.asks > 0) return "needs";
  if (s.turn) return "working";
  if (s.ended) {
    const age = s.now - s.ended.at;
    if (!s.ended.ok && age < ERROR_MS) return "error";
    if (s.ended.ok && age < DONE_MS) return "done";
  }
  return "idle";
}

export interface Look {
  /** Expression weights, 0 to 1. */
  happy: number;
  sad: number;
  surprised: number;
  /** Eyelids held this far closed. */
  lids: number;
  /** Where the gaze goes instead of the pointer, or null to follow the pointer. */
  focus: Angles | null;
  /** How much of the pointer's aim is followed when there is no `focus`. */
  attention: number;
}

/** The content is left of the panel the character lives in. */
const CONTENT: Angles = { yaw: -34, pitch: 7 };

export const LOOKS: Record<HerState, Look> = {
  // a faint smile, the pointer watched
  idle: { happy: 0.12, sad: 0, surprised: 0, lids: 0, focus: null, attention: 1 },
  // listening: turned to the content, eyes a little wider
  typing: { happy: 0.16, sad: 0, surprised: 0, lids: 0, focus: CONTENT, attention: 1 },
  // thinking: eyelids a little lower; the stage adds the glances aside
  working: { happy: 0.04, sad: 0, surprised: 0, lids: 0.04, focus: null, attention: 0.5 },
  done: { happy: 0.3, sad: 0, surprised: 0, lids: 0, focus: null, attention: 1 },
  // worried brows, never a face that blames
  error: { happy: 0, sad: 0.42, surprised: 0, lids: 0.05, focus: null, attention: 0.6 },
  // something waits on the person: she looks at the content, a little alert
  needs: { happy: 0.08, sad: 0, surprised: 0.04, lids: 0, focus: { yaw: -28, pitch: 2 }, attention: 1 },
};

/** A nod is not repeated more often than this (seconds): a run of short turns is not a run of celebrations. */
export const NOD_EVERY = 20;

/** An answer as plain words: code blocks out, marks of bold, links, headings and lists taken off. `lines` keeps the
 *  line breaks (the mini chat); without it everything is one line (the bubble). */
export function plainText(answer: string, lines = false): string {
  const out = answer
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/[*_~]{1,3}/g, "");
  return (lines ? out.replace(/[ \t]+/g, " ").replace(/\s*\n\s*/g, "\n") : out.replace(/\s+/g, " ")).trim();
}

/** The first sentence or two of an answer, as plain text of at most `max` characters, for the speech bubble. */
export function bubbleText(answer: string, max = 120, sentences = 2): string {
  const plain = plainText(answer);
  if (!plain) return "";
  // a sentence ends at . ! ? before a space or the end ("gateway.py" is one word), or at a CJK full stop
  const parts = plain.match(/.+?(?:[.!?]+(?=\s|$)|[。！？]+|$)/g) ?? [plain];
  let out = "";
  for (const p of parts.slice(0, sentences)) {
    if (out && (out + p).length > max) break;
    out += p;
  }
  out = out.trim();
  return out.length > max ? `${out.slice(0, max - 1).trimEnd()}…` : out;
}

/** An answer as a phone message: plain words only, with no web addresses or command lines, and at most three
 *  sentences. A path or a name inside a sentence stays: taking it out would leave the sentence broken. The whole answer, with its code and links, stays in the bot's chat. */
export function chatText(answer: string, max = 220): string {
  const kept = plainText(answer, true)
    .split("\n")
    .map((l) => l.replace(/https?:\/\/\S+/g, "").replace(/\s+/g, " ").trim())
    // a line that is a command, or that only named a link, says nothing here
    .filter((l) => l && !/^[$>#]\s|^(npm|pnpm|git|gh|cd|curl|uv|python3?|node|sh|bash)\s/.test(l) && !/^[\w\s]{0,24}:?$/.test(l) && /[\p{L}]{2}/u.test(l));
  return bubbleText(kept.join(" "), max, 3);
}

/** Whether a line the person sent is a command to the bot (`/skill`, `$plan`): those are not small talk. */
export const isCommand = (text: string): boolean => /^\s*[/$]\S/.test(text);
