import { describe, expect, it } from "vitest";
import type { SessionRec } from "../sessions/agents";
import type { TermAct } from "../sessions/termActivity";
import { keepLine, moveLine, restartRisks, riskLine, type RiskInput } from "./restartRisk";

const T = 1_800_000_000_000;
const now = T + 60_000;
const rec = (id: string, agent: SessionRec["agent"], cwd: string, over: Partial<SessionRec> = {}): SessionRec => ({ id, agent, cwd, startedAt: T, status: "running", view: "terminal", ...over });
/** A log printing steadily up to now (workSignal.ts): working. */
const working: TermAct = { beats: [0, 400, 800, 1_200].map((d) => ({ at: now - 1_200 + d, line: true })) };

const input = (list: SessionRec[], over: Partial<RiskInput> = {}): RiskInput => ({
  list,
  modeOf: (r) => (r.view === "chat" ? "chat" : r.agent === "omh" ? "hermes" : "terminal"),
  act: () => ({}),
  chatTurn: () => false,
  waiting: new Set(),
  now,
  ...over,
});
const who = (i: RiskInput) => restartRisks(i).map((r) => `${r.rec.id}:${r.why}`);

describe("what a restart would break", () => {
  it("names nothing while everything open sits idle, even when it runs", () => {
    const list = [rec("c", "claude", "/w/api"), rec("s", "shell", "/w/web"), rec("x", "codex", "/w/x", { status: "exited", exitCode: 0 })];
    expect(who(input(list))).toEqual([]);
    expect(riskLine(restartRisks(input(list)), input(list).modeOf)).toBe("");
  });

  it("an agent that works, by its output or its progress report, or its chat's turn", () => {
    const list = [rec("c", "claude", "/w/api"), rec("g", "grok", "/w/g"), rec("p", "pi", "/w/p", { view: "chat" }), rec("q", "codex", "/w/q")];
    const acts: Record<string, TermAct> = { c: working, g: { progress: true }, q: { lastOut: now - 100 } };
    // codex printed one line just now: output, not work
    expect(who(input(list, { act: (id) => acts[id] ?? {}, chatTurn: (id) => id === "p" }))).toEqual(["c:working", "g:working", "p:working"]);
  });

  it("an agent waiting on the person, and a session with work in the background", () => {
    const list = [rec("c", "claude", "/w/api", { view: "chat" }), rec("t", "codex", "/w/t"), rec("b", "claude", "/w/b", { view: "chat", background: 2 })];
    expect(who(input(list, { waiting: new Set(["c", "t"]) }))).toEqual(["c:waiting", "t:waiting", "b:background"]);
  });

  it("a terminal agent on a dialog is waiting even while its screen redraws, and one its CLI says works is working", () => {
    const list = [rec("d", "claude", "/w/d"), rec("q", "codex", "/w/q"), rec("x", "shell", "/w/x", { fgAgent: "claude" })];
    const i = input(list, { act: (id) => (id === "d" ? working : {}), waiting: new Set(["d"]), agentWorking: (id) => id === "q" || id === "x" });
    expect(who(i)).toEqual(["q:working", "x:working", "d:waiting"]);
  });

  it("a Shell row running a command is named; an agent CLI idle in its front is not", () => {
    const list = [rec("build", "shell", "/w/api"), rec("idle", "shell", "/w/web", { fgAgent: "claude" }), rec("busy", "shell", "/w/x", { fgAgent: "codex" }), rec("log", "shell", "/w/l")];
    const acts: Record<string, TermAct> = { build: { fgOther: true }, idle: { fgOther: true }, busy: { fgOther: true, ...working }, log: working };
    expect(who(input(list, { act: (id) => acts[id] ?? {} }))).toEqual(["busy:working", "build:command", "log:command"]);
  });

  it("a bot's Hermes session and a draft are never named", () => {
    const list = [rec("h", "omh", "/w/h"), rec("d", "claude", "/w/d", { status: "draft" })];
    expect(who(input(list, { act: () => working, waiting: new Set(["h", "d"]) }))).toEqual([]);
  });

  it("the line names the first, counts the rest and says how they come back", () => {
    const list = [rec("c", "claude", "/w/api", { agentSession: "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70" }), rec("s", "shell", "/w/web-app"), rec("p", "pi", "/w/p", { view: "chat" })];
    const i = input(list, { act: (id) => (id === "c" ? working : id === "s" ? { fgOther: true } : {}), waiting: new Set(["p"]) });
    const r = restartRisks(i);
    expect(riskLine(r, i.modeOf)).toBe("Working: claude in api/ and 2 more. Some resume after the restart; the others come back with a Resume button.");
    expect(riskLine(r.slice(1, 2), i.modeOf)).toBe("Working: a command in web-app/. It comes back with a Resume button.");
    expect(riskLine(r.slice(2), i.modeOf)).toBe("Waiting for you: pi in p/. It comes back with a Resume button.");
    expect(riskLine(r.slice(0, 1), i.modeOf)).toBe("Working: claude in api/. It resumes after the restart.");
  });

  it("a Shell row whose foreground CLI has a restore line is reported as resuming after the restart", () => {
    const id = "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70";
    const list = [
      rec("a", "shell", "/w/api", { fgAgent: "agy", fgSession: id }),
      rec("c", "shell", "/w/web", { fgAgent: "claude" }),
      rec("o", "shell", "/w/ops", { fgAgent: "omh" }),
    ];
    const i = input(list, { act: () => working });
    const r = restartRisks(i);
    expect(riskLine([r[0]!], i.modeOf)).toBe("Working: agy in api/. It resumes after the restart.");
    expect(riskLine([r[1]!], i.modeOf)).toBe("Working: claude in web/. It comes back with a Resume button.");
    expect(riskLine([r[2]!], i.modeOf)).toBe("Working: omh in ops/. It resumes after the restart.");
  });

  it("rows the restart keeps running (rule 69) are named apart, as going on, never as at risk", () => {
    const list = [rec("build", "shell", "/w/api"), rec("c", "claude", "/w/web"), rec("chat", "pi", "/w/p", { view: "chat" })];
    const acts: Record<string, TermAct> = { build: { fgOther: true }, c: working };
    const i = input(list, { act: (id) => acts[id] ?? {}, chatTurn: (id) => id === "chat", kept: new Set(["build", "c"]) });
    const all = restartRisks(i);
    const atRisk = all.filter((r) => !r.kept);
    expect(atRisk.map((r) => r.rec.id)).toEqual(["chat"]);
    expect(riskLine(atRisk, i.modeOf)).toBe("Working: pi in p/. It comes back with a Resume button.");
    expect(keepLine(all.filter((r) => r.kept))).toBe("Keeps running through the restart: claude in web/ and 1 more.");
    // nothing kept (the switch off, or not macOS): every one is at risk, and nothing is said to go on
    const none = restartRisks(input(list, { act: (id) => acts[id] ?? {}, chatTurn: (id) => id === "chat" }));
    expect(none.filter((r) => !r.kept).map((r) => r.rec.id)).toEqual(["c", "chat", "build"]);
    expect(keepLine(none.filter((r) => r.kept))).toBe("");
  });

  it("names a conversation being moved to another computer on its own line, not among the sessions at risk (rule 70)", () => {
    const list = [rec("m", "claude", "/w/api", { moving: "Mac mini" }), rec("c", "claude", "/w/web")];
    // the moving row works as far as its terminal shows: it is still not counted as a session at risk
    expect(who(input(list, { act: (id) => (id === "m" ? working : {}) }))).toEqual([]);
    expect(moveLine(list)).toBe("A conversation is being moved to Mac mini: the restart cuts it short.");
    expect(moveLine([rec("c", "claude", "/w/web")])).toBe("");
  });
});
