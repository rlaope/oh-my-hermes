// Which run a link names. A chat line knows only a dag run's short name ("build"), and two conversations of one bot
// can each have a "build": the link says which conversation it was in, and a name that fits no run there is never
// answered with another conversation's.
import type { AgentRunSummary } from "../lib/runs";
import { runName } from "./format";

/** Whether `a` and `b` (null = the main chat) are one conversation: the same id, or two sessions Hermes compressed
 *  one thread into, as a run's origin names them. */
export const sameThread = (runs: Pick<AgentRunSummary, "origin">[], a: string | null, b: string | null): boolean =>
  a === b || (!!a && !!b && runs.some(({ origin: o }) => !!o?.lineage?.includes(a) && o.lineage.includes(b)));

/** The run `runId` names, or the runs it could mean when it names no single one (none: it is not listed).
 *  A full id matches exactly. A short name is looked up in the conversation it was linked from: `thread` (null = the
 *  main chat) or any session Hermes compressed it into. A run whose origin the bridge does not say still names in its
 *  id the session it was made in. `main` is the main chat's session as the bridge gave it, which can be Hermes'
 *  runtime id that no run carries: only a run made in it shows it is the saved one. Until then, on a bridge that names
 *  no origins, the main chat's link opens the only run of its name; every other link asks. */
export function pickRun<T extends Pick<AgentRunSummary, "id" | "origin">>(
  runs: T[],
  runId: string,
  thread: string | null,
  main?: string | null,
): { run: T | null; matches: T[] } {
  const exact = runs.find((r) => r.id === runId);
  if (exact) return { run: exact, matches: [] };
  const named = runs.filter((r) => r.id.startsWith("dag:") && runName(r.id) === runId);
  const session = thread ?? main;
  const here = named.filter(({ id, origin: o }) => {
    if (!o) return !!session && id === `dag:${session}/${runId}`;
    return thread ? o.session === thread || !!o.lineage?.includes(thread) : o.kind === "main";
  });
  const matches = here.length ? here : named;
  const known = !!thread || (!!main && runs.some((r) => r.id.startsWith(`dag:${main}/`)));
  const sure = here.length > 0 || (!known && !runs.some((r) => r.origin));
  return matches.length === 1 && sure ? { run: matches[0], matches: [] } : { run: null, matches };
}
