// A bot's dag-ulw plans as cards in Tasks › Items › This bot (K3), after its Kanban groups: what a card says, from the
// bot's `runs.list` (title, state, counts, the criteria count) and, once the card is opened, `runs.get` (Done means =
// the run's criteria, each with its status from OMH's criteria view) and `runs.prs` (its nodes' pull requests). Pure:
// nothing here talks to the bridge.
import type { Key } from "../i18n";
import { criteriaCount, originKind, type AgentRun, type AgentRunSummary, type NodePr, type RunCriterion, type RunOrigin, type RunState } from "../lib/runs";

export interface PlanCard {
  id: string;
  /** the run's goal, else its name */
  title: string;
  state: RunState;
  stateKey: Key;
  done: number;
  total: number;
  /** "2/3 criteria met", as the bridge counted it; none for a run without criteria or from an older bridge */
  criteriaCount?: { met: number; total: number };
  /** where the run was started, when that is not the bot's own chat or one of its threads: the badge's kind and words */
  origin?: { kind: RunOrigin["kind"]; key: Key };
}

export const PLAN_STATE_KEY: Record<RunState, Key> = {
  running: "graph.run.running",
  done: "graph.run.done",
  failed: "graph.run.failed",
  cancelled: "graph.run.cancelled",
  paused: "graph.run.paused",
  needs_repair: "graph.run.needs_repair",
  stopped: "graph.run.stopped",
};

/** The badge words for a run started somewhere other than the bot's own chat or one of its threads. */
export const PLAN_ORIGIN_KEY: Partial<Record<RunOrigin["kind"], Key>> = {
  room: "origin.room",
  cron: "origin.auto",
  subagent: "origin.subagent",
  other: "origin.other",
};

/** A run the person started: from the bot's own chat or one of its threads. */
const own = (r: AgentRunSummary) => r.origin?.kind === "main" || r.origin?.kind === "thread";

/** The bot's own dag-ulw runs (not its delegate fan-outs, not a CLI agent's): the ones the person started from its
 *  chat or threads first, then the rest, each part in `runs.list`'s order. */
export const planRuns = (runs: readonly AgentRunSummary[] | null | undefined): AgentRunSummary[] => {
  const dags = (runs ?? []).filter((r) => r.kind === "dag");
  return [...dags.filter(own), ...dags.filter((r) => !own(r))];
};

export function planCard(r: AgentRunSummary): PlanCard {
  const kind = r.origin ? originKind(r.origin) : undefined;
  const key = kind ? PLAN_ORIGIN_KEY[kind] : undefined;
  const count = criteriaCount(r);
  return {
    id: r.id,
    title: r.goal?.trim() || r.title,
    state: r.state,
    stateKey: PLAN_STATE_KEY[r.state],
    done: r.counts.done,
    total: r.counts.nodes,
    ...(count ? { criteriaCount: count } : {}),
    ...(kind && key ? { origin: { kind, key } } : {}),
  };
}

/** A fresh list can change which criteria passed without changing how many. An older peer may only send details. */
export function planCriteria(summary: Pick<AgentRunSummary, "updated" | "criteria">, detail: Pick<AgentRun, "updated" | "criteria">): RunCriterion[] {
  return summary.criteria && summary.updated >= detail.updated ? summary.criteria : detail.criteria ?? [];
}

/** What an opened card adds: Done means (the run's criteria) and its links (each node's pull request, once each, in
 *  node order, with GitHub's state from `runs.prs` laid over the number `runs.get` found). */
export function planDetail(run: Pick<AgentRun, "nodes" | "criteria">, prs?: Record<string, NodePr> | null): { criteria: RunCriterion[]; links: NodePr[] } {
  const seen = new Set<string>();
  const links: NodePr[] = [];
  for (const n of run.nodes) {
    if (!n.pr) continue;
    const pr = prs?.[n.id]?.number === n.pr.number ? { ...n.pr, ...prs[n.id] } : n.pr;
    const key = `${pr.repo ?? ""}#${pr.number}`;
    if (seen.has(key)) continue;
    seen.add(key);
    links.push(pr);
  }
  return { criteria: run.criteria ?? [], links };
}
