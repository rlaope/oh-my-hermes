import type { Bot } from "../lib/protocol";
import { describe, expect, it } from "vitest";
import { swarmDraftKey } from "../app/drafts";
import { initialState, reduce } from "../state/store";
import { boardColumns, emptyTeam, goalTitle, members, missingMembers, pinTeam, progress, rememberRun, setRole, shouldPoll, teamRole, validTeam } from "./model";
import type { SwarmRun, SwarmTicket } from "./types";

describe("Swarm destinations", () => {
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

  it("counts deliverables consistently and keeps the completed plan out of Done", () => {
    const columns = boardColumns(run.tickets);
    expect(columns.map(c => [c.id, c.cards.length])).toEqual([["running", 1], ["pending", 1]]);
    expect(progress(run.tickets)).toEqual({ done: 0, total: 2 });
    const finished = run.tickets.map(t => ({...t, status: "done" as const}));
    expect(boardColumns(finished).map(c => c.id)).toEqual(["done"]);
    expect(boardColumns(finished).find(c => c.id === "done")?.cards).toHaveLength(progress(finished).done);
    expect(progress(finished)).toEqual({ done: 2, total: 2 });
  });

  it("shows blocked plans and actual reviews in their own columns", () => {
    expect(boardColumns([{...plan, status: "blocked"}])[0].id).toBe("blocked");
    const inReview = boardColumns([{...review, status: "running"}]);
    expect(boardColumns([...run.tickets, {...worker, id: "b", status: "blocked"}]).map(c => c.id))
      .toEqual(["blocked", "running", "pending"]);
    expect(inReview.find(c => c.id === "reviewing")?.cards[0].bot).toBe("check");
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
