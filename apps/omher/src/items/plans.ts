// A bot's dag-ulw plans as cards in Tasks › Items › This bot (K3), after its Kanban groups: what a card says, from the
// bot's `runs.list` (title, state, counts) and, once the card is opened, `runs.get` (Done means = the run's criteria)
// and `runs.prs` (its nodes' pull requests). Pure: nothing here talks to the bridge.
import type { Key } from "../i18n";
import type { AgentRun, AgentRunSummary, NodePr, RunCriterion, RunState } from "../lib/runs";

export interface PlanCard {
  id: string;
  /** the run's goal, else its name */
  title: string;
  state: RunState;
  stateKey: Key;
  done: number;
  total: number;
}

export const PLAN_STATE_KEY: Record<RunState, Key> = {
  running: "graph.run.running",
  done: "graph.run.done",
  failed: "graph.run.failed",
  cancelled: "graph.run.cancelled",
};

/** The bot's own dag-ulw runs (not its delegate fan-outs, not a CLI agent's), as `runs.list` sorts them. */
export const planRuns = (runs: readonly AgentRunSummary[] | null | undefined): AgentRunSummary[] => (runs ?? []).filter((r) => r.kind === "dag");

export function planCard(r: AgentRunSummary): PlanCard {
  return { id: r.id, title: r.goal?.trim() || r.title, state: r.state, stateKey: PLAN_STATE_KEY[r.state], done: r.counts.done, total: r.counts.nodes };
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
