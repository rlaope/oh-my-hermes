// The official ACP registry as Settings › Agents and the + menu show it (BOUNDARY rule 94). The bridge reads and
// checks the registry; this module only decides what a row says: whether omher already offers the agent (its own
// built-in row and mark win), whether the person added it, whether its program is on the search path, the install
// line to copy (never run by omher), and the Add agent form it fills. Adding goes through the same form and confirm
// card as any agent of the person's own (rule 11): the shell checks it and runs it with exactly its stored arguments.
import type { AcpRegistryAgent } from "../lib/protocol";
import type { CustomForm } from "./custom";

/** Registry ids that are an agent omher already offers, to that agent's omher id. These keep their own rows and
 *  marks; the registry's icon is never drawn for them. */
export const REGISTRY_BUILTIN: Readonly<Record<string, string>> = {
  "claude-acp": "claude",
  "codex-acp": "codex",
  gemini: "gemini",
  "qwen-code": "qwen",
  "kimi-code": "kimi",
  "github-copilot-cli": "copilot",
  cline: "cline",
  "antigravity-acp": "agy",
  opencode: "opencode",
  "opencode-v2": "opencode",
  "pi-acp": "pi",
};

/** What the person's computer is, as the registry names platforms. */
export type Platform = "darwin" | "linux" | "windows";

export function platformOf(ua: string = typeof navigator === "undefined" ? "" : navigator.userAgent): Platform {
  return /Windows/i.test(ua) ? "windows" : /Mac OS X|Macintosh/i.test(ua) ? "darwin" : "linux";
}

/** The package's command name: `@scope/name@1.2.3` -> `name`, `name==1.0` -> `name`. The bin an npm package installs
 *  can be named otherwise (`@google/gemini-cli` installs `gemini`); the form lets the person correct it. */
export function packageProgram(pkg: string): string {
  const bare = pkg.startsWith("@") ? pkg.slice(pkg.indexOf("/") + 1) : pkg;
  return bare.split(/[@=<>~]/)[0] ?? "";
}

/** How omher would start the agent once it is installed: the program and its ACP arguments, from this platform's
 *  binary when there is one, else from its npm or PyPI package. `install`: the line the person runs themselves ("" for
 *  a binary, which comes as an archive: `archive` is its link). */
export interface RegistryLaunch {
  program: string;
  args: string[];
  install: string;
  archive: string;
}

export function launchOf(a: AcpRegistryAgent, platform: Platform = platformOf()): RegistryLaunch | null {
  const d = a.distribution ?? {};
  const bin = Object.entries(d.binary ?? {}).find(([p]) => p.startsWith(platform))?.[1] ?? null;
  if (d.npx) return { program: bin?.program ?? packageProgram(d.npx.package), args: bin?.args ?? d.npx.args, install: `npm install -g ${d.npx.package}`, archive: "" };
  if (d.uvx) return { program: packageProgram(d.uvx.package), args: d.uvx.args, install: `uv tool install ${d.uvx.package}`, archive: "" };
  if (bin) return { program: bin.program, args: bin.args, install: "", archive: bin.archive };
  return null;
}

/** Programs the shell refuses as a person's own agent (custom_agents.rs `check`: OpenCode is built in, Kilo Code is
 *  not offered), so their rows offer no Add. */
const REFUSED_PROGRAMS = new Set(["kilo", "kilocode", "opencode"]);

/** A row's state: offered by omher itself, not offered at all, already added by the person, its program found, or
 *  neither. */
export type RowState = "builtin" | "refused" | "added" | "installed" | "available";

export interface RegistryRow {
  agent: AcpRegistryAgent;
  state: RowState;
  /** the omher agent id for a `builtin` row (its own mark is drawn), else null (the registry icon is drawn) */
  builtin: string | null;
  launch: RegistryLaunch | null;
}

/** Each agent's row. `added`: the programs of the person's own agents; `found`: program -> on the search path now. */
export function registryRows(
  agents: readonly AcpRegistryAgent[],
  added: readonly string[],
  found: Readonly<Record<string, boolean>>,
  platform: Platform = platformOf(),
): RegistryRow[] {
  return agents.map((agent) => {
    const builtin = REGISTRY_BUILTIN[agent.id] ?? null;
    const launch = launchOf(agent, platform);
    const refused = !builtin && (REFUSED_PROGRAMS.has(agent.id) || (!!launch && REFUSED_PROGRAMS.has(launch.program.toLowerCase())));
    const state: RowState = builtin
      ? "builtin"
      : refused
        ? "refused"
        : launch && added.includes(launch.program)
          ? "added"
          : launch && found[launch.program]
            ? "installed"
            : "available";
    return { agent, state, builtin, launch };
  });
}

/** Search by name, id and description (every word must match); a name or id that starts with the first word comes
 *  first, otherwise the registry's order stays. */
export function searchRegistry<T extends { agent: AcpRegistryAgent }>(rows: readonly T[], query: string): T[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [...rows];
  const hit = rows.filter((r) => {
    const hay = `${r.agent.name} ${r.agent.id} ${r.agent.description}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
  const head = (r: T) => (r.agent.name.toLowerCase().startsWith(words[0]) || r.agent.id.startsWith(words[0]) ? 0 : 1);
  return hit
    .map((r, i) => [r, i] as const)
    .sort((x, y) => head(x[0]) - head(y[0]) || x[1] - y[1])
    .map(([r]) => r);
}

/** The Add agent form a registry agent fills: its name in the characters a name may hold, its program and arguments,
 *  its install line. The person reviews it, and Save opens the confirm card with the exact command. */
export function formOf(row: RegistryRow): CustomForm | null {
  if (row.state === "builtin" || row.state === "refused" || !row.launch) return null;
  const label =
    row.agent.name
      .replace(/[^\p{L}\p{N} ._+-]+/gu, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 40)
      .trim() || row.agent.id.slice(0, 40);
  return { label, program: row.launch.program, args: row.launch.args.join(" "), install: row.launch.install };
}

// ---- the + menu hands a pick to Settings › Agents ------------------------------------------------------------

/** What the + menu's registry step hands Settings › Agents: the search to open the browser with. */
export interface RegistryHandoff {
  query: string;
}

let handoff: RegistryHandoff | null = null;
const handHeard = new Set<() => void>();

export function handRegistry(h: RegistryHandoff): void {
  handoff = h;
  handHeard.forEach((f) => f());
}

/** Settings › Agents, already open, takes a hand-off as it arrives. Returns what stops listening. */
export function onRegistryHand(fn: () => void): () => void {
  handHeard.add(fn);
  return () => void handHeard.delete(fn);
}

/** The waiting hand-off, once. */
export function takeRegistry(): RegistryHandoff | null {
  const h = handoff;
  handoff = null;
  return h;
}
