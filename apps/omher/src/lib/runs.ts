// One model for every kind of agent run omher shows (dag-ulw runs now; delegate fan-outs, Claude Code
// tasks, Codex sub-runs and CLI sessions later). The Runs tab draws only this shape, so a new source is
// one adapter, never a new view. Read-only: nothing here retries, settles or cancels a run.
import { t as tr, type Key } from "../i18n";

export type RunKind = "dag" | "delegate" | "claude-task" | "codex-sub" | "session";
/** A dag run's state is OMH's `run_state` word: `paused` (the person holds it), `needs_repair` (a failure has a repair
 *  cycle left) and `stopped` (it has none) are the dag's alone. `failed` is a fan-out's or a CLI agent's, and what an
 *  older bridge says for the last two. */
export type RunState = "running" | "done" | "failed" | "cancelled" | "paused" | "needs_repair" | "stopped";
export type NodeState = "waiting" | "running" | "done" | "failed" | "blocked" | "parked" | "cancelled";

export interface RunAttempt {
  n: number;
  /** The settled outcome as the source wrote it (`accepted`, `failed`, `retry`, …), or "open" while out. */
  outcome: string;
  reason?: string;
  started?: number; // seconds since epoch
  ended?: number;
  lane?: string;
  /** The model the helper of this attempt ran on (from its delegation log). */
  model?: string;
  /** A verify node's attempt: what it read from its handoff for the run's criteria, the status words OMH kept and
   *  never the evidence text (bridge `dag_to_run`). Absent when the attempt recorded no read, and from an older bridge. */
  criteria?: AttemptCriterion[];
}

export interface RunNode {
  id: string;
  label: string;
  deps: string[];
  /** Column in the graph: the longest dependency path to this node (`layerOf`). */
  layer: number;
  state: NodeState;
  category?: string;
  model?: string;
  provider?: string;
  effort?: string;
  /** The routing category the node went out under (`omh_delegate_route` record, else the dag's category). */
  route?: string;
  /** How the router picked the model when it was not the plain choice ("chain head", "fallback from …"). */
  routeWhy?: string;
  /** For a repair node: the failed node it repairs (drawn as a link, laid out after it). */
  repairOf?: string;
  /** An accepted repair cannot stand in for this verifier’s own result. */
  requiresRecheck?: boolean;
  /** The helper's final summary or error (≤ 600 chars). */
  summary?: string;
  /** The dag's role for the node ("build", "verify", "plan"…). */
  role?: string;
  /** The agent CLI a fanout node went to (the owner in the run's `fanout-*-units.json`, e.g. "codex"). */
  executor?: string;
  /** For a node nobody has reported a model for yet: what its route resolves to now (OMH's route records). */
  planned?: { model: string; provider?: string; effort?: string };
  lane?: string;
  started?: number;
  ended?: number;
  tokens?: number;
  attempts: RunAttempt[];
  /** Handoff file name when the node wrote one (text comes from `runs.get`). */
  handoff?: string;
  /** The pull request the node opened, as its reasons, summary or handoff name it (`runs.get`); its GitHub state
   *  comes later, apart, from `runs.prs`. */
  pr?: NodePr;
  /** A running helper whose log has not moved for 10 minutes: when it last wrote (epoch seconds). Not a failure. */
  quiet?: number;
  /** A node its record still holds open (`state` is "running") while every helper of its last attempt has ended, and
   *  when the last one did: nobody works on it, and the bot has not settled it (bridge `attach_delegations`). */
  returned?: { outcome: "done" | "failed" | "cancelled"; at?: number };
}

/** A node somebody is working on now: running, and its helper has not ended. */
export const isWorking = (n: Pick<RunNode, "state" | "returned">) => n.state === "running" && !n.returned;
/** A node whose lines move in the graph: at work, in a run nobody paused. */
export const isFlowing = (run: { state?: RunState }, n: Pick<RunNode, "state" | "returned">) => run.state !== "paused" && isWorking(n);

/** A pull request's state as GitHub says it (`unknown`: no `gh`, no login, no network, or no repository). */
export type PrState = "open" | "merged" | "closed" | "draft" | "unknown";
export interface NodePr {
  number: number;
  /** `owner/repo`, when a github.com link in the run named it. */
  repo?: string;
  url?: string;
  state?: PrState;
}

export interface AgentRun {
  id: string;
  kind: RunKind;
  owner: { type: "bot" | "session"; id: string };
  /** For a CLI agent's run (`runs.cli`): which CLI, and the folder its session ran in. */
  agent?: CliAgent;
  cwd?: string;
  title: string;
  goal?: string;
  state: RunState;
  nodes: RunNode[];
  started: number;
  ended?: number;
  updated: number;
  /** A run its record still calls running, but nothing about it changed for a day (bridge `mark_stale`): not live. */
  stale?: boolean;
  /** A dag run's goal criteria (OMH `criteria`): what "done" means for it, each an id and one line, with its
   *  recorded status when the bridge sends one. */
  criteria?: RunCriterion[];
  /** OMH's count for a run with criteria ("2/3 criteria met"), as the bridge read it from the record. Absent for a run
   *  without criteria and from an older bridge; the page never counts for itself. */
  criteriaCount?: { met: number; total: number };
  /** Where the run was started (bridge `origin_of`, from its parent session in state.db). */
  origin?: RunOrigin;
}

/** The conversation a run came from: the bot's main chat, one of its threads, a bot room, an automation, a subagent,
 *  or another channel. */
/** A run origin's kind as this app knows it: an older bridge (a peer on another computer) still sends `auto`
 *  for what is now `cron`. */
export const originKind = (o: Pick<RunOrigin, "kind">): RunOrigin["kind"] =>
  (o.kind as string) === "auto" ? "cron" : o.kind;

export interface RunOrigin {
  session: string;
  kind: "main" | "thread" | "room" | "cron" | "subagent" | "other";
  title?: string;
  source?: string;
  /** Every session id of that conversation when Hermes compressed it (bridge `thread_lineage`): a run started before
   *  the compression and one after it name different `session`s of one chat. */
  lineage?: string[];
}

/** One conversation of a bot: a thread or folder chat, or its main chat (`thread` null). */
export interface ChatRef {
  bot: string;
  thread: string | null;
}

/** Where the open run was asked for. `from`: the conversation its short name is of. `on`: the conversation on screen
 *  then, the only one it stays open in. They differ for a run opened over another chat (a main chat's fan-out while
 *  one of its threads is open, a pinned lead chat's link). */
export interface RunLink {
  from: ChatRef;
  on: ChatRef;
}

/** OMH's `criteria_view` for the run, not necessarily the verify attempt's own status. A remote check can be
 *  `unobserved` even before the first read. Never CI, review or merge evidence. */
export type CriterionStatus = "met" | "unmet" | "unobserved" | "unchecked";
export const CRITERION_STATUSES: readonly CriterionStatus[] = ["met", "unmet", "unobserved", "unchecked"];
/** Each status's word: in English OMH's own (`met`, `unmet`, `unobserved`, `unchecked`). */
export const CRITERION_KEY: Record<CriterionStatus, Key> = {
  met: "crit.met",
  unmet: "crit.unmet",
  unobserved: "crit.unobserved",
  unchecked: "crit.unchecked",
};

export interface RunCriterion {
  id: string;
  text: string;
  /** Absent from an older bridge (a peer on another computer): the line then shows its text alone, and the page
   *  never makes up `unchecked` for it. */
  status?: CriterionStatus;
  /** The source verify node and attempt number, both absent when no attempt was read. */
  node?: string;
  attempt?: number;
}

/** One criterion as a verify node's attempt read it: never `unchecked`, which is no read at all. */
export interface AttemptCriterion {
  id: string;
  status: Exclude<CriterionStatus, "unchecked">;
}

/** The status a criterion (or an attempt's read) carries, when it is one this app knows. Anything else (an older
 *  bridge's bare line, a word a newer bridge adds) is no status: the line shows as plain text. */
export const criterionStatus = (c: { status?: unknown } | null | undefined): CriterionStatus | undefined =>
  CRITERION_STATUSES.find((s) => s === c?.status);

/** The run's criteria count as the bridge sent it, or null: no criteria, an older bridge, or numbers that cannot be
 *  a count. Read, never derived here, so it is OMH's count for the same record. */
export function criteriaCount(run: { criteriaCount?: unknown } | null | undefined): { met: number; total: number } | null {
  const c = run?.criteriaCount as { met?: unknown; total?: unknown } | null | undefined;
  if (!c || typeof c !== "object") return null;
  const { met, total } = c;
  if (typeof met !== "number" || typeof total !== "number" || !Number.isInteger(met) || !Number.isInteger(total)) return null;
  return total > 0 && met >= 0 && met <= total ? { met, total } : null;
}

export interface RunCounts {
  nodes: number;
  done: number;
  running: number;
  /** Open failures: failed + blocked, minus the ones their repairs fixed. */
  failed: number;
  /** Failures their repairs fixed (present only when there is one). */
  repaired?: number;
}

/** A run without its nodes, for the run list. */
export type AgentRunSummary = Omit<AgentRun, "nodes"> & {
  counts: RunCounts;
  /** Its running nodes that are quiet, each with its last log time (bridge `run_summary`): a helper going quiet or
   *  writing again moves no time and no count, so an open graph re-reads on this. */
  quiet?: Record<string, number>;
  /** Its open nodes whose helper has ended, each with how (bridge `run_summary`); not in `counts.running`. */
  returned?: Record<string, string>;
};

/** `runs.get`: the run plus each node's handoff text (at most 8000 chars). */
export interface RunDetail {
  run: AgentRun;
  handoffs: Record<string, string>;
}

/** Longest-path layer of each node from its deps; deps on ids not in `nodes` are ignored. A cycle throws. */
export function layerOf(nodes: Pick<RunNode, "id" | "deps">[]): Record<string, number> {
  const deps = new Map(nodes.map((n) => [n.id, n.deps]));
  const memo: Record<string, number> = {};
  const visiting = new Set<string>();
  const visit = (id: string): number => {
    if (id in memo) return memo[id];
    if (visiting.has(id)) throw new Error(`cycle through ${id}`);
    visiting.add(id);
    let layer = 0;
    for (const d of deps.get(id) ?? []) if (deps.has(d)) layer = Math.max(layer, visit(d) + 1);
    visiting.delete(id);
    return (memo[id] = layer);
  };
  for (const n of nodes) visit(n.id);
  return memo;
}

export function countsOf(run: Pick<AgentRun, "nodes">): RunCounts {
  const c: RunCounts = { nodes: run.nodes.length, done: 0, running: 0, failed: 0 };
  let fixed = 0;
  for (const n of run.nodes) {
    if (n.state === "done") c.done++;
    else if (isWorking(n)) c.running++;
    else if (n.state === "failed" || n.state === "blocked") {
      if (isRepaired(n, run.nodes)) fixed++;
      else c.failed++;
    }
  }
  if (fixed) c.repaired = fixed;
  return c;
}

/** "7 nodes · 3 done · 1 running · 1 failed" (zero parts left out). */
export function summary(run: Pick<AgentRun, "nodes"> | { counts: RunCounts }): string {
  const c = "counts" in run ? run.counts : countsOf(run);
  const parts = [`${c.nodes} node${c.nodes === 1 ? "" : "s"}`];
  if (c.done) parts.push(`${c.done} done`);
  if (c.running) parts.push(`${c.running} running`);
  if (c.failed) parts.push(`${c.failed} failed`);
  if (c.repaired) parts.push(`${c.repaired} repaired`);
  return parts.join(" · ");
}

// ---- dag adapter: one `omh_dag/v1` record -> AgentRun (the bridge's `dag_to_run` is the same mapping, and alone
// adds what it reads from the record's verify attempts: each criterion's status, the count, an attempt's read) ----

interface DagAttempt {
  n?: number;
  outcome?: string;
  reason?: string;
  lane?: string;
  handed_out_at?: number;
  settled_at?: number;
  return_observed?: boolean;
}
interface DagNode {
  id: string;
  answers?: number;
  reruns_root?: boolean;
  label?: string;
  role?: string;
  depends_on?: string[];
  category?: string;
  repairs?: string;
  write_scope?: string[];
  attempts?: DagAttempt[];
}
export interface DagRecord {
  run: string;
  session_id: string;
  name?: string;
  goal?: string;
  nodes: DagNode[];
  criteria?: { id?: unknown; text?: unknown }[];
  repairs?: Record<string, string[][]>;
  max_repair_cycles?: number;
  cancelled_at?: number | null;
  paused_at?: number | null;
  defined_at?: number;
  updated_at?: number;
}

/** A dag attempt's settled outcome -> the node's state (the bridge's `_OUTCOME_STATE` is the same table). */
export const OUTCOME_STATE: Record<string, NodeState> = {
  accepted: "done",
  carried: "done",
  failed: "failed",
  blocked: "blocked",
  parked: "parked",
  retry: "waiting",
  escalated: "waiting",
  interrupted: "waiting",
};
/** OMH's MAX_REPAIR_CYCLES and MAX_REPAIR_CYCLES_LIMIT. */
const REPAIR_CYCLES = 2;
const REPAIR_CYCLES_MAX = 10;
const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
/** The bridge's `_one_line`: whitespace folded to single spaces, clipped to `n` with an ellipsis. */
const oneLine = (text: string, n: number) => {
  const s = text.split(/\s+/).filter(Boolean).join(" ");
  return s.length <= n ? s : `${s.slice(0, n - 1).trimEnd()}…`;
};

/** Mirrors dag_run._group_answers_last_failure for stamped and legacy repair groups. */
function recheckDue(root: RunNode, group: DagNode[], cycles: number): boolean {
  const failed = root.attempts.filter((a) => a.outcome === "failed" || a.outcome === "blocked");
  const stamp = group[0].answers;
  if (Number.isInteger(stamp) && group.every((m) => m.answers === stamp)) return failed.length === stamp;
  const starts = group.map((m) => num(m.attempts?.[0]?.handed_out_at));
  if (starts.every((t): t is number => t !== undefined) && failed.every((a) => a.ended !== undefined))
    return failed.every((a) => a.ended! <= Math.min(...starts));
  return failed.length <= cycles;
}

function dagVerifies(n: DagNode): boolean {
  if (n.role && ["build", "baseline", "verify", "review"].includes(n.role)) return n.role === "verify";
  const text = `${n.id} ${n.label ?? ""}`.toLowerCase();
  return !/(?:^|[^a-z])baseline(?![a-z])/.test(text) && /(?:^|[^a-z])(verif|audit|validat|qa(?![a-z]))/.test(text);
}

/** Mirrors dag_run.repair_targets for one open failure: whether its root has a repair cycle left. */
function repairable(rec: DagRecord, id: string, source: Map<string, DagNode>, byId: Map<string, RunNode>): boolean {
  const target = source.get(id)!.repairs || id;
  const cycles = rec.repairs?.[target] ?? [];
  const asked = rec.max_repair_cycles;
  const cap = Number.isInteger(asked) && asked! >= REPAIR_CYCLES && asked! <= REPAIR_CYCLES_MAX ? asked! : REPAIR_CYCLES;
  if (cycles.length >= cap) return false;
  const root = source.get(target)!;
  if (cycles.length < REPAIR_CYCLES || !root.write_scope?.length || dagVerifies(root)) return true;
  const latest = cycles[cycles.length - 1];
  const answered = recheckDue(byId.get(target)!, latest.map((m) => source.get(m)!), cycles.length);
  if (!(answered ? latest : [target]).includes(id)) return false;
  const last = source.get(id)!.attempts?.slice(-1)[0];
  return last?.lane === "fanout" || last?.lane === "parent" || last?.return_observed === true;
}

export function fromDag(rec: DagRecord, bot: string, handoffs: Iterable<string> = []): AgentRun {
  const withHandoff = new Set(handoffs);
  const raw = rec.nodes.filter((n) => n && typeof n.id === "string");
  const ids = new Set(raw.map((n) => n.id));
  const cancelled = rec.cancelled_at !== undefined && rec.cancelled_at !== null;
  const nodes: RunNode[] = raw.map((n) => {
    const attempts = (n.attempts ?? []).filter((a) => a && typeof a === "object");
    const last = attempts[attempts.length - 1];
    let state: NodeState = !last ? "waiting" : (OUTCOME_STATE[last.outcome ?? ""] ?? "running");
    if (cancelled && (state === "running" || state === "parked" || state === "waiting")) state = "cancelled";
    const node: RunNode = {
      id: n.id,
      label: n.label || n.id,
      deps: (n.depends_on ?? []).filter((d) => ids.has(d)),
      layer: 0,
      state,
      attempts: [],
    };
    if (n.category) node.category = node.route = n.category;
    if (n.role) node.role = n.role;
    for (const a of attempts) {
      const item: RunAttempt = { n: Number.isInteger(a.n) ? a.n! : node.attempts.length + 1, outcome: a.outcome || "open" };
      if (a.reason) item.reason = a.reason;
      if (a.lane) item.lane = a.lane;
      if (num(a.handed_out_at) !== undefined) item.started = a.handed_out_at;
      if (num(a.settled_at) !== undefined) item.ended = a.settled_at;
      node.attempts.push(item);
    }
    const first = node.attempts[0];
    const end = node.attempts[node.attempts.length - 1];
    if (end?.lane) node.lane = end.lane;
    if (first?.started !== undefined) node.started = first.started;
    if ((state === "done" || state === "failed" || state === "blocked") && end?.ended !== undefined) node.ended = end.ended;
    if (withHandoff.has(n.id)) node.handoff = `${n.id}.md`;
    return node;
  });
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const groups = rec.repairs ?? {};
  // each repair member points at the node it repairs (the latest group naming it wins)
  for (const [target, g] of Object.entries(groups)) {
    if (!byId.has(target) || !Array.isArray(g)) continue;
    for (const group of g) for (const m of Array.isArray(group) ? group : []) if (byId.has(m) && m !== target) byId.get(m)!.repairOf = target;
  }
  const layers = layerOf(nodes.map((n) => ({ id: n.id, deps: n.repairOf ? [...n.deps, n.repairOf] : n.deps })));
  for (const n of nodes) n.layer = layers[n.id];

  const superseded = new Set<string>();
  for (const g of Object.values(groups))
    for (const older of g.slice(0, -1)) for (const m of older) if (byId.get(m)?.state !== "done") superseded.add(m);
  const source = new Map(raw.map((n) => [n.id, n]));
  for (const [target, cycles] of Object.entries(groups)) {
    const root = byId.get(target);
    if (!root || (root.state !== "failed" && root.state !== "blocked")) continue;
    const latest = cycles[cycles.length - 1];
    if (!latest?.length || !latest.every((m) => byId.get(m)?.state === "done")) continue;
    const members = latest.map((m) => source.get(m)!);
    if (dagVerifies(source.get(target)!) || members.some((m) => m.reruns_root)) {
      root.requiresRecheck = true;
      if (recheckDue(root, members, cycles.length)) {
        root.state = cancelled ? "cancelled" : "waiting";
        delete root.ended;
      }
    }
  }
  // A failed node whose latest repair group all finished counts as settled, as OMH's own derivation says.
  const satisfied = (n: RunNode) => {
    if (n.state === "done") return true;
    const latest = groups[n.id]?.[groups[n.id].length - 1] ?? [];
    return !n.requiresRecheck && (n.state === "failed" || n.state === "blocked") && latest.length > 0 && latest.every((m) => byId.get(m)?.state === "done");
  };
  const live = nodes.filter((n) => !superseded.has(n.id));
  let state: RunState;
  if (cancelled) state = "cancelled";
  else if (live.every(satisfied)) state = "done";
  else if (rec.paused_at !== undefined && rec.paused_at !== null) state = "paused";
  else if (live.some((n) => n.state === "running" || n.state === "parked" || (n.state === "waiting" && n.deps.every((d) => satisfied(byId.get(d)!)))))
    state = "running";
  else if (live.some((n) => (n.state === "failed" || n.state === "blocked") && !satisfied(n) && repairable(rec, n.id, source, byId))) state = "needs_repair";
  else state = "stopped";

  const run: AgentRun = {
    id: `dag:${rec.session_id}/${rec.run}`,
    kind: "dag",
    owner: { type: "bot", id: bot },
    title: rec.name || rec.run,
    state,
    nodes,
    started: num(rec.defined_at) ?? 0,
    updated: num(rec.updated_at) ?? 0,
  };
  if (rec.goal) run.goal = rec.goal;
  // the bridge keeps each criterion as its id and one line, clipped and with token-like text masked (`dag_to_run`);
  // its status is the bridge's to read (OMH's rule, pinned against OMH there), so none is derived here
  const criteria = (rec.criteria ?? []).flatMap((c) =>
    c && typeof c.id === "string" && /^[a-z0-9][a-z0-9-]{0,31}$/.test(c.id) && typeof c.text === "string" && c.text.trim()
      ? [{ id: c.id, text: oneLine(c.text, 240) }]
      : [],
  );
  if (criteria.length) run.criteria = criteria.slice(0, 12);
  if (state === "done" || state === "cancelled" || state === "stopped") {
    const ends = nodes.flatMap((n) => n.attempts.map((a) => a.ended).filter((e): e is number => e !== undefined));
    const ended = cancelled ? num(rec.cancelled_at) : ends.length ? Math.max(...ends) : undefined;
    if (ended !== undefined) run.ended = ended;
  }
  return run;
}

// ---- CLI agent runs (`runs.cli`): Claude Code Task/Agent subagents and Codex spawned sub-agents, read by the bridge
// from the CLIs' own session files. One session with sub-runs = one run, one sub-run = one node.

export type CliAgent = "claude" | "codex" | "omo" | "pi" | "omp" | "grok";
/** `found`: the CLI's session folder exists; `no_adapter`: installed, but it keeps no sub-run record omher reads. */
export type CliAgentStatus = "found" | "not_installed" | "no_adapter";
export const CLI_AGENTS: CliAgent[] = ["claude", "codex", "omo", "pi", "omp", "grok"];
const CLI_NAME: Record<CliAgent, string> = { claude: "Claude", codex: "Codex", omo: "OmO", pi: "pi", omp: "omp", grok: "Grok" };

/** "Claude" / "Codex": the badge on a CLI run's row. */
export const cliName = (agent: CliAgent | undefined) => (agent ? CLI_NAME[agent] : "");
/** A run id from `runs.cli` (`claude:<session>`, `codex:<thread>`), which no bot owns. */
export const isCliRun = (id: string) => CLI_AGENTS.some((a) => id.startsWith(`${a}:`));

/** Live runs first (running and not stale), then the most recently updated. */
export function sortRuns<T extends { state: RunState; updated: number; stale?: boolean }>(runs: T[]): T[] {
  const live = (r: T) => Number(r.state === "running" && !r.stale);
  return [...runs].sort((a, b) => live(b) - live(a) || b.updated - a.updated);
}

/** A run's or node's length, the one formatter for every Runs surface: under a minute "38s", under an hour "14m",
 *  under a day "2h 5m", from a day "1d 10h". A zero second part is left out ("3h", "2d"). */
export function span(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return tr("unit.s", { n: s });
  const m = Math.floor(s / 60);
  if (m < 60) return tr("unit.m", { n: m });
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? tr("unit.hm", { h, m: m % 60 }) : tr("unit.h", { n: h });
  return h % 24 ? tr("unit.dh", { d: Math.floor(h / 24), h: h % 24 }) : tr("unit.d", { n: Math.floor(h / 24) });
}

/** A length that is still growing (a running run or node), to the second so it visibly ticks: "38s", "14m 05s",
 *  "2h 05m 09s"; from a day on, `span`'s "1d 10h" (seconds there would only be noise). */
export function liveSpan(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return tr("unit.s", { n: s });
  const two = (n: number) => String(n).padStart(2, "0");
  const m = Math.floor(s / 60);
  if (m < 60) return tr("unit.ms", { m, s: two(s % 60) });
  const h = Math.floor(m / 60);
  if (h < 24) return `${tr("unit.hm", { h, m: two(m % 60) })} ${tr("unit.s", { n: two(s % 60) })}`;
  return span(s);
}

/** A run's or node's length: ticking to the second while it runs (`ended` unset), coarse once it is over. */
export const lengthOf = (started: number, ended: number | undefined, nowS: number) =>
  ended === undefined ? liveSpan(nowS - started) : span(ended - started);

/** Where a run's clock stands: its end, or its record's last change for one that is neither over nor at work (paused,
 *  needs a repair). Unset while it runs. */
export const clockEnd = (r: Pick<AgentRun, "state" | "ended" | "updated">) => r.ended ?? (r.state === "running" ? undefined : r.updated);

/** `lengthOf`'s first unit alone ("1h" for "1h 5m"), for a box with no room for the whole: words, not a split at a
 *  space (zh writes "1 小时 5 分"). */
export function firstUnitOf(started: number, ended: number | undefined, nowS: number): string {
  const s = Math.max(0, Math.floor((ended ?? nowS) - started));
  if (s < 60) return tr("unit.s", { n: s });
  if (s < 3600) return tr("unit.m", { n: Math.floor(s / 60) });
  if (s < 86400) return tr("unit.h", { n: Math.floor(s / 3600) });
  return tr("unit.d", { n: Math.floor(s / 86400) });
}

// ---- delegate adapter: Hermes `delegate_task` fan-outs (the bridge's `delegation_to_run` / `attach_delegations`) ----

/** One `cache/delegation/live/deleg_*` folder as the bridge reads it (manifest + task log head and final lines). */
export interface Delegation {
  id: string;
  started: number;
  ended?: number;
  model?: string;
  provider?: string;
  /** The `omh_delegate_route` record that prepared this dispatch, when one pairs. */
  route?: { category: string; origin: string; provider?: string; effort?: string; from?: string };
  origin?: RunOrigin;
  tasks: {
    index: number;
    goal: string;
    status: string;
    started?: number;
    /** The task's own end (its log's final line: started + duration), before the whole fan-out completes. */
    ended?: number;
    model?: string;
    summary?: string;
    error?: string;
    dag?: { run: string; node: string };
    /** Its log's last change, once that is over 10 minutes old while it runs (bridge QUIET_AFTER). */
    quiet?: number;
  }[];
}

/** A fan-out whose every running helper has been quiet this long is not live (bridge STALE_AFTER). */
export const STALE_AFTER = 3600;

/** A delegate task's status (its one attempt's outcome) -> the node's state (the bridge's `_TASK_STATE`). */
export const TASK_STATE: Record<string, NodeState> = {
  running: "running",
  completed: "done",
  failed: "failed",
  error: "failed",
  timeout: "failed",
  stalled: "failed",
  interrupted: "cancelled",
  cancelled: "cancelled",
};
const ROUTE_WHY: Record<string, Key> = { head: "rn.chainHead", fallback: "rn.fallback", exhausted_to_inherit: "rn.exhausted" };

function taskFields(t: Delegation["tasks"][number], d: Delegation): Partial<RunNode> {
  const out: Partial<RunNode> = {};
  if (t.model) out.model = t.model;
  const route = d.route;
  const provider = d.provider || route?.provider;
  if (provider) out.provider = provider;
  if (route?.effort) out.effort = route.effort;
  if (route?.category) {
    out.route = route.category;
    const key = ROUTE_WHY[route.origin];
    if (key) out.routeWhy = tr(key) + (key === "rn.fallback" && route.from ? tr("rn.from", { from: route.from }) : "");
  }
  if (t.summary || t.error) out.summary = t.summary || t.error;
  return out;
}

/** A fan-out with no dag marker: one layer, one node per task. */
export function fromDelegation(d: Delegation, bot: string, now = Date.now() / 1000): AgentRun {
  const nodes: RunNode[] = d.tasks.map((t) => {
    const state = TASK_STATE[t.status] ?? "running";
    const att: RunAttempt = { n: 1, outcome: t.status };
    if (t.started !== undefined || d.started) att.started = t.started ?? d.started;
    const end = t.ended ?? d.ended;
    if (state !== "running" && end !== undefined) att.ended = end;
    if ((state === "failed" || state === "cancelled") && (t.error || t.summary)) att.reason = t.error || t.summary;
    const node: RunNode = { id: `task-${t.index}`, label: t.goal || tr("rn.task", { n: t.index + 1 }), deps: [], layer: 0, state, attempts: [att] };
    if (state === "running" && t.quiet !== undefined) node.quiet = t.quiet;
    Object.assign(node, taskFields(t, d));
    if (att.started !== undefined) node.started = att.started;
    if (att.ended !== undefined) node.ended = att.ended;
    return node;
  });
  const states = nodes.map((n) => n.state);
  const state: RunState = states.includes("running")
    ? "running"
    : states.includes("failed")
      ? "failed"
      : states.includes("cancelled")
        ? "cancelled"
        : "done";
  const first = nodes[0]?.label ?? d.id;
  const run: AgentRun = {
    id: `delegate:${d.id}`,
    kind: "delegate",
    owner: { type: "bot", id: bot },
    title: first + (nodes.length > 1 ? ` +${nodes.length - 1}` : ""),
    state,
    nodes,
    started: d.started,
    updated: Math.max(d.started, d.ended ?? 0, ...nodes.map((n) => n.started ?? 0)),
  };
  if (state !== "running" && d.ended !== undefined) run.ended = d.ended;
  const out = nodes.filter((n) => n.state === "running").map((n) => n.quiet);
  if (state === "running" && out.length && out.every((q) => q !== undefined && now - q > STALE_AFTER)) {
    run.stale = true;
    run.updated = Math.max(run.updated, ...(out as number[]));
  }
  if (d.origin) run.origin = d.origin;
  return run;
}

/** Name the agent CLI that ran each fanout node, from the run's own unit files ({node id: owner}). Mutates `run`. */
export function attachOwners(run: AgentRun, owners: Record<string, string>): AgentRun {
  for (const n of run.nodes) if (n.lane === "fanout" && owners[n.id]) n.executor = owners[n.id];
  return run;
}

export interface RouteRecord {
  written_at: number;
  session_id?: string;
  category?: string;
  alias?: string;
  wire_model?: string;
  provider?: string;
  reasoning_effort?: string;
  origin: string;
}

/** {category: model}: what each routing category resolved to in the bot's newest route record (oldest first in). */
export function routeTable(records: RouteRecord[], sessions: Set<string>): Record<string, NonNullable<RunNode["planned"]>> {
  const table: Record<string, NonNullable<RunNode["planned"]>> = {};
  for (const r of records) {
    if (r.origin === "cleared" || (r.session_id && !sessions.has(r.session_id))) continue;
    const model = r.wire_model || r.alias;
    if (!r.category || !model) continue;
    const row: NonNullable<RunNode["planned"]> = { model };
    if (r.provider) row.provider = r.provider;
    if (r.reasoning_effort) row.effort = r.reasoning_effort;
    table[r.category] = row;
  }
  return table;
}

/** `planned` = the route table's model, for a node with no reported model and no named executor. Mutates `run`. */
export function attachPlanned(run: AgentRun, table: Record<string, NonNullable<RunNode["planned"]>>): AgentRun {
  for (const n of run.nodes) if (!n.model && !n.executor && n.route && table[n.route]) n.planned = { ...table[n.route] };
  return run;
}

/** A failed node whose repairs all finished: OMH counts it as satisfied, so it reads as "repaired", not as an
 *  open failure. */
export function isRepaired(n: RunNode, nodes: RunNode[]): boolean {
  if (n.requiresRecheck || (n.state !== "failed" && n.state !== "blocked")) return false;
  const fixes = nodes.filter((m) => m.repairOf === n.id);
  return fixes.length > 0 && fixes.every((m) => m.state === "done");
}

/** What a node ran on (or goes to), for its logo and its meta line: the helper's model, else the agent CLI that took
 *  a fanout node, else the model its route resolves to, else the bot's own model. */
export function nodeModel(n: RunNode, bot?: { model: string; provider: string }): { model: string; provider?: string; source: "ran" | "executor" | "route" | "bot" } | null {
  if (n.model) return { model: n.model, provider: n.provider, source: "ran" };
  if (n.executor) return { model: n.executor, source: "executor" };
  if (n.planned) return { model: n.planned.model, provider: n.planned.provider, source: "route" };
  if (bot?.model) return { model: bot.model, provider: bot.provider, source: "bot" };
  return null;
}

/** Fill a dag run's nodes with what their helpers ran on. A task belongs to a node through the
 *  `[dag:<run>/<node>]` marker in its goal; attempt k pairs with the first unused matching task that started at
 *  or after the attempt was handed out. Fields the dag already has win. Mutates and returns `run`. */
export function attachDelegations(run: AgentRun, delegs: Delegation[]): AgentRun {
  const name = run.id.split("/").pop();
  const tasks = delegs
    .flatMap((d) => d.tasks.filter((t) => t.dag?.run === name && d.started >= run.started - 60).map((t) => ({ t, d })))
    .sort((a, b) => (a.t.started ?? a.d.started) - (b.t.started ?? b.d.started));
  for (const node of run.nodes) {
    const mine = tasks.filter(({ t }) => t.dag!.node === node.id);
    if (!mine.length) continue;
    const used = new Set<number>();
    let last: (typeof mine)[number] | null = null;
    for (const att of node.attempts) {
      const at = att.started;
      const pick = mine.findIndex(({ t, d }, i) => !used.has(i) && (at === undefined || (t.started ?? d.started) >= at - 5));
      if (pick < 0) continue;
      used.add(pick);
      if (mine[pick].t.model) att.model = mine[pick].t.model;
      last = mine[pick];
    }
    if (!last) continue;
    const f = taskFields(last.t, last.d) as Record<string, unknown>;
    const target = node as unknown as Record<string, unknown>;
    for (const [k, v] of Object.entries(f)) if (target[k] === undefined) target[k] = v;
  }
  return run;
}
