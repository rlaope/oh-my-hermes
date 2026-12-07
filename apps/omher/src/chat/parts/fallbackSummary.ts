// Parses Hermes' raw backup-model / provider fallback sentence into a quiet one-line switch summary
// (`from -> to` + optional short reason tag) while keeping the full original sentence for click-to-expand.
import { fallbackDetail } from "../../state/store";

export type FallbackReason = "rateLimit" | "timeout" | "overloaded" | "auth" | "unavailable";

export interface FallbackSummary {
  from: string | null;
  to: string | null;
  reason: FallbackReason | null;
}

const cleanTarget = (raw: string): string | null => {
  const s = raw
    .trim()
    .replace(/[.;:,]+$/, "")
    .replace(/\s+for\s+this\s+response$/i, "")
    .replace(/\s+via\s+[^();\n]+$/i, "")
    .replace(/[.;:,]+$/, "")
    .trim();
  return s || null;
};

const classifyReason = (text: string): FallbackReason | null => {
  if (!text) return null;
  if (/\b429\b|rate[_ -]?limit|cooling down|quota|too many requests/i.test(text)) return "rateLimit";
  if (/\b529\b|overloaded|capacity/i.test(text)) return "overloaded";
  if (/timed?\s*out|timeout|deadline/i.test(text)) return "timeout";
  if (/\b(?:401|403)\b|unauthori[sz]ed|invalid[_ ]?(?:api[_ ]?)?key|authentication|credential/i.test(text)) return "auth";
  if (/could not be reached|unreachable|\bunavailable\b|\b(?:502|503|504)\b|connection|network|econnrefused/i.test(text))
    return "unavailable";
  return null;
};

/** Extract `{ from, to, reason }` from a Hermes fallback notice string (with or without leading prefix). */
export function parseFallbackSummary(raw: string): FallbackSummary {
  const detail = fallbackDetail(raw);
  if (!detail) return { from: null, to: null, reason: null };

  // Drop trailing cooldown/retry sentence before parsing target and error reason so numbers like
  // "Primary retry eligible in ~429 s" never pollute reason classification.
  const primarySentence = detail.replace(/\s+Primary retry eligible\b[\s\S]*$/i, "").trim();

  // Prefer the last `; using ` clause so quoted raw errors containing `; using ...` cannot shadow
  // the actual backup target.
  const switchMatches = Array.from(primarySentence.matchAll(/;\s*using\s+/gi));
  const lastSwitch = switchMatches.length > 0 ? switchMatches[switchMatches.length - 1] : null;

  let beforeSwitch = primarySentence;
  let toRaw: string | null = null;
  if (lastSwitch && lastSwitch.index !== undefined) {
    beforeSwitch = primarySentence.slice(0, lastSwitch.index).trim();
    const afterSwitch = primarySentence.slice(lastSwitch.index + lastSwitch[0].length);
    // Stop at a sentence-ending dot (`.` followed by whitespace or end), `;`, or newline while
    // preserving dotted model/provider identifiers such as `z.ai` or `api.deepseek.com`.
    toRaw = afterSwitch.split(/\.(?:\s|$)|;|\n/)[0] ?? "";
  } else {
    // Fallback when there is no `; using ` clause: require an explicit `using <target> via <provider>`
    // so generic prose like "Using another model now." is not misread as a model id.
    const explicit = /\busing\s+([^;\n]+?\s+via\s+[^();\n]+?)(?:\s+for\s+this\s+response)?(?:\.(?:\s|$)|;|$)/i.exec(
      primarySentence,
    );
    if (explicit && explicit.index !== undefined) {
      beforeSwitch = primarySentence.slice(0, explicit.index).trim();
      toRaw = explicit[1];
    }
  }

  // Match `<from> could not respond|could not be reached|failed|[is ]unavailable...`
  const fromMatch = /^(.+?)\s+(could not respond|could not be reached|failed|(?:is\s+)?unavailable)\b([\s\S]*)$/i.exec(
    beforeSwitch,
  );

  const from = fromMatch ? cleanTarget(fromMatch[1]) : null;
  const to = toRaw ? cleanTarget(toRaw) : null;
  // Scope reason classification to the failure verb + error clause only (never from/to ids or cooldowns).
  const reasonScope = fromMatch ? `${fromMatch[2]}${fromMatch[3]}` : toRaw ? "" : beforeSwitch;
  const reason = classifyReason(reasonScope);

  return { from, to, reason };
}
