// Interview answers in the shape Hermes' clarify tool reads back (tools/clarify_tool.py `_clean_answer`).
import { parseChoice } from "./choices";

/** The person's pick for one question: chosen labels plus an optional "Other" text. */
export interface Pick {
  chosen: string[];
  other: string;
}
export const EMPTY: Pick = { chosen: [], other: "" };

/** What Hermes reads back for a question: the label (or the typed text), a JSON array of labels for a
 *  multi-select question, or null when skipped. */
export function answerOf(q: Pick, multi: boolean): string | null {
  const other = q.other.trim();
  if (multi) {
    const all = [...q.chosen, ...(other ? [other] : [])];
    return all.length ? JSON.stringify(all) : null;
  }
  if (other) return other;
  return q.chosen[0] ?? null;
}

/** answerOf read back: the pick an answer sent for a question with these choices (a multi-select one sent a JSON
 *  array). A text that is none of the choices is the typed "Other". */
export function pickOf(answer: string | null | undefined, choices: string[], multi: boolean): Pick {
  if (answer == null) return EMPTY;
  let all = [answer];
  if (multi) {
    try {
      const v: unknown = JSON.parse(answer);
      if (Array.isArray(v) && v.every((x) => typeof x === "string")) all = v;
    } catch {
      /* a plain text answer */
    }
  }
  const chosen = all.filter((a) => choices.includes(a));
  return { chosen, other: all.filter((a) => !choices.includes(a)).join(", ") };
}

/** A pick as a folded line reads it: the choices' titles (not their descriptions) and the typed text, or null. */
export function pickText(p: Pick | undefined): string | null {
  const q = p ?? EMPTY;
  const all = [...q.chosen.map((c) => parseChoice(c).title), ...(q.other.trim() ? [q.other.trim()] : [])];
  return all.length ? all.join(", ") : null;
}
