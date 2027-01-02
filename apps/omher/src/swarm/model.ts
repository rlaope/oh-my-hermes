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

export const columns = ["pending", "running", "reviewing", "done"] as const;
export function columnOf(ticket: SwarmTicket) {
  return ticket.status === "running" && ticket.role === "review" ? "reviewing" : ticket.status;
}

export function boardColumns(tickets: SwarmTicket[]) {
  // Status exceptions belong on cards. Keep all four lanes in place throughout a run.
  const lanes: Record<typeof columns[number], SwarmTicket[]> = { pending: [], running: [], reviewing: [], done: [] };
  const blocked: SwarmTicket[] = [];
  for (const ticket of tickets) {
    if (ticket.role === "plan" && ticket.status === "done") continue;
    const status = columnOf(ticket);
    if (status === "blocked") blocked.push(ticket);
    else lanes[status === "cancelled" ? "done" : status].push(ticket);
  }
  lanes.pending.unshift(...blocked);
  return columns.map(id => ({ id, cards: lanes[id] }));
}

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
