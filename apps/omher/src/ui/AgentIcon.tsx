// The mark of an agent or CLI (Claude Code, Codex, Grok, pi, omp, OMH…), a sibling of ModelIcon. The SVG
// files in src/assets/agents are the vendors' marks as published (Lobe Icons, MIT; pi.dev's favicon, MIT; omp's
// official mark; the OMH Kami face), imported as text and drawn inline so monochrome marks follow the text
// colour (`currentColor`) on both themes. Each file draws at its optical scale (../harness/optical) inside an
// unchanged box. Unknown ids get an initials badge (`LetterMark`); `MarkTile` puts any mark on a small muted tile
// for the surfaces where an agent is chosen.
import type { CSSProperties, ReactNode } from "react";
import { assetRaw, assetUrl } from "../harness/assets";
import { opticalScale } from "../harness/optical";
import { t } from "../i18n";

export type AgentMark =
  | { kind: "svg"; id: string; title: string; viewBox: string; body: string; mono: boolean; evenodd: boolean; scale: number }
  | { kind: "img"; id: string; title: string; src: string; scale: number }
  | { kind: "letter"; id: null; title: string; letter: string };

/** The badge letters of a name: the first letters of its first two words (`zed-agent` -> ZA), else its first. */
export function initialsOf(name: string): string {
  const words = name.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  if (!words.length) return "?";
  const pick = words.length > 1 ? words[0][0] + words[1][0] : words[0][0];
  return pick.toUpperCase();
}

/** Pull viewBox and inner markup out of a published SVG file; ids get a per-mark prefix so two marks never clash. */
function parse(id: string, title: string, raw: string, file: string): AgentMark {
  const open = /<svg\b([^>]*)>/.exec(raw);
  if (!open) return { kind: "letter", id: null, title, letter: initialsOf(title) };
  const attrs = open[1];
  const body = raw
    .slice(open.index + open[0].length, raw.lastIndexOf("</svg>"))
    .replace(/<title>[\s\S]*?<\/title>/g, "")
    .replace(/\bid="([^"]+)"/g, (_, x) => `id="ag-${id}-${x}"`)
    .replace(/url\(#([^)]+)\)/g, (_, x) => `url(#ag-${id}-${x})`)
    .trim();
  return {
    kind: "svg",
    id,
    title,
    viewBox: /viewBox="([^"]+)"/.exec(attrs)?.[1] ?? "0 0 24 24",
    body,
    mono: /fill="currentColor"/.test(attrs),
    evenodd: /fill-rule="evenodd"/.test(attrs),
    scale: opticalScale(file),
  };
}

const SVG: [string, string, string, string][] = (
  [
  ["omh", "OMH", "omh.svg"],
  ["claude", "Claude Code", "claudecode-color.svg"],
  // Codex draws the OpenAI (GPT) mark bare (Lobe's codex-color.svg is a white app tile, a blank square at 16px)
  ["codex", "Codex", "openai.svg"],
  ["openai", "OpenAI", "openai.svg"],
  ["gemini", "Gemini CLI", "geminicli.svg"],
  ["gemini-app", "Gemini", "gemini-color.svg"],
  ["grok", "Grok", "grok.svg"],
  ["grokbot", "Grok Bot", "grokbot.svg"],
  ["pi", "pi", "pi.svg"],
  ["omp", "omp", "omp.svg"],
  ["opencode", "opencode", "opencode.svg"],
  ["cursor", "Cursor", "cursor.svg"],
  ["amp", "Amp", "amp-color.svg"],
  ["cline", "Cline", "cline.svg"],
  ["antigravity", "Antigravity", "antigravity.svg"],
  ["copilot", "GitHub Copilot", "githubcopilot.svg"],
  ["goose", "Goose", "goose.svg"],
  ["kilo", "Kilo Code", "kilocode.svg"],
  ["junie", "Junie", "junie.svg"],
  ["qwen", "Qwen Code", "qwen.svg"],
  ["windsurf", "Windsurf", "windsurf.svg"],
  ["trae", "TRAE", "trae.svg"],
  ["roo", "Roo Code", "roocode.svg"],
  ] as [string, string, string][]
).map(([id, title, file]) => [id, title, assetRaw(file) ?? "", file]);

const MARKS: Record<string, AgentMark> = Object.fromEntries(SVG.map(([id, title, raw, file]) => [id, parse(id, title, raw, file)] as const));

/** Every agent id with a mark, in the order the grid shows them (23). */
export const AGENT_IDS: string[] = SVG.map(([id]) => id);

/** Other spellings people and files use for the same agent. */
const ALIASES: Record<string, string> = {
  claudecode: "claude",
  "claude-code": "claude",
  chatgpt: "openai",
  geminicli: "gemini",
  "gemini-cli": "gemini",
  "grok-bot": "grokbot",
  githubcopilot: "copilot",
  "github-copilot": "copilot",
  kilocode: "kilo",
  "kilo-code": "kilo",
  roocode: "roo",
  "roo-code": "roo",
  "qwen-code": "qwen",
  agy: "antigravity",
  "antigravity-cli": "antigravity",
  "oh-my-hermes": "omh",
  kami: "omh",
};

const byFile = new Map<string, AgentMark>();

/** The mark in `file` (a name in src/assets/agents, no folder), titled `title`; a letter mark when there is no such
 *  file. */
export function fileMark(file: string, title: string): AgentMark {
  const key = `${file}\u0000${title}`;
  const hit = byFile.get(key);
  if (hit) return hit;
  const stem = file.replace(/\.[a-z]+$/i, "");
  const raw = assetRaw(file);
  const src = raw ? undefined : assetUrl(file);
  const mark: AgentMark = raw
    ? parse(stem, title, raw, file)
    : src
      ? { kind: "img", id: stem, title, src, scale: opticalScale(file) }
      : { kind: "letter", id: null, title, letter: initialsOf(title) };
  byFile.set(key, mark);
  return mark;
}

/** The mark for an agent id (case-insensitive, aliases allowed); unknown ids get a letter mark. */
export function agentIcon(id: string | null | undefined): AgentMark {
  const key = (id ?? "").trim().toLowerCase();
  const mark = MARKS[ALIASES[key] ?? key];
  if (mark) return mark;
  const name = (id ?? "").trim();
  return { kind: "letter", id: null, title: name || t("mark.unknown"), letter: initialsOf(name) };
}

/** An agent no mark is known for: its initials on the muted tile (never a colour, never another agent's mark). */
export function LetterMark({ letter, size = 16, className, style }: { letter: string; size?: number; className?: string; style?: CSSProperties }) {
  const box: CSSProperties = {
    width: size,
    height: size,
    borderRadius: Math.min(6, Math.max(3, Math.round(size * 0.3))),
    fontSize: Math.max(6, Math.round(size * (letter.length > 1 ? 0.44 : 0.56))),
    ...style,
  };
  return (
    <span aria-hidden="true" className={`mk-letter${className ? ` ${className}` : ""}`} data-agent="letter" style={box}>
      {letter}
    </span>
  );
}

/** A mark on a small rounded muted tile, `size` square: for the lists where an agent is chosen (the Cmd+T launcher,
 *  Settings › Agents). Elsewhere marks are drawn bare. */
export function MarkTile({ size = 20, children }: { size?: number; children: ReactNode }) {
  return (
    <span className="mk-tile" data-testid="mark-tile" style={{ width: size, height: size }}>
      {children}
    </span>
  );
}

/** A viewBox zoomed by `scale` about its centre (> 1 draws larger, < 1 smaller), the box itself unchanged. */
function zoom(viewBox: string, scale: number): string {
  if (scale === 1) return viewBox;
  const [x, y, w, h] = viewBox.split(/[\s,]+/).map(Number);
  if (![x, y, w, h].every(Number.isFinite)) return viewBox;
  const nw = w / scale;
  const nh = h / scale;
  const r = (n: number) => Math.round(n * 1000) / 1000;
  return `${r(x + (w - nw) / 2)} ${r(y + (h - nh) / 2)} ${r(nw)} ${r(nh)}`;
}

export function AgentIcon({
  id,
  file,
  size = 16,
  style,
  className,
}: {
  id: string | null | undefined;
  /** Draw the mark in this file of src/assets/agents instead ([`fileMark`], titled by `id`). */
  file?: string;
  size?: number;
  style?: CSSProperties;
  className?: string;
}) {
  const mark = file ? fileMark(file, id ?? "") : agentIcon(id);
  const cls = `agent-ic${className ? ` ${className}` : ""}`;
  if (mark.kind === "img") {
    return (
      <img src={mark.src} width={size} height={size} alt="" aria-hidden="true" className={cls} draggable={false}
        data-agent={mark.id} style={mark.scale === 1 ? style : { transform: `scale(${mark.scale})`, ...style }} />
    );
  }
  if (mark.kind === "letter") return <LetterMark letter={mark.letter} size={size} className={cls} style={style} />;
  return (
    <svg
      width={size}
      height={size}
      viewBox={zoom(mark.viewBox, mark.scale)}
      fill={mark.mono ? "currentColor" : undefined}
      fillRule={mark.evenodd ? "evenodd" : undefined}
      aria-hidden="true"
      className={cls}
      data-agent={mark.id}
      style={mark.scale > 1 ? { overflow: "visible", ...style } : style}
      // static markup from the bundled asset files (no user input)
      dangerouslySetInnerHTML={{ __html: mark.body }}
    />
  );
}
