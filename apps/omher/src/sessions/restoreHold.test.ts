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
/** saved sessions the question does not list: a chat-mode session and a draft */
const rest: SavedSession[] = [
  { id: "s2", agent: "claude", cwd: "/w/c", startedAt: T, view: "chat", running: false, exitCode: 0, agentSession: "22222222-2222-4333-8444-555555555555" },
  { id: "s9", agent: "claude", cwd: "/w/d", startedAt: T, view: "chat", running: false, draft: true },
];

const flush = () => new Promise((r) => setTimeout(r, 30));
type Op = { op: string; keep?: string[]; session?: string; key?: string };

function fresh() {
  const g: Record<string, unknown> = {};
  const store = createStore(quietBridge());
  const ss = createSessions(new MockHost(g), () => store);
  const ops = () => (g.__omherSessionCalls ?? []) as Op[];
  return { ss, ops };
}

describe("a held restore", () => {
  it("restores everything the question does not list at once, and keeps the held rows' files meanwhile", async () => {
    const { ss, ops } = fresh();
    ss.hold(saved);
    ss.restore(rest);
    await flush();
    expect([...ss.held()]).toEqual(["s4", "s7"]);
    expect(ss.getState().list.map((r) => r.id).sort()).toEqual(["s2", "s9"]);
    // the boot's housekeeping keeps the held rows' files and history
    expect(ops().find((c) => c.op === "file.prune")?.keep).toEqual(expect.arrayContaining(["s2", "s9", "s4", "s7"]));
    expect(ops().find((c) => c.op === "history.prune")?.keep).toEqual(expect.arrayContaining(["s4", "s7"]));
    expect(ops().filter((c) => c.op === "start" || c.op === "chat.start")).toEqual([]);
  });

  it("the answer adds the chosen rows without pruning what came back at boot; the rest go as a closed row goes", async () => {
    const { ss, ops } = fresh();
    ss.hold(saved);
    ss.restore(rest);
    await flush();
    const before = ops().length;
    ss.restoreHeld([saved[1]]);
    await flush();
    expect(ss.getState().list.map((r) => r.id).sort()).toEqual(["s2", "s7", "s9"]);
    expect([...ss.held()]).toEqual(["s4"]);
    // what the add prunes keeps every listed row and the row still held
    for (const c of ops().slice(before).filter((c) => c.op === "file.prune" || c.op === "history.prune")) expect(c.keep).toEqual(expect.arrayContaining(["s2", "s7", "s9", "s4"]));
    // the unticked one goes: its history and its files, nothing else
    ss.dropHeld(["s4"]);
    await flush();
    expect(ss.held().size).toBe(0);
    const after = ops().slice(before);
    expect(after.filter((c) => c.op === "history.remove").map((c) => c.key)).toEqual(["s4"]);
    expect(after.filter((c) => c.op === "file.remove").map((c) => c.session)).toEqual(["s4"]);
    expect(ss.getState().list.map((r) => r.id).sort()).toEqual(["s2", "s7", "s9"]);
  });

  it("a row made while held takes an id after the held ones and keeps its files through the answer", async () => {
    const { ss, ops } = fresh();
    ss.hold(saved);
    ss.restore([]);
    const made = ss.startTerminal("grok", "/w/new");
    expect(made).toBe("s8");
    ss.restoreHeld(saved);
    await flush();
    expect(ss.getState().list.map((r) => r.id).sort()).toEqual(["s4", "s7", "s8"]);
    const prunes = ops().filter((c) => c.op === "file.prune");
    expect(prunes.at(-1)?.keep).toEqual(expect.arrayContaining(["s4", "s7", "s8"]));
  });

  it("a list that is not empty is not restored over (as before)", async () => {
    const { ss } = fresh();
    ss.startTerminal("grok", "/w/new");
    ss.restore(saved);
    expect(ss.getState().list.map((r) => r.id)).toEqual(["s1"]);
  });
});
