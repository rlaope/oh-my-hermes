// What a subagent row says, worked out from what Hermes sent and nothing else (no model call): a short title for its
// task, its current step in plain words ("Reading bridge code") with the raw step kept for the opened row, how the
// fan-out is coming along (one segment per subagent), and whether a subagent still out has gone quiet.
import type { Fanout, SubagentRow } from "../../state/store";
import { subagentEnded } from "../../state/store";
import { t, type Key } from "../../i18n";

/** A subagent still out with no event for this long reads as quiet: still, dimmed, "no news for 3m". Hermes itself
 *  gives up on a child only after 450 s idle (1200 s inside one tool), so quiet is a sign, never an end. */
export const QUIET_MS = 180_000;

const HANGUL = /[\u3131-\u318e\uac00-\ud7a3]/;

/** The first words of a text, cut at a word near `n` characters. */
export function fewWords(goal: string, n = 60): string {
  const s = goal.replace(/\s+/g, " ").trim();
  if (s.length <= n) return s;
  const cut = s.slice(0, n);
  const sp = cut.lastIndexOf(" ");
  return `${trimTail(sp > n * 0.6 ? cut.slice(0, sp) : cut)}…`;
}

/** A cut clause ends on its noun: no trailing punctuation, no Korean particle left hanging ("결함 5건을" → "결함 5건"). */
function trimTail(s: string): string {
  let out = s.replace(/[\s,.;:·—–-]+$/, "");
  const m = /(.*[\u3131-\u318e\uac00-\ud7a30-9])(?:을|를|와|과|에서|으로)$/.exec(out);
  if (m && m[1].length >= 4) out = m[1];
  return out;
}

/** A short title for a subagent's task, from its goal: the asides in brackets and the sentences after the first
 *  dropped, a leading reference set apart ("PR #3357 · …"), and a long first sentence cut at its first clause.
 *  The whole goal stays one click away (the opened row). */
export function shortTitle(goal: string, max?: number): string {
  let s = goal.replace(/\s+/g, " ").trim();
  s = s.replace(/\*\*|`/g, "").replace(/^(?:context|goal|task|목표|작업|과제)\s*[:：]\s*/i, "");
  s = s.replace(/\s*[(（][^()（）]{1,120}[)）]/g, "");
  const first = /^(.+?[.!?。])(?:\s|$)/.exec(s);
  if (first && first[1].length >= 8) s = first[1];
  s = s.replace(/[.!?。]+$/, "");
  const ref = /^((?:PR|issue|이슈)\s*#\d+|#\d+)\s*(?:에서|의|:|-|—)?\s+/i.exec(s);
  if (ref && ref[0].length < s.length) s = `${ref[1]} · ${s.slice(ref[0].length)}`;
  const n = max ?? (HANGUL.test(s) ? 34 : 60);
  if (s.length > n) {
    const c = s.search(/[,，;；]\s/);
    if (c >= 10 && c <= n) return trimTail(s.slice(0, c));
    // Korean: end at the first joined clause that leaves a title of its own: a count joined to the next one ("결함
    // 4건과 …") or a verb's "하고/하며"; a bare 과/와/고 can end a noun ("결과", "참고"), so it never cuts there
    if (HANGUL.test(s)) {
      const re = /(?:[0-9][건개곳번줄](?=[과와]\s)|하(?=[고며]\s))/g;
      for (let m = re.exec(s); m; m = re.exec(s)) {
        const end = m.index + (m[0].startsWith("하") ? 0 : 2);
        if (end >= 12 && end <= n) return trimTail(s.slice(0, end));
      }
    }
  }
  return fewWords(s, n);
}

/** A step in plain words: an i18n key and what it is about. */
export type Doing = { key: Key; x?: string };

// file names too generic to say what a file is about
const GENERIC = new Set(["omher", "omh", "src", "index", "main", "app", "lib", "mod", "slot", "util", "utils", "spec", "test", "tests"]);
const CODE = /\.(?:py|tsx?|jsx?|mjs|cjs|rs|go|rb|java|kt|swift|c|cc|cpp|h|hpp|css|scss|html|sh)$/i;
const DOC = /\.(?:md|mdx|txt|rst)$/i;
const CONF = /\.(?:json|ya?ml|toml|ini|lock|env)$/i;

/** What a file is, in words: "e2e test", "test", "bridge code", "README doc", "config". */
function thing(path: string): string {
  const p = path.replace(/[:#]L?\d.*$/, "");
  const base = p.split("/").pop() ?? p;
  if (/(^|\/)e2e\//.test(p) || /\.spec\.[a-z]+$/i.test(base)) return t("sub.thing.e2e");
  if (/(^|\/)tests?\//.test(p) || /(^test_|\.test\.[a-z]+$|_test\.[a-z]+$)/i.test(base)) return t("sub.thing.test");
  const stem = base.replace(/(\.[A-Za-z0-9]{1,5})+$/, "");
  const words = stem.split(/[_\-.]+/).filter((w) => w.length > 1 && !GENERIC.has(w.toLowerCase()));
  const name = words.at(-1) ?? stem;
  if (CODE.test(base)) return t("sub.thing.code", { x: name });
  if (DOC.test(base)) return t("sub.thing.doc", { x: name });
  if (CONF.test(base)) return t("sub.thing.config", { x: name });
  return base;
}

const PATH = /(?:^|[\s'"=])((?:[\w@~.-]+\/)*[\w@~-][\w@~.-]*\.[A-Za-z][A-Za-z0-9]{0,4})(?=$|[\s'":,)]| L\d)/;
const isTestFile = (x: string) => x === t("sub.thing.e2e") || x === t("sub.thing.test");

/** A shell command in words, from its first program (after any `cd … &&`). */
function command(raw: string): Doing {
  const line = raw.replace(/^\s*(?:cd\s+\S+\s*(?:&&|;)\s*)+/, "").trim();
  const words = line.split(/\s+/);
  const prog = (words[0] ?? "").replace(/^.*\//, "").toLowerCase();
  const path = PATH.exec(line)?.[1];
  if (["cat", "head", "tail", "less", "sed", "bat", "nl", "wc", "awk"].includes(prog)) {
    if (!path) return { key: "sub.do.readAny" };
    const x = thing(path);
    return { key: isTestFile(x) ? "sub.do.check" : "sub.do.read", x };
  }
  if (["grep", "rg", "ag", "find", "fd", "git-grep"].includes(prog)) return { key: "sub.do.searchAny" };
  if (["ls", "tree", "pwd", "du"].includes(prog)) return { key: "sub.do.look" };
  if (prog === "git") return { key: /\bpush\b/.test(line) ? "sub.do.push" : /\b(commit|merge|rebase|cherry-pick)\b/.test(line) ? "sub.do.commit" : "sub.do.git" };
  if (prog === "gh") return { key: "sub.do.gh" };
  if (/\b(playwright|e2e)\b/.test(line)) return { key: "sub.do.e2e" };
  if (/\b(test|tests|vitest|pytest|unittest|jest|mocha)\b/.test(line)) return { key: "sub.do.test" };
  if (/\b(typecheck|tsc|build|compile|lint|clippy)\b/.test(line)) return { key: "sub.do.build" };
  if (/\b(install|sync|add)\b/.test(line) && /^(pnpm|npm|yarn|uv|pip|pip3|cargo|brew)$/.test(prog)) return { key: "sub.do.install" };
  if (["curl", "wget", "http"].includes(prog)) return { key: "sub.do.webRead" };
  return { key: "sub.do.run" };
}

const looksLikeCommand = (s: string) => /^\s*(?:cd\s+\S+\s*&&\s*)?(?:cat|head|tail|less|sed|grep|rg|find|ls|git|gh|pnpm|npm|npx|yarn|uv|python3?|pytest|cargo|go|make|node|bash|sh|curl)\b/.test(s);

/** A subagent's current step in plain words, from its tool and Hermes' preview of the call; null when it cannot be
 *  said better than the preview itself (which the row then shows as code). */
export function doing(tool: string | undefined, step: string | undefined): Doing | null {
  const s = (step ?? "").trim();
  const tl = (tool ?? "").toLowerCase();
  if (tl === "read_file" || tl === "file_read") {
    const p = PATH.exec(` ${s}`)?.[1];
    if (!p) return { key: "sub.do.readAny" };
    const x = thing(p);
    return { key: isTestFile(x) ? "sub.do.check" : "sub.do.read", x };
  }
  if (tl === "patch" || tl === "write_file" || tl === "edit_file" || tl === "lsp_rename") {
    const p = PATH.exec(` ${s}`)?.[1];
    return p ? { key: "sub.do.edit", x: thing(p) } : { key: "sub.do.editAny" };
  }
  if (tl === "search_files" || tl === "grep") return { key: "sub.do.searchAny" };
  if (tl === "web_search") return { key: "sub.do.web" };
  if (tl === "web_extract" || tl === "fetch") return { key: "sub.do.webRead" };
  if (tl.startsWith("browser")) return { key: "sub.do.browser" };
  if (tl === "skill_view" || tl === "skill_use" || tl === "skills_list") return { key: "sub.do.skill" };
  if (tl === "delegate_task") return { key: "sub.do.delegate" };
  if (tl === "execute_code") return { key: "sub.do.code" };
  if (tl === "terminal" || tl === "bash" || tl === "shell") return s ? command(s) : { key: "sub.do.run" };
  if (!tl && s && looksLikeCommand(s)) return command(s);
  return null;
}

/** The words of a Doing. */
export const doingText = (d: Doing) => t(d.key, d.x !== undefined ? { x: d.x } : undefined);

/** When a subagent was last heard from (any event of its own), in ms. */
export const lastHeard = (s: SubagentRow) => s.lastAt ?? s.endedAt ?? s.startedAt;

/** A subagent still out, not waiting on the person, that nothing was heard from for QUIET_MS while the chat is live. */
export const isQuiet = (s: SubagentRow, now: number, live: boolean, waiting: boolean) =>
  live && !waiting && !subagentEnded(s) && now - lastHeard(s) >= QUIET_MS;

export type Seg = "done" | "failed" | "cancelled" | "running" | "waiting" | "quiet" | "queued" | "stopped";

/** One segment per subagent, in their order, and the share that has ended: the card's progress bar. A subagent the
 *  card has not heard of yet (fewer rows than Hermes said it started) counts as queued. */
export function progress(subs: SubagentRow[], total: number, waiting: Set<string>, now: number, live: boolean): { segs: Seg[]; done: number; frac: number } {
  const segs: Seg[] = subs.map((s) => {
    if (s.state === "done" || s.state === "failed" || s.state === "cancelled") return s.state;
    if (!live) return "stopped";
    if (waiting.has(s.id)) return "waiting";
    if (isQuiet(s, now, live, false)) return "quiet";
    return s.state === "queued" ? "queued" : "running";
  });
  while (segs.length < total) segs.push("queued");
  const done = subs.filter(subagentEnded).length;
  return { segs, done, frac: total > 0 ? done / total : 0 };
}

/** Keep a healthy group of children together. A blocker, quiet child or
 *  unfinished background run must be visible without opening anything. */
export function compactAgents(fans: Fanout[], live: boolean, now: number) {
  const subs = fans.flatMap((fan) => fan.subs);
  if (subs.length < 2 || subs.some((s) => s.state === "failed" || s.state === "cancelled" || isQuiet(s, now, live, false))) return null;
  const running = fans.some((fan) => fan.count > fan.subs.length || fan.subs.some((s) => !subagentEnded(s)));
  if (running && !live) return null;
  return { subs, running };
}
