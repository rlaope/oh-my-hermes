// Report a problem (BOUNDARY rule 65): the address of the repository's new-issue page with the body filled in. omher
// sends nothing itself: the page builds the address here, shows the person the exact body first (ReportDialog.tsx),
// and only on Open in browser hands it to the same opener a link chip uses (rule 22).
//
// What the body may hold is decided here, by construction: every line is a fixed English string with one value in it,
// and each value is read from one named field and checked against a narrow shape (a version is digits and dots, a
// system name one of three words, an architecture one of Rust's architecture names, a CLI one of omher's allow-listed program
// ids). Anything else, whatever field it sits in, cannot reach the body: no path, folder or user name, host name,
// account, bot name, terminal text or log line. report.test.ts feeds a source full of private-looking values and
// checks that none comes out.
//
// The address is kept under REPORT_URL_MAX characters (GitHub refuses very long ones): whole lines are left out to fit,
// the oldest input-trace lines first, and the body says how many trace lines went; the address is never cut inside a line or an escape.
import type { Lang } from "../i18n";

/** The repository's new-issue page. */
export const ISSUE_URL = "https://github.com/rlaope/oh-my-hermes/issues/new";
/** The label every report carries. */
export const ISSUE_LABEL = "omher";
/** The title the page opens with; the person writes the rest there. */
export const ISSUE_TITLE = "omher: ";
/** The longest address omher builds (GitHub answers 414 a little above 8 KB). */
export const REPORT_URL_MAX = 8000;

/** The ids of the CLIs omher can find (sessions/agents.ts AGENTS and the shell's fixed ACP list); nothing else is
 *  named, so a custom agent's own name never is. */
export const REPORT_CLIS = ["claude", "codex", "omo", "dsh", "omh", "pi", "omp", "grok", "opencode", "gemini", "qwen", "kimi", "copilot", "cline", "agy"] as const;

const SYSTEMS = ["macOS", "Windows", "Linux"] as const;
const LANG_CODES: readonly Lang[] = ["en", "ko", "ja", "zh"];

/** What the page knows when the dialog opens. Only the fields named here are read, and each only through its check. */
export type ReportSource = {
  /** omher's own version (Tauri's app version). */
  version?: unknown;
  /** From the desktop shell (`report_system`): the system's name, its version and the CPU architecture. */
  system?: { os?: unknown; version?: unknown; arch?: unknown } | null;
  lang?: unknown;
  /** Server mode (rule 47): `local` or `remote`; the server's address is never read. */
  mode?: unknown;
  /** Hermes' version, from the bridge's hello. */
  hermesVersion?: unknown;
  /** The agents the shell looked for: the found ones (a path) are named by their id when it is on the list. */
  agents?: readonly { id?: unknown; path?: unknown; acp?: { custom?: unknown } | null }[] | null;
};

/** One line the person can untick. `trace`: the input-trace block (unticked unless the person ticks it). */
export type ReportLineId = "version" | "system" | "lang" | "mode" | "clis" | "trace";
export type ReportLine = { id: ReportLineId; text: string };

/** A version's numbers only (`1.2.4`, `15.6`, `6.8.0`): anything after them (a local kernel name, a build tag) is
 *  left out, since it can carry a name. Null when it does not start with a number. */
export function versionNumbers(v: unknown): string | null {
  if (typeof v !== "string") return null;
  const m = /^v?(\d{1,6}(?:\.\d{1,6}){0,3})(?!\d)/.exec(v.trim());
  return m ? m[1]! : null;
}

/** Rust's names for the CPU architectures omher is built for, and a few more (`std::env::consts::ARCH`). */
const ARCHES = ["x86_64", "aarch64", "x86", "arm", "riscv64", "loongarch64", "powerpc64", "s390x"] as const;
const archOf = (v: unknown): string | null => ARCHES.find((a) => a === v) ?? null;

/** The environment lines, each only when its value passed its check. */
export function reportLines(src: ReportSource): ReportLine[] {
  const out: ReportLine[] = [];
  const version = versionNumbers(src.version);
  if (version) out.push({ id: "version", text: `omher ${version}` });
  const os = SYSTEMS.find((s) => s === src.system?.os);
  if (os) {
    const v = versionNumbers(src.system?.version);
    const arch = archOf(src.system?.arch);
    out.push({ id: "system", text: `${os}${v ? ` ${v}` : ""}${arch ? ` (${arch})` : ""}` });
  }
  const lang = LANG_CODES.find((l) => l === src.lang);
  if (lang) out.push({ id: "lang", text: `Display language: ${lang}` });
  if (src.mode === "local" || src.mode === "remote") out.push({ id: "mode", text: `Runs: ${src.mode === "remote" ? "on a server" : "on this computer"}` });
  const found = new Set<string>();
  for (const a of src.agents ?? []) {
    if (!a || typeof a.path !== "string" || !a.path || a.acp?.custom) continue;
    const id = REPORT_CLIS.find((c) => c === a.id);
    if (id) found.add(id);
  }
  const hermes = versionNumbers(src.hermesVersion);
  const clis = [...(hermes ? [`hermes ${hermes}`] : []), ...REPORT_CLIS.filter((c) => found.has(c))];
  if (clis.length) out.push({ id: "clis", text: `CLIs found: ${clis.join(", ")}` });
  return out;
}

const HEAD = ["**What happened:**", "", ""];
const ENV_HEAD = "**Environment** (filled in by omher; you saw and chose these lines before it opened):";

/** The address for a body. */
export function reportUrl(body: string): string {
  return `${ISSUE_URL}?title=${encodeURIComponent(ISSUE_TITLE)}&body=${encodeURIComponent(body)}&labels=${ISSUE_LABEL}`;
}

/** The body from the ticked environment lines and, when ticked, the trace's lines (oldest first), cut to fit
 *  `max`: the oldest trace lines go first, then lines from the end; the body says how many trace lines were left out. */
export function reportBody(lines: readonly ReportLine[], ticked: ReadonlySet<ReportLineId>, trace: readonly string[] = [], max = REPORT_URL_MAX): string {
  const env = lines.filter((l) => l.id !== "trace" && ticked.has(l.id)).map((l) => `- ${l.text}`);
  const withTrace = ticked.has("trace") && trace.length > 0;
  const build = (keep: readonly string[], cut: number, envKeep = env.length) => {
    // no environment line ticked: no heading over nothing
    const parts = [...HEAD, ...(envKeep ? [ENV_HEAD, ...env.slice(0, envKeep)] : [])];
    if (withTrace) {
      parts.push("", "**Input trace** (time, row, program, who wrote, bytes, kind of bytes; a run of typed keys is one line with its count; never what was typed):");
      if (cut) parts.push(`(older lines left out to fit the address: ${cut})`);
      parts.push("```", ...keep, "```");
    }
    return parts.join("\n");
  };
  const fits = (body: string) => reportUrl(body).length <= max;
  if (!withTrace) {
    for (let n = env.length; n >= 0; n--) if (fits(build([], 0, n))) return build([], 0, n);
    return "";
  }
  // the fewest trace lines left out that fit: search over how many of the oldest go
  let lo = 0;
  let hi = trace.length;
  if (fits(build(trace, 0))) return build(trace, 0);
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (fits(build(trace.slice(mid), mid))) hi = mid;
    else lo = mid + 1;
  }
  const body = build(trace.slice(lo), lo);
  if (fits(body)) return body;
  // not even the environment fits with the trace's heading (only with an absurdly small cap): no trace
  return reportBody(lines, new Set([...ticked].filter((t) => t !== "trace")), [], max);
}
