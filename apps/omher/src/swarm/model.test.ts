import type { Bot } from "../lib/protocol";
import { describe, expect, it } from "vitest";
import { swarmDraftKey } from "../app/drafts";
import { initialState, reduce } from "../state/store";
import { attention, emptyTeam, goalTitle, members, missingMembers, nextRole, pinTeam, poseOf, progress, rememberRun, setRole, shouldPoll, stages, teamRole, validTeam } from "./model";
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

  const shape = (tickets: SwarmTicket[], extra: Partial<SwarmRun> = {}) =>
    stages({...run, tickets, ...extra}).map(stage => [stage.key, stage.state, stage.tickets.map(ticket => ticket.id)]);

  it("shows the whole route while planning and names who each later stage waits for", () => {
    const planning: SwarmTicket[] = [{...plan, status: "running"}];
    expect(shape(planning)).toEqual([["plan", "running", ["plan"]], ["work-0", "pending", []], ["review", "pending", []], ["synthesis", "pending", []]]);
    expect(stages({...run, tickets: planning}).map(stage => stage.bot)).toEqual([undefined, undefined, "check", "lead"]);
    expect(progress(planning)).toEqual({ done: 0, total: 0 });
  });

  it("keeps every ticket in its place from the plan to the report", () => {
    const final: SwarmTicket = {...review, id: "final", role: "synthesis", depends: ["review"]};
    const at = (work: SwarmTicket["status"], check: SwarmTicket["status"], end: SwarmTicket["status"]) =>
      shape([plan, {...worker, status: work}, {...review, status: check}, {...final, status: end}]);
    const first = at("running", "pending", "pending");
    for (const later of [at("blocked", "pending", "pending"), at("done", "running", "pending"), at("done", "done", "done")]) {
      expect(later.map(([key, , ids]) => [key, ids])).toEqual(first.map(([key, , ids]) => [key, ids]));
    }
    expect(at("done", "running", "pending").map(row => row[1])).toEqual(["done", "done", "running", "pending"]);
    expect(progress([plan, {...worker, status: "done"}, review])).toEqual({ done: 1, total: 2 });
  });

  it("puts a ticket below everything it depends on and independent tickets side by side", () => {
    const work = (id: string, depends: string[] = []): SwarmTicket => ({...worker, id, depends});
    const rows = stages({...run, tickets: [plan, work("a"), work("b"), work("c", ["a"]), work("d", ["c", "b"]), work("e", ["b"]), review]})
      .filter(stage => stage.role === "work");
    expect(rows.map(stage => stage.tickets.map(ticket => ticket.id))).toEqual([["a", "b"], ["c", "e"], ["d"]]);
    expect(rows.map(stage => stage.step)).toEqual([{n: 1, total: 3}, {n: 2, total: 3}, {n: 3, total: 3}]);
    expect(stages(run)[1].step).toBeUndefined();
  });

  it("marks a stage by what needs the person first, and never counts a cancelled ticket as done", () => {
    const pair = (a: SwarmTicket["status"], b: SwarmTicket["status"], extra = {}) =>
      shape([plan, {...worker, status: a}, {...worker, id: "t2", status: b}, review], extra)[1][1];
    expect(pair("running", "blocked")).toBe("blocked");
    expect(pair("running", "done")).toBe("running");
    expect(pair("running", "done", {paused: true})).toBe("paused");
    expect(pair("done", "pending")).toBe("pending");
    expect(pair("done", "cancelled")).toBe("cancelled");
  });

  it("reports one rejection once, and only credits the reviewer with its own verdict", () => {
    const long = "Scope mismatch. " + "x".repeat(1200);
    const prior = {...review, history: [{attempt: 1, bot: "check", error: long.slice(0, 1000)}]};
    const tickets: SwarmTicket[] = [plan, {...worker, status: "blocked", error: long}, {...worker, id: "t2", status: "blocked", error: long}, prior];
    const sent = attention({...run, tickets});
    expect(sent).toMatchObject({reason: long, rejected: true});
    expect(sent.tickets.map(ticket => ticket.id)).toEqual(["t1", "t2"]);
    expect(attention({...run, tickets: [plan, {...worker, status: "blocked", error: "Connection lost"}, prior]}).rejected).toBe(false);
    expect(attention(run).tickets).toEqual([]);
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

describe("the face a ticket's bot shows", () => {
  const face = (status: SwarmTicket["status"], role: SwarmTicket["role"] = "work", run: Partial<SwarmRun> = {}) => {
    const ticket = { id: "A", status, role, bot: "kami", title: "A", needs: [] } as unknown as SwarmTicket;
    return poseOf({ id: "r", status: "active", paused: false, tickets: [ticket], ...run } as unknown as SwarmRun, ticket);
  };
  it("works by role, and says stopped and done", () => {
    expect((["plan", "work", "review", "synthesis"] as const).map((role) => face("running", role))).toEqual(["focus", "run", "read", "write"]);
    expect(face("blocked")).toBe("stuck");
    expect(face("done")).toBe("done");
  });
  it("rests while the ticket waits", () => expect(face("pending")).toBeUndefined());
});
