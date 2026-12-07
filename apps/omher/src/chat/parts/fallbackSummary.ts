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
    .replace(/\s+via\s+[^();.\n]+$/i, "")
    .replace(/[.;:,]+$/, "")
    .trim();
  return s || null;
};

const classifyReason = (text: string): FallbackReason | null => {
  if (/\b429\b|rate[_ -]?limit|cooling down|quota|too many requests/i.test(text)) return "rateLimit";
  if (/\b529\b|overloaded|capacity/i.test(text)) return "overloaded";
  if (/timed?\s*out|timeout|deadline/i.test(text)) return "timeout";
  if (/\b(?:401|403)\b|unauthori[sz]ed|invalid[_ ]?(?:api[_ ]?)?key|authentication|credential/i.test(text)) return "auth";
  if (/could not be reached|unreachable|\b(?:502|503|504)\b|connection|network|econnrefused/i.test(text)) return "unavailable";
  return null;
};

/** Extract `{ from, to, reason }` from a Hermes fallback notice string (with or without leading prefix). */
export function parseFallbackSummary(raw: string): FallbackSummary {
  const detail = fallbackDetail(raw);
  if (!detail) return { from: null, to: null, reason: null };

  // Match `<from> could not respond|could not be reached|failed ...; using <to>.`
  const fromMatch = /^(.+?)\s+(?:could not respond|could not be reached|failed|is unavailable)\b/i.exec(detail);
  // Require a `; using <target>` clause (or explicit `using <target> via <provider>`) so prose like
  // "Using another model now." is not misread as a model id.
  const toMatch =
    /;\s*using\s+([^;\n]+?)(?:\s+via\s+[^.;\n]+)?(?:\.(?:\s|$)|;|$)/i.exec(detail) ??
    /\busing\s+([^;\n]+?)\s+via\s+[^.;\n]+(?:\.(?:\s|$)|;|$)/i.exec(detail);

  const from = fromMatch ? cleanTarget(fromMatch[1]) : null;
  const to = toMatch ? cleanTarget(toMatch[1]) : null;
  const reason = classifyReason(detail);

  return { from, to, reason };
}
