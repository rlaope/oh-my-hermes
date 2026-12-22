import type { AgentRun, RunNode } from "../lib/runs";
import { frontiers } from "./boxView";

/** The nodes `id` has a line from in the graph, for its detail's "after …" line. Worked out once per run. */
const PARENTS = new WeakMap<object, Map<string, string[]>>();

export function parentsOf(run: Pick<AgentRun, "nodes">, id: string): RunNode[] {
  const byId = new Map(run.nodes.map((n) => [n.id, n]));
  let all = PARENTS.get(run.nodes);
  if (!all) PARENTS.set(run.nodes, (all = frontiers(run.nodes).parents));
  return (all.get(id) ?? []).map((p) => byId.get(p)!).filter(Boolean);
}
