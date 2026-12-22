// Agent-specific `/` slash commands, `$` skills catalog, `/resume` earlier-sessions picker helpers,
// and TermChat command delivery outcome classification (BOUNDARY rule 97).
import { t, type Key } from "../i18n";
import { isUuid } from "./fgResume";
import type { AgentCommand } from "../chat/parts/commands";
import type { SessionRec } from "./agents";
import type { DeliverState } from "./termDeliver";

export type CommandOutcomeKind = "accepted" | "result-observed" | "terminal-required";

export interface CommandOutcome {
  id: number;
  command: string;
  kind: CommandOutcomeKind;
  detail?: string;
  at: number;
}

export interface EarlierSessionOption {
  id: string;
  title: string;
  agent: string;
  cwd: string;
  agentSession?: string;
  startedAt: number;
  current: boolean;
  action: "open" | "resume";
  binding: SessionRec["termDraft"];
}

/** Commands known to open an interactive TUI menu or picker in the raw terminal. */
const INTERACTIVE_SLASH_COMMANDS = new Set([
  "resume",
  "model",
  "models",
  "effort",
  "reasoning",
  "permissions",
  "config",
  "login",
  "mcp",
  "theme",
  "vim",
  "agents",
  "memory",
  "hooks",
]);

type CatalogEntry = Omit<AgentCommand, "description" | "hint"> & { description: Key; hint: Key | "" };

const SHARED_COMMANDS: readonly CatalogEntry[] = [
  { name: "resume", description: "termCmd.shared.resume", hint: "termHint.session", kind: "command", prefix: "/" },
  { name: "btw", description: "termCmd.shared.btw", hint: "termHint.question", kind: "command", prefix: "/" },
  { name: "help", description: "termCmd.shared.help", hint: "", kind: "command", prefix: "/" },
  { name: "clear", description: "termCmd.shared.clear", hint: "", kind: "command", prefix: "/" },
  { name: "compact", description: "termCmd.shared.compact", hint: "termHint.focus", kind: "command", prefix: "/" },
  { name: "status", description: "termCmd.shared.status", hint: "", kind: "command", prefix: "/" },
  { name: "model", description: "termCmd.shared.model", hint: "termHint.name", kind: "command", prefix: "/" },
  { name: "diff", description: "termCmd.shared.diff", hint: "", kind: "command", prefix: "/" },
];

const AGENT_SPECIFIC: Record<string, readonly CatalogEntry[]> = {
  claude: [
    { name: "cost", description: "termCmd.claude.cost", hint: "", kind: "command", prefix: "/" },
    { name: "context", description: "termCmd.claude.context", hint: "", kind: "command", prefix: "/" },
    { name: "review", description: "termCmd.claude.review", hint: "termHint.pr", kind: "command", prefix: "/" },
    { name: "permissions", description: "termCmd.claude.permissions", hint: "", kind: "command", prefix: "/" },
    { name: "mcp", description: "termCmd.claude.mcp", hint: "", kind: "command", prefix: "/" },
    { name: "plan", description: "termCmd.claude.plan", hint: "termHint.goal", kind: "skill", prefix: "$" },
    { name: "review-pr", description: "termCmd.claude.review-pr", hint: "", kind: "skill", prefix: "$" },
  ],
  codex: [
    { name: "review", description: "termCmd.codex.review", hint: "termHint.base", kind: "command", prefix: "/" },
    { name: "approvals", description: "termCmd.codex.approvals", hint: "", kind: "command", prefix: "/" },
    { name: "new", description: "termCmd.codex.new", hint: "", kind: "command", prefix: "/" },
    { name: "plan", description: "termCmd.codex.plan", hint: "termHint.goal", kind: "skill", prefix: "$" },
    { name: "fix-tests", description: "termCmd.codex.fix-tests", hint: "", kind: "skill", prefix: "$" },
  ],
  agy: [
    { name: "plan", description: "termCmd.agy.plan", hint: "termHint.goal", kind: "command", prefix: "/" },
    { name: "goal", description: "termCmd.agy.goal", hint: "termHint.goal", kind: "command", prefix: "/" },
    { name: "teamwork", description: "termCmd.agy.teamwork", hint: "termHint.task", kind: "command", prefix: "/" },
    { name: "boost", description: "termCmd.agy.boost", hint: "termHint.topic", kind: "command", prefix: "/" },
    { name: "architect", description: "termCmd.agy.architect", hint: "termHint.area", kind: "skill", prefix: "$" },
    { name: "interrogate", description: "termCmd.agy.interrogate", hint: "", kind: "skill", prefix: "$" },
  ],
  gemini: [
    { name: "memory", description: "termCmd.gemini.memory", hint: "", kind: "command", prefix: "/" },
    { name: "tools", description: "termCmd.gemini.tools", hint: "", kind: "command", prefix: "/" },
    { name: "plan", description: "termCmd.gemini.plan", hint: "termHint.goal", kind: "skill", prefix: "$" },
  ],
  omh: [
    { name: "usage", description: "termCmd.omh.usage", hint: "", kind: "command", prefix: "/" },
    { name: "skills", description: "termCmd.omh.skills", hint: "", kind: "command", prefix: "/" },
    { name: "plan", description: "termCmd.omh.plan", hint: "termHint.goal", kind: "skill", prefix: "$" },
    { name: "handoff", description: "termCmd.omh.handoff", hint: "", kind: "skill", prefix: "$" },
  ],
  omo: [
    { name: "new", description: "termCmd.omo.new", hint: "", kind: "command", prefix: "/" },
    { name: "agents", description: "termCmd.omo.agents", hint: "", kind: "command", prefix: "/" },
    { name: "plan", description: "termCmd.omo.plan", hint: "termHint.goal", kind: "skill", prefix: "$" },
  ],
};

/** Returns deduplicated `/` slash commands and `$` skills tailored to a terminal agent id. */
export function termSlashCatalog(agent: string): AgentCommand[] {
  const key = agent.toLowerCase();
  const specific = Object.hasOwn(AGENT_SPECIFIC, key) ? AGENT_SPECIFIC[key] : [];
  const merged = [...SHARED_COMMANDS, ...specific];
  const seen = new Set<string>();
  const out: AgentCommand[] = [];
  for (const cmd of merged) {
    const k = `${cmd.prefix}${cmd.name}`;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ ...cmd, description: t(cmd.description), hint: cmd.hint ? t(cmd.hint) : "" });
  }
  return out;
}

/** Extracts the leading slash command token (without `/`) if the text starts with `/`. */
export function leadingSlashName(text: string): string | null {
  const m = /^\/([A-Za-z][\w:-]*)(?:\s|$)/.exec(text.trim());
  return m ? m[1].toLowerCase() : null;
}

/** True when a command is `/resume` (with no explicit id argument) so TermChat opens the Earlier Sessions picker. */
export function isResumePickerCommand(text: string): boolean {
  return /^\/resume\s*$/i.test(text.trim());
}

/** True when a command typically opens an interactive TUI menu requiring Terminal Peek on phones.
 *  When a direct argument is supplied (e.g. `/model opus`, `/effort high`), most CLIs apply it directly without a menu. */
export function commandNeedsTerminal(text: string): boolean {
  const trimmed = text.trim();
  const name = leadingSlashName(trimmed);
  if (!name || !INTERACTIVE_SLASH_COMMANDS.has(name)) return false;
  if ((name === "model" || name === "models" || name === "effort" || name === "reasoning") && /\s+\S/.test(trimmed)) {
    return false;
  }
  return true;
}

/** Classifies a delivery result for a TermChat slash command into an explicit user-visible outcome chip. */
export function classifyCommandOutcome(commandText: string, state: DeliverState): CommandOutcomeKind {
  if (state.phase === "waiting" && (state.hold === "dialog" || state.hold === "nobox" || state.hold === "front")) {
    return "terminal-required";
  }
  if (state.phase === "done" && state.outcome === "pasted") {
    return "terminal-required";
  }
  if (state.phase === "done" && state.outcome === "typed") {
    return commandNeedsTerminal(commandText) ? "terminal-required" : "accepted";
  }
  return "terminal-required";
}

/** Builds the Earlier Sessions list for `/resume`, prioritizing same-workspace and same-agent sessions. */
export function earlierSessionsFor(
  list: readonly SessionRec[],
  current: Pick<SessionRec, "id" | "agent" | "cwd" | "account" | "on" | "remote" | "fgAgent">,
  labelOf: (r: SessionRec) => string,
): EarlierSessionOption[] {
  if (current.on || current.remote) return [];
  const filtered = list.filter(r =>
    r.status !== "draft" && !r.on && !r.remote && r.open !== "chat" &&
    r.agent === current.agent && r.fgAgent === current.fgAgent &&
    (r.account || "default") === (current.account || "default"),
  );
  const sorted = [...filtered].sort((a, b) => {
    if (a.id === current.id) return -1;
    if (b.id === current.id) return 1;
    const sameCwdA = a.cwd === current.cwd ? 1 : 0;
    const sameCwdB = b.cwd === current.cwd ? 1 : 0;
    if (sameCwdA !== sameCwdB) return sameCwdB - sameCwdA;
    return b.startedAt - a.startedAt;
  });
  return sorted.slice(0, 12).map((r) => ({
    id: r.id,
    title: labelOf(r),
    agent: r.agent,
    cwd: r.cwd,
    agentSession: r.agentSession,
    startedAt: r.startedAt,
    current: r.id === current.id,
    binding: r.termDraft,
    // Existing terminals open in place. Only resume a stopped conversation in the same project.
    action: r.id !== current.id && r.status === "exited" && r.cwd === current.cwd &&
      (r.agent === "claude" || r.agent === "codex") && isUuid(r.agentSession) ? "resume" : "open",
  }));
}

/** Builds the safe resume command string for an agent when picking an earlier session. */
export function resumeCommandFor(option: EarlierSessionOption): string {
  return option.agentSession && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(option.agentSession)
    ? `/resume ${option.agentSession}` : "/resume";
}

export interface TermModelPreset {
  id: string;
  label: string;
  detail?: string;
}

const titleWord = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();

export function effortName(level: string): string {
  if (level === "xhigh") return "Extra high";
  return titleWord(level);
}

export function prettyModelName(modelId: string, label = "", surface: "picker" | "toolbar" = "picker"): string {
  const compact = surface === "toolbar";
  const raw = modelId.trim().split("/").pop() ?? "";
  const base = raw.replace(/:(?:none|low|medium|high|xhigh|max|persistent)$/i, "");
  const claude = /^claude-(opus|sonnet|haiku|fable|mythos)-(\d+)(?:[-.](\d+))?(?:-(low|medium|high|xhigh|max))?$/i.exec(base);
  if (claude) {
    const [, family, major, minor, level] = claude;
    const name = `${titleWord(family)} ${major}${minor ? `.${minor}` : ""}`;
    return compact ? name : `Claude ${name}${level ? ` (${effortName(level)})` : ""}`;
  }
  const gpt = /^gpt-(\d+(?:\.\d+)?)-([a-z]+)$/i.exec(base);
  if (gpt) {
    const name = `${gpt[1]} ${titleWord(gpt[2])}`;
    return compact ? name : `GPT-${name}`;
  }
  const gemini = /^gemini-(\d+(?:\.\d+)?)-([a-z]+)(?:-(low|medium|high|xhigh|max))?$/i.exec(base);
  if (gemini) {
    const name = `${gemini[1]} ${titleWord(gemini[2])}`;
    return compact ? name : `Gemini ${name}${gemini[3] ? ` (${effortName(gemini[3])})` : ""}`;
  }
  const fallback = label.trim() || raw;
  return compact ? fallback.replace(/^(?:Claude |GPT-|Gemini )(?=\w+ \d|\d+\.\d+ )/i, "") : fallback;
}

const AGENT_MODEL_PRESETS: Record<string, readonly TermModelPreset[]> = {
  claude: [
    { id: "opus", label: "Claude Opus (최신)" },
    { id: "sonnet", label: "Claude Sonnet (최신)" },
    { id: "fable", label: "Claude Fable (최신)" },
  ],
  codex: [
    { id: "gpt-6.3-astra", label: "GPT-6.3 Astra" },
  ],
  agy: [
    { id: "gemini-pro-orchestrator-neon", label: "Orchestrator (Neon)" },
    { id: "gemini-4-neon-high", label: "Gemini 4 Neon (High)" },
    { id: "gemini-4-carbon-high", label: "Gemini 4 Carbon (High)" },
    { id: "gemini-4-hydrogen-high", label: "Gemini 4 Hydrogen (High)" },
    { id: "claude-opus-5-5-high", label: "Claude Opus 5.5 (High)" },
  ],
  gemini: [
    { id: "gemini-4-neon", label: "Gemini 4 Neon" },
    { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen" },
    { id: "gemini-4-carbon", label: "Gemini 4 Carbon" },
  ],
  omh: [
    { id: "claude-opus-5-5", label: "Claude Opus 5.5" },
    { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5" },
    { id: "gemini-4-neon", label: "Gemini 4 Neon" },
    { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen" },
  ],
  omo: [
    { id: "claude-opus-5-5", label: "Claude Opus 5.5" },
    { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5" },
  ],
  opencode: [
    { id: "anthropic/claude-opus-5-5", label: "Claude Opus 5.5" },
    { id: "anthropic/claude-sonnet-5-5", label: "Claude Sonnet 5.5" },
  ],
  qwen: [
    { id: "qwen3-coder", label: "Qwen3 Coder" },
    { id: "qwen-max", label: "Qwen Max" },
  ],
  kimi: [{ id: "kimi-k2", label: "Kimi K2" }],
  dsh: [{ id: "deepseek-reasoner", label: "DeepSeek R1" }],
};

const EFFORT_LEVELS_BY_AGENT: Record<string, readonly string[]> = {
  claude: ["low", "medium", "high", "xhigh", "max"],
  codex: ["low", "medium", "high", "xhigh"],
  agy: ["none", "low", "medium", "high", "xhigh", "max"],
  omh: ["none", "low", "medium", "high", "xhigh", "max"],
  omo: ["low", "medium", "high", "max"],
  gemini: ["low", "medium", "high"],
  opencode: ["low", "medium", "high"],
  pi: ["low", "medium", "high"],
  omp: ["low", "medium", "high"],
  qwen: ["low", "medium", "high"],
  kimi: ["low", "medium", "high"],
  cline: ["low", "medium", "high"],
  dsh: ["low", "medium", "high"],
};

/** Returns canonical model quick-switch presets for an allow-listed coding agent (fallback when bridge catalog is unavailable). */
export function termModelPresets(agent: string): readonly TermModelPreset[] {
  return AGENT_MODEL_PRESETS[agent.toLowerCase()] ?? [{ id: "default", label: "default" }];
}

/** Returns canonical reasoning effort levels for an allow-listed coding agent. */
export function termEffortPresets(agent: string): readonly string[] {
  return EFFORT_LEVELS_BY_AGENT[agent.toLowerCase()] ?? ["low", "medium", "high"];
}

/** Canonical slash command sent via `getTermShare().send` to switch model without touching raw PTY directly. */
export function modelSwitchCommand(_agent: string, modelId: string): string {
  const safe = commandArgument(modelId);
  return safe ? `/model ${safe}` : "/model";
}

/** Canonical slash command sent via `getTermShare().send` to switch reasoning effort. */
export function effortSwitchCommand(agent: string, level: string): string {
  const safe = commandArgument(level);
  const cmd = agent.toLowerCase() === "omh" ? "/reasoning" : "/effort";
  return safe ? `${cmd} ${safe}` : cmd;
}

function commandArgument(value: string) {
  return /[\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(value) ? "" : value.trim();
}
