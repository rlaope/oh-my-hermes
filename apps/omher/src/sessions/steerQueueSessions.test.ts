// steer queue sessions: a message sent while an agent chat's turn runs waits in omher. Which agents take a steer
// (pure), and the hold flow against a fake shell.
import { expect, test } from "vitest";
import { STEERS, steersOf } from "./controls";
import { createSessions } from "./sessions";
import { createStore, type BridgeLike } from "../state/store";
import type { ChatEvent, ChatInput, SessionHost } from "./host";

test("Steer is only for the agents with their own mid-turn input", () => {
  expect([...STEERS]).toEqual(["claude", "codex", "pi", "omp", "omo"]);
  for (const a of ["dsh", "opencode", "gemini", "omh"]) expect(steersOf(a)).toBe(false);
});

const bridge: BridgeLike = { connect: async () => undefined, onAny: () => () => {}, onStatus: () => () => {}, request: (async () => ({})) as BridgeLike["request"] };

async function setup(agent = "codex", failSends: string[] = [], interruptEnds = true) {
  (globalThis as { localStorage?: unknown }).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
  let sink: (e: ChatEvent) => void = () => {};
  const inputs: ChatInput[] = [];
  const host = {
    kind: "mock",
    reset: async () => {},
    agents: async () => [{ id: agent, label: agent, mode: "chat", path: `/bin/${agent}` }],
    home: async () => "/w",
    pickFolder: async () => null,
    chatStart: async (_a: string, _c: string, on: (e: ChatEvent) => void) => {
      sink = on;
      return 1;
    },
    chatInput: async (_id: number, i: ChatInput) => {
      inputs.push(i);
      if (i.kind === "send" && failSends.includes(i.text)) throw new Error("agent gone");
      if (i.kind === "send") sink({ event: "turn.start" });
      if (i.kind === "interrupt" && interruptEnds) sink({ event: "turn.end", outcome: "interrupted" });
    },
    chatClose: async () => {},
  } as unknown as SessionHost;
  const store = createStore(bridge);
  const ss = createSessions(host, () => store);
  await ss.loadAgents();
  const id = ss.draft(agent as never);
  ss.setDraft(id, { cwd: "/w/proj" });
  await ss.start(id, "first");
  const key = ss.chatKey(id)!;
  const chat = () => store.getState().chats[key]!;
  const row = (text: string) => chat().items.find((i) => i.kind === "user" && i.text === text) as { id: string; held?: boolean; wait?: string } | undefined;
  const tick = () => new Promise((r) => setTimeout(r, 5));
  return { ss, id, key, chat, row, inputs, end: (outcome = "done") => sink({ event: "turn.end", outcome }), emit: (e: ChatEvent) => sink(e), tick, store };
}

const sends = (inputs: ChatInput[]) => inputs.filter((i) => i.kind === "send").map((i) => (i as { text: string }).text);

test("a message sent mid-turn is held in omher, then goes out when the turn ends, one per turn", async () => {
  const t = await setup();
  await t.ss.send(t.id, "B");
  await t.ss.send(t.id, "C");
  expect(sends(t.inputs)).toEqual(["first"]);
  expect(t.row("B")).toMatchObject({ held: true, wait: "queued" });
  t.end();
  await t.tick();
  expect(sends(t.inputs)).toEqual(["first", "B"]);
  expect(t.row("B")?.held).toBeUndefined();
  expect(t.row("B")?.wait).toBeUndefined();
  expect(t.row("C")?.held).toBe(true);
  t.end();
  await t.tick();
  expect(sends(t.inputs)).toEqual(["first", "B", "C"]);
});

test("Stop throws away what waited, as the agents do", async () => {
  const t = await setup();
  await t.ss.send(t.id, "B");
  await t.ss.interrupt(t.id);
  await t.tick();
  expect(sends(t.inputs)).toEqual(["first"]);
  expect(t.row("B")).toMatchObject({ wait: "dropped" });
  expect(t.chat().queue ?? []).toEqual([]);
});

test("M4: a held message whose send fails is marked, and the next one still goes out", async () => {
  const t = await setup("codex", ["B"]);
  await t.ss.send(t.id, "B");
  await t.ss.send(t.id, "C");
  t.end();
  await t.tick();
  await t.tick();
  expect(sends(t.inputs)).toEqual(["first", "B", "C"]);
  expect(t.row("B")).toMatchObject({ error: "agent gone" });
  expect(t.row("C")?.held).toBeUndefined();
  expect(t.chat().queue ?? []).toEqual([]);
});
