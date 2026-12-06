// Recognizes Hermes' OMH memory recall status line so Desktop renders the line-art open-book SVG icon instead of a
// raw emoji or text glyph (`◫ OMH — recalled 2 memories`, legacy `🧠 OMH — recalled 2 memories`, Discord `<:name:id>`,
// Slack `:shortcode:`, or bare `OMH — recalled …`).
const OMH_RECALL_RE =
  /^(?:(?:<a?:[A-Za-z0-9_]+:\d+>|:[A-Za-z0-9_+-]+:|[^\sA-Za-z0-9]{1,8})\s+)?(OMH\s+[—–-]\s+recalled\b.*)$/;

export interface OmhRecallStatus {
  text: string;
}

export function parseOmhRecallStatus(raw: string): OmhRecallStatus | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const match = OMH_RECALL_RE.exec(trimmed);
  if (!match) return null;
  return { text: match[1] };
}
