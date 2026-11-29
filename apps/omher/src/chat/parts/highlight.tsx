// Syntax colours in a chat's code blocks. refractor (Prism's grammars, MIT) tokenizes a fenced block into a tree of
// spans that this file turns into React elements: no HTML string, no eval, no worker. The highlighter and each language
// load on demand (their own chunks), the first time a block of that language is drawn, so a chat's first paint pays
// nothing for them; until then, and for a language not listed here or a block over HL_MAX, the block is plain text.
// Colours are the theme's `--ansi-*` tokens (chat.css), 4.5:1 or more in both themes. A block is highlighted once
// settled: a bot's streaming answer shows a code block only after its closing fence (answerSoFar), and a block that
// keeps growing elsewhere is drawn plain until it has not changed for HL_SETTLE_MS. Results are kept per (language,
// code) in a small cache, so a chat re-rendering its answer does not tokenize a block again. Behaviour after
// 2rami/kasaterm (MIT) CodeBlock (its alias table), code written fresh.
import { useEffect, useState, type ReactNode } from "react";

/** The languages highlighted, by refractor's own grammar names. */
export type HlLang =
  | "typescript"
  | "tsx"
  | "javascript"
  | "jsx"
  | "json"
  | "python"
  | "rust"
  | "go"
  | "bash"
  | "yaml"
  | "toml"
  | "markup"
  | "css"
  | "sql"
  | "diff"
  | "markdown";

interface Syntax {
  (prism: unknown): void;
  displayName: string;
  aliases?: string[];
}
type Mod = { default: Syntax };

// one dynamic import per language, so each is its own chunk and loads only when needed
const LOAD: Record<HlLang, () => Promise<Mod>> = {
  typescript: () => import("refractor/typescript"),
  tsx: () => import("refractor/tsx"),
  javascript: () => import("refractor/javascript"),
  jsx: () => import("refractor/jsx"),
  json: () => import("refractor/json"),
  python: () => import("refractor/python"),
  rust: () => import("refractor/rust"),
  go: () => import("refractor/go"),
  bash: () => import("refractor/bash"),
  yaml: () => import("refractor/yaml"),
  toml: () => import("refractor/toml"),
  markup: () => import("refractor/markup"),
  css: () => import("refractor/css"),
  sql: () => import("refractor/sql"),
  diff: () => import("refractor/diff"),
  markdown: () => import("refractor/markdown"),
};

/** A fence's language word as people write it, to the grammar that draws it. */
const ALIAS: Record<string, HlLang> = {
  ts: "typescript",
  typescript: "typescript",
  mts: "typescript",
  cts: "typescript",
  tsx: "tsx",
  js: "javascript",
  javascript: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  node: "javascript",
  jsx: "jsx",
  json: "json",
  jsonc: "json",
  json5: "json",
  py: "python",
  python: "python",
  python3: "python",
  rs: "rust",
  rust: "rust",
  go: "go",
  golang: "go",
  bash: "bash",
  sh: "bash",
  shell: "bash",
  zsh: "bash",
  console: "bash",
  shellsession: "bash",
  yaml: "yaml",
  yml: "yaml",
  toml: "toml",
  html: "markup",
  htm: "markup",
  xml: "markup",
  svg: "markup",
  xhtml: "markup",
  css: "css",
  sql: "sql",
  diff: "diff",
  patch: "diff",
  md: "markdown",
  markdown: "markdown",
};

/** Characters of the largest block highlighted; a larger one stays plain text. */
export const HL_MAX = 20_000;
/** A block that changed this recently is still being written: it stays plain until it settles. */
export const HL_SETTLE_MS = 250;
/** Highlighted blocks kept. */
const CACHE_MAX = 200;

/** The grammar for a fence's language word (`ts`, `language-py`, `Shell`), or null for plain text. */
export function hlLang(word: string | undefined | null): HlLang | null {
  const w = (word ?? "").trim().toLowerCase().replace(/^language-/, "").split(/[\s{,]/)[0];
  return Object.hasOwn(ALIAS, w) ? ALIAS[w] : null;
}

/** A node of refractor's tree, as far as it is read here. */
type HNode =
  | { type: "text"; value: string }
  | { type: "element"; tagName: string; properties?: { className?: unknown }; children: HNode[] };

interface Core {
  register(s: Syntax): void;
  highlight(code: string, lang: string): { children: HNode[] };
}

let core: Core | null = null;
let corePending: Promise<Core> | null = null;
/** How the highlighter's own chunk is loaded (a test swaps it for one that fails). */
export const hlChunk = { core: (): Promise<{ refractor: unknown }> => import("refractor/core") };
const loaded = new Set<HlLang>();
const pending = new Map<HlLang, Promise<void>>();
const cache = new Map<string, ReactNode>();

/** Loads the highlighter and `lang`'s grammar (once each). */
export function loadLang(lang: HlLang): Promise<void> {
  if (loaded.has(lang)) return Promise.resolve();
  let p = pending.get(lang);
  if (!p) {
    if (!corePending) {
      const c = hlChunk.core().then((m) => (core = m.refractor as unknown as Core));
      corePending = c;
      // a chunk that failed to load (offline for a moment, an app updated under the page) is tried again by the next
      // block, rather than leaving every block plain until a reload
      c.catch(() => {
        if (corePending === c) corePending = null;
      });
    }
    p = Promise.all([corePending, LOAD[lang]()]).then(([c, m]) => {
      c.register(m.default);
      loaded.add(lang);
    });
    p.catch(() => pending.delete(lang)); // a failed chunk load may be tried again
    pending.set(lang, p);
  }
  return p;
}

/** Prism's token classes, kept only when they are plain words (`token`, `keyword`, `class-name`). */
function classOf(n: Extract<HNode, { type: "element" }>): string | undefined {
  const c = n.properties?.className;
  const list = Array.isArray(c) ? c : typeof c === "string" ? c.split(" ") : [];
  const ok = list.filter((x): x is string => typeof x === "string" && /^[a-z][a-z0-9-]{0,40}$/.test(x));
  return ok.length ? ok.join(" ") : undefined;
}

/** refractor's tree as elements: every element becomes a span with its token classes, text stays text. */
function toReact(nodes: HNode[]): ReactNode[] {
  return nodes.map((n, i) => (n.type === "text" ? n.value : <span key={i} className={classOf(n)}>{toReact(n.children)}</span>));
}

/** `code` highlighted as `lang` now, when its grammar is loaded; null when it is not (yet), or the block is too big. */
export function highlightNow(code: string, lang: HlLang): ReactNode | null {
  if (code.length > HL_MAX || !core || !loaded.has(lang)) return null;
  const key = `${lang}\u0000${code}`;
  const hit = cache.get(key);
  if (hit !== undefined) {
    cache.delete(key);
    cache.set(key, hit);
    return hit;
  }
  let out: ReactNode;
  try {
    out = toReact(core.highlight(code, lang).children);
  } catch {
    return null;
  }
  cache.set(key, out);
  if (cache.size > CACHE_MAX) cache.delete(cache.keys().next().value as string);
  return out;
}

const cached = (code: string, lang: HlLang) => cache.has(`${lang}\u0000${code}`);

// the last new block seen per language and when: a block that grows from it within HL_SETTLE_MS is still being written
const lastSeen = new Map<HlLang, { code: string; at: number }>();

/** Whether `code` is a block still being written: it extends the last new block of its language, seen just now. */
function stillGrowing(code: string, lang: HlLang, now: number): boolean {
  const prev = lastSeen.get(lang);
  if (!prev || prev.code !== code) lastSeen.set(lang, { code, at: now });
  return !!prev && prev.code !== code && code.startsWith(prev.code) && now - prev.at < HL_SETTLE_MS;
}

/** A fenced block's code: highlighted when its language is known and loaded and it has settled, else plain text. */
export function HighlightedCode({ code, lang }: { code: string; lang: HlLang | null }) {
  const [, setTick] = useState(0);
  const usable = !!lang && code.length <= HL_MAX;
  const growing = usable && !cached(code, lang) && stillGrowing(code, lang, Date.now());
  const shown = usable && !growing ? highlightNow(code, lang) : null;
  useEffect(() => {
    if (!usable || shown !== null) return;
    let live = true;
    // still being written: look again once it has settled; else load the grammar and draw again
    const timer = setTimeout(() => {
      if (growing) setTick((t) => t + 1);
      else void loadLang(lang).then(() => live && setTick((t) => t + 1), () => {});
    }, growing ? HL_SETTLE_MS : 0);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [code, lang, usable, shown, growing]);
  return <>{shown ?? code}</>;
}
