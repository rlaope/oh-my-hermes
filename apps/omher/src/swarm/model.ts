import type { Pose } from "../state/avatarScene";
import type { Bot } from "../lib/protocol";
import type { SwarmRun, SwarmSummary, SwarmTicket } from "./types";

export const MAX_TEAM = 8;
export const MAX_TEXT = 8000;
export type TeamRole = "lead" | "worker" | "reviewer" | "none";
export type Team = { lead: string; workers: string[]; reviewer: string };
export const emptyTeam: Team = { lead: "", workers: [], reviewer: "" };

export function teamRole(team: Team, name: string): TeamRole {
  if (team.lead === name) return "lead";
  if (team.reviewer === name) return "reviewer";
  return team.workers.includes(name) ? "worker" : "none";
}

export function nextRole(team: Team) {
  return !team.lead ? "lead" : !team.reviewer ? "reviewer" : "worker";
}

export function setRole(team: Team, name: string, role: TeamRole): Team {
  const previous = teamRole(team, name);
  if (previous === role) return team;
  // A role change between selected members trades places. Keep the worker order
  // and never silently remove a peer the person has already picked.
  if (previous !== "none" && (role === "lead" || role === "reviewer") && team[role]) {
    const incumbent = team[role];
    if (previous === "worker") {
      return { ...team, [role]: name, workers: team.workers.map(bot => bot === name ? incumbent : bot) };
    }
    return { ...team, [role]: name, [previous]: incumbent };
  }
  const next = {
    lead: team.lead === name ? "" : team.lead,
    reviewer: team.reviewer === name ? "" : team.reviewer,
    workers: team.workers.filter(bot => bot !== name),
  };
  if (role === "worker") next.workers.push(name);
  else if (role !== "none") next[role] = name;
  return members(next).length > MAX_TEAM ? team : next;
}

// Preserve the server's order. A peer's full key must never collapse to its local profile name.
export const members = (team: Team) => [team.lead, ...team.workers, team.reviewer].filter(Boolean);
export function validTeam(team: Team, available: Set<string>): boolean {
  const bots = members(team);
  return !!team.lead && !!team.reviewer && bots.length <= MAX_TEAM &&
    bots.length === new Set(bots).size && bots.every(name => available.has(name));
}

// A peer label may point to another computer after a disconnect. Reconfirm that slot first.
export type TeamDraft = { team: Team; hosts: Map<string, string> };
export function pinTeam(team: Team, bots: Bot[], previous?: TeamDraft): TeamDraft {
  const hosts = new Map<string, string>();
  for (const name of members(team)) {
    const bot = bots.find(b => b.name === name);
    const host = previous?.hosts.get(name) ?? (bot && (bot.host?.host ?? ""));
    if (host !== undefined) hosts.set(name, host);
  }
  return {team, hosts};
}

export function missingMembers(draft: TeamDraft, bots: Bot[]) {
  return members(draft.team).filter(name => !bots.some(b =>
    b.name === name && (b.host?.host ?? "") === draft.hosts.get(name)));
}

export const isFinished = (run: SwarmSummary) => run.status === "done" || run.status === "cancelled";
// Explicit history and ticket links are handled before this fallback.
export const initialRun = (runs: SwarmSummary[], draft: string) =>
  draft ? "" : runs.find(item => !isFinished(item))?.id ?? "";

export const shouldPoll = (run: SwarmRun) => !isFinished(run) && !run.paused &&
  (run.status !== "blocked" || run.tickets.some(ticket => ticket.status === "running"));

/** What the ticket's bot is seen doing. A paused or waiting bot keeps its resting face. */
export const poseOf = (run: SwarmRun, ticket: SwarmTicket): Pose | undefined => {
  const state = stateOf(run, ticket);
  if (state === "running" && !isFinished(run)) return ({ plan: "focus", work: "run", review: "read", synthesis: "write" } as const)[ticket.role];
  return state === "blocked" ? "stuck" : state === "done" ? "done" : undefined;
};

export type TicketState = SwarmTicket["status"] | "paused";
export const stateOf = (run: SwarmRun, ticket: SwarmTicket): TicketState =>
  run.paused && ticket.status === "running" ? "paused" : ticket.status;

export interface Stage {
  key: string;
  role: SwarmTicket["role"];
  state: TicketState;
  tickets: SwarmTicket[];
  /** Only when dependencies split the work into more than one step. */
  step?: { n: number; total: number };
  /** The member this stage waits for. The plan has not created its ticket yet. */
  bot?: string;
}

function stageState(run: SwarmRun, tickets: SwarmTicket[]): TicketState {
  const states = tickets.map(ticket => stateOf(run, ticket));
  for (const state of ["blocked", "running", "paused"] as const) if (states.includes(state)) return state;
  if (!states.length || states.includes("pending")) return "pending";
  return states.includes("cancelled") ? "cancelled" : "done";
}

// A run is always plan, work, review and report. A ticket keeps its place from the
// moment it exists. Tickets in one step can run side by side, a later step waits.
export function stages(run: SwarmRun): Stage[] {
  const steps: SwarmTicket[][] = [];
  const depth = new Map<string, number>();
  for (const ticket of run.tickets) {
    if (ticket.role !== "work") continue;
    const step = Math.max(0, ...ticket.depends.map(id => (depth.get(id) ?? -1) + 1));
    depth.set(ticket.id, step);
    (steps[step] ??= []).push(ticket);
  }
  const single = (role: SwarmTicket["role"], bot: string): Stage => {
    const tickets = run.tickets.filter(ticket => ticket.role === role);
    return { key: role, role, tickets, state: stageState(run, tickets), ...(tickets.length ? {} : { bot }) };
  };
  const work = steps.length ? steps.map((tickets, i): Stage => ({
    key: "work-" + i, role: "work", tickets, state: stageState(run, tickets),
    ...(steps.length > 1 ? { step: { n: i + 1, total: steps.length } } : {}),
  })) : [{ key: "work-0", role: "work" as const, tickets: [], state: "pending" as const }];
  return [single("plan", run.bots[0]), ...work, single("review", run.bots[run.bots.length - 1]), single("synthesis", run.bots[0])];
}

// A failed review writes one verdict to every ticket it rejects. Report it once.
export function attention(run: SwarmRun) {
  const tickets = run.tickets.filter(ticket => ticket.status === "blocked");
  const reason = tickets[0]?.error ?? "";
  const verdict = run.tickets.find(ticket => ticket.role === "review")?.history?.at(-1)?.error;
  return { tickets, reason, rejected: !!verdict && tickets.every(ticket => ticket.role === "work" && ticket.error?.startsWith(verdict)) };
}

export const answerOf = (result: string) => result.split("\n\nEvidence:", 1)[0];

// Keep the project name readable without repeating multi-paragraph instructions from the side panel.
export function goalTitle(text: string): string {
  const first = text.trim().split(/\r?\n|(?<=[.!?])\s|(?<=[。！？])/u)[0];
  const words = Array.from(first);
  return words.length > 76 ? words.slice(0, 75).join("").trimEnd() + "…" : first;
}

// A finished planner says nothing about whether the work passed review.
export function progress(tickets: SwarmTicket[]) {
  const deliverables = tickets.filter(t => t.role !== "plan");
  return { done: deliverables.filter(t => t.status === "done").length, total: deliverables.length };
}

export function rememberRun(previous: SwarmSummary[], run: SwarmRun): SwarmSummary[] {
  const { id, goal, status, updated, paused } = run;
  return [{ id, goal, status, updated, paused }, ...previous.filter(r => r.id !== id)].sort((a, b) => b.updated - a.updated);
}
