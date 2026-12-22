// Deterministic code-preserving transcript tidy pass, prompt-hint builder, and tidy toggle preference (BOUNDARY rule 99).
// Kept outside the 4 Rule-54 pinned voice files so their localStorage/setItem invariants stay untouched.

const TIDY_KEY = "omher.voice.tidy";
const PROMPT_HINT_MAX = 1000;

const PROTECT_RE = new RegExp(
  [
    "```[\\s\\S]*?```|~~~[\\s\\S]*?~~~",
    "`[^`\\n]+`",
    "(?:(?<=^)|(?<=[\\s(\\[{,]))--?[A-Za-z0-9][A-Za-z0-9_-]*(?:=[^\\s,.;:!?)]+)?",
    "(?:(?<=^)|(?<=[\\s(\\[{,]))/[A-Za-z][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.-]+)*",
    "(?:(?<=^)|(?<=[\\s(\\[{,]))\\.{0,2}/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*",
    "(?:(?<=^)|(?<=[\\s(\\[{,]))[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*",
    "\\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\\b",
    "\\b[a-z]+[A-Z][A-Za-z0-9]*\\b",
    "\\b[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*\\b",
    "\\b[A-Za-z0-9_.-]+\\.(?:ts|tsx|js|jsx|mjs|cjs|py|rs|go|css|html|json|yaml|yml|md|sh|toml|sql)\\b",
    "\\b\\d+(?:[.:/_-]\\d+)*\\b",
  ].join("|"),
  "g",
);

const KO_FILLER_RE =
  /(?:^|(?<=[\s,]))(?:어+|음+|으음+|그+|저기+|아+)(?:\.{2,}|…+|,+)(?=\s|$)|(?:^|(?<=[\s,]))(?:어+|음+|으음+|저기)(?=\s+(?=[가-힣A-Za-z\u0000]))/g;

const EN_FILLER_RE =
  /(?:^|(?<=[\s,]))(?:u+m+|u+h+|e+r+m*|a+h+)(?:\.{2,}|…+|,+)?(?=\s|$|[,.!?])|(?:^|(?<=[\s,]))(?:like|you\s+know)\s*,\s*(?=\S)/gi;

const STUTTER_RE = /(?:^|(?<=\s))([A-Za-z]{2,}|[가-힣]{1,6})(?:\s+\1)+(?=\s|$|[,.!?])/gi;

/** Removes spoken Korean/English hesitation fillers and repeated stutters while preserving code verbatim. */
export function tidyTranscript(text: string): string {
  if (!text || !text.trim()) return text.trim();
  const saved: string[] = [];
  const masked = text.replaceAll("\u0000", "").replace(PROTECT_RE, (match) => {
    const idx = saved.length;
    saved.push(match);
    return `\u0000P${idx}\u0000`;
  });
  const lines = masked.split(/\r?\n/).map((raw) =>
    raw
      .replace(KO_FILLER_RE, " ")
      .replace(EN_FILLER_RE, " ")
      .replace(STUTTER_RE, "$1")
      .replace(/[ \t]{2,}/g, " ")
      .replace(/\s+([,.!?])/g, "$1")
      .replace(/^[,.\s]+(?=\S)/, "")
      .trim(),
  );
  const cleaned = lines.join("\n").trim().replace(/\u0000P(\d+)\u0000/g, (_, index: string) => saved[Number(index)]);
  return cleaned || text.trim();
}

/** Builds a bounded single-line STT prompt hint containing language context, workspace filenames, and slash commands. */
export function buildVoicePromptHint(opts: {
  lang?: string;
  files?: readonly string[];
  commands?: readonly string[];
}): string {
  const parts: string[] = [];
  if (opts.lang) parts.push(`lang:${opts.lang} en`);
  const seen = new Set<string>();
  const pushUnique = (items: readonly string[] | undefined, cap: number) => {
    if (!items) return;
    let count = 0;
    for (const raw of items) {
      const clean = raw.replace(/[\r\n\t]+/g, " ").trim();
      if (!clean || seen.has(clean)) continue;
      seen.add(clean);
      parts.push(clean);
      count += 1;
      if (count >= cap) break;
    }
  };
  pushUnique(opts.commands, 16);
  pushUnique(opts.files, 24);
  return parts.join(" ").slice(0, PROMPT_HINT_MAX).trim();
}

type TidyStore = Pick<Storage, "getItem" | "setItem">;
const tidyStore = (): TidyStore | null => {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
};

/** Whether the code-preserving filler tidy pass is enabled (`defaultOn` applies when unset). */
export function readVoiceTidy(defaultOn = false, store: TidyStore | null = tidyStore()): boolean {
  try {
    const v = store?.getItem(TIDY_KEY);
    if (v === "1" || v === "true") return true;
    if (v === "0" || v === "false") return false;
    return defaultOn;
  } catch {
    return defaultOn;
  }
}

/** Persist the user's tidy toggle choice without throwing in restricted storage environments. */
export function writeVoiceTidy(enabled: boolean, store: TidyStore | null = tidyStore()): void {
  try {
    store?.setItem(TIDY_KEY, enabled ? "1" : "0");
  } catch {
    // storage disabled: keep in-memory state only
  }
}
