// The folder a thread runs in reaches its row: a restored row listed without one (a thread this bridge has not
// attached yet) takes the cwd `thread.open` returns, so the terminal panel's next tab starts there.
import { afterEach, describe, expect, it, vi } from "vitest";
import { noteServerMode } from "../app/remote";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { createStore, initialState, type BridgeLike } from "../state/store";
import { threadFolderHere } from "./folder";
import type { ThreadRow } from "./types";

afterEach(() => noteServerMode({ mode: "local" }));

function bridgeWith(listed: string, opened: string): BridgeLike {
  const row = { thread: "t1", title: "restored", cwd: listed, started_at: 1, running: false, needs: false, message_count: 2 };
  return {
    connect() {},
    onAny: () => () => {},
    onStatus: () => () => {},
    async request(op: string) {
      if (op === "thread.list") return { threads: [row] };
      if (op === "thread.open")
        return { thread: "t1", session_id: "t1", title: "restored", cwd: opened, messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
      throw new Error(`unexpected ${op}`);
    },
  } as unknown as BridgeLike;
}

describe("a restored thread's folder", () => {
  it("is the cwd thread.open returns when the list had none", async () => {
    const st = createStore(bridgeWith("", "/work/restored"));
    await st.actions.loadThreads("kami");
    expect(st.getState().threads.kami[0].cwd).toBe("");
    await st.actions.openThread("kami", "t1");
    expect(st.getState().threads.kami[0].cwd).toBe("/work/restored");
    // the bridge lists it again (a thread event, a reconnect) still without a folder: the row keeps the one it learned
    await st.actions.loadThreads("kami");
    expect(st.getState().threads.kami[0].cwd).toBe("/work/restored");
  });

  it("an open that names no folder keeps the one the list gave", async () => {
    const st = createStore(bridgeWith("/work/listed", ""));
    await st.actions.loadThreads("kami");
    await st.actions.openThread("kami", "t1");
    expect(st.getState().threads.kami[0].cwd).toBe("/work/listed");
  });
});

// BOUNDARY rule 31: the folder a thread of a bot on another computer runs in is a path over there. This computer's
// bridge drops it; the page keeps none either, and starts nothing in one.
describe("a thread of a bot on another computer", () => {
  const PEER: Bot = {
    name: "mac:mini", display_name: "Mini", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false,
    host: { kind: "ssh", peer: "mac", label: "Mac mini", host: "demo@host.example" },
  };
  const thread: ThreadRow = { thread: "t1", title: "x", cwd: "/home/demo/app", started_at: 1, running: false, needs: false, message_count: 0 };

  it("keeps no folder, whichever answer or event names one; a bot here keeps its own", async () => {
    let emit: ((e: BridgeEvent) => void) | null = null;
    const asked: { op: string; bot: unknown }[] = [];
    const st = createStore({
      connect: async () => {},
      onAny: (h) => ((emit = h), () => {}),
      onStatus: () => () => {},
      request: (async (op: string, params: Record<string, unknown>) => {
        asked.push({ op, bot: params.bot });
        if (op === "bots.list") return { bots: [{ ...PEER, name: "kami", is_default: true, host: undefined }, PEER] };
        if (op === "chat.open") return { session_id: "s", messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
        if (op === "thread.list") return { threads: [] };
        if (op === "thread.create" || op === "thread.open") return { ...thread, session_id: "t1", messages: [], model: "m", provider: "p", reasoning: "high" };
        return {};
      }) as BridgeLike["request"],
    });
    await st.actions.init();
    await vi.waitFor(() => expect(st.getState().bots).toHaveLength(2));
    const cwds = (bot: string) => (st.getState().threads[bot] ?? []).map((r) => r.cwd);
    for (const [bot, want] of [["kami", "/home/demo/app"], ["mac:mini", ""]] as const) {
      const before = asked.length;
      emit!({ event: "thread.split", bot, thread: "t1", title: "x", message: "1", cwd: "/home/demo/app" } as unknown as BridgeEvent);
      expect(cwds(bot)).toEqual([want]);
      // its project still groups it in Spaces, from that bot's own list
      expect(asked.slice(before)).toContainEqual({ op: "projects.list", bot });
      emit!({ event: "thread.moved", bot, thread: "t1", cwd: "/home/demo/app" } as unknown as BridgeEvent);
      expect(cwds(bot)).toEqual([want]);
      if (bot === "mac:mini") {
        // `_peer_event` strips `cwd` on the wire, so `thread.moved` arrives with `cwd` omitted.
        emit!({ event: "thread.moved", bot, thread: "t1" } as unknown as BridgeEvent);
        expect(cwds(bot)).toEqual([""]);
      }
      st.dispatch({ type: "threads", bot, threads: [thread] });
      expect(cwds(bot)).toEqual([want]);
      await st.actions.openThread(bot, "t1");
      expect(cwds(bot)).toEqual([want]);
      st.dispatch({ type: "thread.gone", bot, thread: "t1" });
      await st.actions.newThread(bot);
      expect(cwds(bot)).toEqual([want]);
    }
  });

  it("gives a new terminal no folder, nor does a server's thread in remote-only mode", () => {
    const state = { ...initialState(), bots: [{ ...PEER, name: "kami", host: undefined }, PEER], threads: { kami: [thread], "mac:mini": [thread] } };
    expect(threadFolderHere(state, "kami", "t1")).toBe("/home/demo/app");
    expect(threadFolderHere(state, "kami", "t2")).toBeNull();
    expect(threadFolderHere(state, "kami", null)).toBeNull();
    // even a row that somehow holds one
    expect(threadFolderHere(state, "mac:mini", "t1")).toBeNull();
    noteServerMode({ mode: "remote", host: "demo@host.example" });
    expect(threadFolderHere(state, "kami", "t1")).toBeNull();
  });
});
