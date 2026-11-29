// The restore question holds the saved sessions back (sessions.ts `hold`) until it is answered: rows made meanwhile
// take ids after the held ones, and the answer goes through the one `restore` path, keeping those rows' files.
import { describe, expect, it } from "vitest";
import { createSessions } from "./sessions";
import { MockHost } from "./host";
import { createStore, type BridgeLike } from "../state/store";
import type { SavedSession } from "../app/resume";

const T = 1_800_000_000_000;

function quietBridge(): BridgeLike {
  return {
    connect: async () => {},
    onAny: () => () => {},
    onStatus: () => () => {},
    request: (async () => ({})) as BridgeLike["request"],
  };
}

const saved: SavedSession[] = [
  { id: "s4", agent: "grok", cwd: "/w/g", startedAt: T, view: "terminal", running: true },
  { id: "s7", agent: "grok", cwd: "/w/h", startedAt: T, view: "terminal", running: false, exitCode: 0 },
];

describe("a held restore", () => {
  it("starts nothing while held, and restores the answer through the one restore path", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.hold(saved);
    expect([...ss.held()]).toEqual(["s4", "s7"]);
    await new Promise((r) => setTimeout(r, 30));
    expect(ss.getState().list).toEqual([]);
    const ops = () => ((g.__omherSessionCalls ?? []) as { op: string; keep?: string[] }[]);
    // held: nothing pruned, nothing started
    expect(ops().filter((c) => c.op !== "reset")).toEqual([]);
    // the answer: one of the two
    ss.restore([saved[1]]);
    await new Promise((r) => setTimeout(r, 30));
    expect(ss.held().size).toBe(0);
    expect(ss.getState().list.map((r) => r.id)).toEqual(["s7"]);
    // the restored row's files and history are kept, the unticked one's go
    expect(ops().find((c) => c.op === "file.prune")?.keep).toEqual(["s7"]);
    expect(ops().find((c) => c.op === "history.prune")?.keep).toContain("s7");
    expect(ops().find((c) => c.op === "history.prune")?.keep).not.toContain("s4");
    // a second restore does nothing
    ss.restore(saved);
    expect(ss.getState().list.map((r) => r.id)).toEqual(["s7"]);
  });

  it("a row made while held takes an id after the held ones and keeps its files through the answer", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.hold(saved);
    const made = ss.startTerminal("grok", "/w/new");
    expect(made).toBe("s8");
    // Start fresh: the held rows go, the new one stays listed with its files and history
    ss.restore([]);
    await new Promise((r) => setTimeout(r, 30));
    expect(ss.getState().list.map((r) => r.id)).toEqual(["s8"]);
    const ops = (g.__omherSessionCalls ?? []) as { op: string; keep?: string[] }[];
    expect(ops.find((c) => c.op === "file.prune")?.keep).toEqual(["s8"]);
    expect(ops.find((c) => c.op === "history.prune")?.keep).toContain("s8");
  });

  it("without a hold, a list that is not empty is not restored over (as before)", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.startTerminal("grok", "/w/new");
    ss.restore(saved);
    expect(ss.getState().list.map((r) => r.id)).toEqual(["s1"]);
  });
});
