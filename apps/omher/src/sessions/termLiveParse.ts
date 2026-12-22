export const BOX_OR_RULE = /^[\u2500-\u259f\u2800-\u28ff\s|+\-=_.:>▌❯›»•⏺$%#]*$/;
const TUI_BRAND_PREFIX = /^(?:claude|codex|agy|gemini|opencode|omh|omo)\s+·\s+(.*)$/i;
const TUI_BANNER_OR_BAR =
  /^(?:\([^)]*\b(?:OmO|OMH)\s+Native\b[^)]*\)|\[[^\]]*\b(?:OmO|OMH)\s+Native\b[^\]]*\])|\bNative\s+v\d+(?:\.\d+)*\b|(?:^|\s)mem:[a-z0-9-]+(?:\s|$)|(?:^|\s)branch:\S+|(?:^|\s)effort\s+(?:low|medium|high|max)\b|\b\d+(?:\.\d+)?[KMG]\s*\/\s*\d+(?:\.\d+)?[KMG]\b|\(\d+(?:\.\d+)?%\)\s*\(auto\)|claude-[a-z0-9._-]+:(?:low|med|medium|high|max)\b/i;
const TUI_FOOTER_HINTS =
  /^(?:(?:bypass permissions|accept edits|plan mode)(?:\s+on)?(?:\s*\([^)]*\)?)?|(?:\?\s*)?for shortcuts(?:\s+orchestrator)?|esc to interrupt|ctrl\+[a-z0-9+]+(?:\s+to\s+.*)?|orchestrator|mode|\(?shift\+tab(?:\s+to(?:\s+cycle\)?)?)?|(?:to\s+)?cycle\)|(?:Ask\s+Hermes\s+anything|Ask\s+anything|Type\s+a\s+message|Send\s+a\s+message)\b.*)$/i;

export function isTuiNoise(line: string, includeAnyBrandStatus = false): boolean {
  if (TUI_BANNER_OR_BAR.test(line)) return true;
  const brand = TUI_BRAND_PREFIX.exec(line);
  if (brand) {
    if (includeAnyBrandStatus) return true;
    const rest = brand[1]!.replace(/^[⏵▸▾▴◀▶►◄?\s]+/, "").trim();
    return /^(?:bypass permissions|accept edits|plan mode|\?\s*for shortcuts)/i.test(rest) || TUI_FOOTER_HINTS.test(rest);
  }
  const clean = line.replace(/^[⏵▸▾▴◀▶►◄]+\s*/, "").trim();
  if (!clean) return true;
  return TUI_FOOTER_HINTS.test(clean);
}

export function filterTuiLine(line: string): string {
  const trimmed = line.replace(/\s+/g, " ").trim();
  if (!trimmed || BOX_OR_RULE.test(trimmed) || isTuiNoise(trimmed)) return "";
  return trimmed;
}
