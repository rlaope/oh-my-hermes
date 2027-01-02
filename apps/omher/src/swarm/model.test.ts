import type { Bot } from "../lib/protocol";
import { describe, expect, it } from "vitest";
import { swarmDraftKey } from "../app/drafts";
import { initialState, reduce } from "../state/store";
import { boardColumns, columnOf, emptyTeam, goalTitle, members, missingMembers, nextRole, pinTeam, progress, rememberRun, setRole, shouldPoll, teamRole, validTeam } from "./model";
import type { SwarmRun, SwarmTicket } from "./types";

describe("Swarm destinations", () => {
  it("fills only the role picked next and never promotes a bot just because another one left", () => {
    let team = emptyTeam;
    for (const bot of ["lead", "review", "lab:worker"]) team = setRole(team, bot, nextRole(team));
    expect(team).toEqual({lead:"lead", reviewer:"review", workers:["lab:worker"]});
    const short = setRole(team, "lead", "none");
    expect(short).toEqual({...team, lead:""});
    expect(setRole(short, "new", nextRole(short))).toEqual({...team, lead:"new"});
    expect(nextRole(setRole(team, "review", "none"))).toBe("reviewer");
  });

  it("swaps occupied roles without dropping a member or reordering unrelated workers", () => {
    const team = {lead:"one", reviewer:"two", workers:["a", "b", "c"]};
    const swapped = setRole(team, "one", "reviewer");
    expect(swapped).toEqual({...team, lead:"two", reviewer:"one"});
    const promoted = setRole(swapped, "b", "lead");
    expect(promoted).toEqual({lead:"b", reviewer:"one", workers:["a", "two", "c"]});
    expect(setRole(promoted, "two", "lead")).toEqual(swapped);
    expect(setRole(team, "a", "worker")).toBe(team);
  });

  it("keeps a profile with the same name on another machine distinct and reserves the last seat for review", () => {
    const lead = setRole(emptyTeam, "kami", "lead");
    const team = setRole(setRole(lead, "box:kami", "reviewer"), "lab:kami", "worker");
    const available = new Set(["kami", "lab:kami", "box:kami"]);
    expect(members(team)).toEqual(["kami", "lab:kami", "box:kami"]);
    expect(validTeam(team, available)).toBe(true);
    expect(validTeam(team, new Set(["kami", "box:kami"]))).toBe(false);
    const changed = setRole(team, "box:kami", "worker");
    expect(teamRole(changed, "box:kami")).toBe("worker");
    expect(validTeam(changed, available)).toBe(false);
    expect(validTeam({ ...team, reviewer: "kami" }, available)).toBe(false);
  });

  it("caps the team at eight while still allowing the user to change roles", () => {
    let team = setRole(setRole(emptyTeam, "lead", "lead"), "review", "reviewer");
    for (let i = 0; i < 8; i++) team = setRole(team, "node:" + i, "worker");
    expect(members(team)).toHaveLength(8);
    expect(members(setRole(team, "peer:master", "lead"))).toEqual(["peer:master", ...team.workers, "review"]);
  });

  it("keeps a retargeted peer out of the send path until explicitly selected again", () => {
    const team = {lead: "local", reviewer: "lab:remote", workers: []};
    const local = {name: "local"} as Bot;
    const remote = {name: "lab:remote", host: {host: "original"}} as Bot;
    const replacement = {name: "lab:remote", host: {host: "other"}} as Bot;
    const draft = pinTeam(team, [local, remote]);
    expect(missingMembers(draft, [local, remote])).toEqual([]);
    expect(missingMembers(draft, [local])).toEqual(["lab:remote"]);
    const roster = [local, replacement];
    expect(missingMembers(pinTeam(team, roster, draft), roster)).toEqual(["lab:remote"]);
    const removed = pinTeam(setRole(team, "lab:remote", "none"), roster, draft);
    expect(missingMembers(pinTeam(team, roster, removed), roster)).toEqual([]);
  });

  it("never mixes a new goal, run instructions or ticket drafts", () => {
    const destinations = [swarmDraftKey(), swarmDraftKey("a"), swarmDraftKey("b"), swarmDraftKey("a", "x"),
      swarmDraftKey("a", "y"), swarmDraftKey("b", "x"), "swarm:bot", "room/a"];
    expect(new Set(destinations).size).toBe(destinations.length);
  });

  it("returns to the session underneath the board", () => {
    const session = reduce(initialState(), { type: "ui.session", id: "term-1" });
    const board = reduce(session, { type: "ui.swarm" });
    expect(board.ui.view).toBe("swarm");
    expect(reduce(board, { type: "ui.closeSettings" }).ui.view).toBe("session");
  });
});

describe("Swarm board", () => {
  const plan: SwarmTicket = {id: "plan", role: "plan", status: "done", title: "Plan", bot: "lead", attempt: 1, depends: []};
  const worker: SwarmTicket = { ...plan, id: "t1", role: "work", status: "running", bot: "peer:kami" };
  const review: SwarmTicket = { ...plan, id: "review", role: "review", status: "pending", bot: "check", depends: ["t1"] };
  const run: SwarmRun = { id: "r1", status: "working", updated: 50, goal: "Goal", bots: ["lead", "peer:kami", "check"],
    tickets: [plan, worker, review], messages: [] };

  function laneIds(tickets: SwarmTicket[]) {
    const lanes = boardColumns(tickets);
    expect(lanes.map(c => c.id)).toEqual(["pending", "running", "reviewing", "done"]);
    return lanes.map(c => c.cards.map(ticket => ticket.id));
  }

  it("shows all four lanes before and during planning without counting the planner as work", () => {
    expect(laneIds([])).toEqual([[], [], [], []]);
    expect(laneIds([{...plan, status: "pending"}])).toEqual([["plan"], [], [], []]);
    const planning: SwarmTicket[] = [{...plan, status: "running"}];
    expect(laneIds(planning)).toEqual([[], ["plan"], [], []]);
    expect(progress(planning)).toEqual({ done: 0, total: 0 });
  });

  it("moves cards through the same lanes and keeps the completed plan out of Done", () => {
    expect(laneIds(run.tickets)).toEqual([["review"], ["t1"], [], []]);
    expect(progress(run.tickets)).toEqual({ done: 0, total: 2 });
    const checked: SwarmTicket = {...worker, status: "done"};
    expect(laneIds([plan, checked, {...review, status: "running"}])).toEqual([[], [], ["review"], ["t1"]]);
    const finished = run.tickets.map(t => ({...t, status: "done" as const}));
    const final: SwarmTicket = {...worker, id: "final", role: "synthesis"};
    expect(laneIds([...finished, final])).toEqual([[], ["final"], [], ["t1", "review"]]);
    expect(laneIds([...finished, {...final, status: "done"}])).toEqual([[], [], [], ["t1", "review", "final"]]);
    expect(progress(finished)).toEqual({ done: 2, total: 2 });
  });

  it("puts blocked cards first in Pending without changing status or reordering them", () => {
    const blocked: SwarmTicket = {...worker, status: "blocked"};
    expect(laneIds([{...plan, status: "blocked"}])).toEqual([["plan"], [], [], []]);
    expect(laneIds([review, blocked, {...blocked, id: "t2"}])).toEqual([["t1", "t2", "review"], [], [], []]);
    expect(columnOf(blocked)).toBe("blocked");
  });

  it("keeps cancelled cards in the last lane without giving completion credit", () => {
    const cancelled: SwarmTicket = {...review, status: "cancelled"};
    const tickets = [plan, {...worker, status: "done" as const}, cancelled];
    expect(laneIds(tickets)).toEqual([[], [], [], ["t1", "review"]]);
    expect(columnOf(cancelled)).toBe("cancelled");
    expect(progress(tickets)).toEqual({ done: 1, total: 2 });
  });

  it("stops polling when inactive and never merges runs from different sessions", () => {
    expect(shouldPoll(run)).toBe(true);
    expect(shouldPoll({...run, paused: true})).toBe(false);
    expect(shouldPoll({...run, status: "blocked", tickets: [{...worker, status:"blocked"}]})).toBe(false);
    expect(shouldPoll({...run, status: "done"})).toBe(false);
    expect(shouldPoll({...run, status: "cancelled"})).toBe(false);
    const history = rememberRun([run, {...run, id:"r2", updated: 80}], {...run, updated: 70, status:"done"});
    expect(history.map(({id, status}) => [id, status])).toEqual([["r2","working"], ["r1","done"]]);
    expect(history[1]).not.toHaveProperty("tickets");
  });

  it("keeps long instructions out of the board heading", () => {
    expect(goalTitle("Fix v1.2. Check files.")).toBe("Fix v1.2.");
    expect(goalTitle("작업을 검토해 줘. 다음으로…")).toBe("작업을 검토해 줘.");
    expect(goalTitle("終わり。次の行")).toBe("終わり。");
    expect(goalTitle("UI\nDetails")).toBe("UI");
    expect(Array.from(goalTitle("⚡".repeat(80)))).toHaveLength(76);
  });
});
