// Canonical chat reset (`chat.reset`, `/new`, `/reset`, `/clear`) and `/undo` (`rewound` with `turns`) state + UI (#3575).
import { testBot } from "./__fixtures__/bridge";
import { afterEach, describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createStore, getStore, type BridgeLike } from "./store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { SessionToolsBar } from "../chat/parts/SessionToolsBar";

const T0 = 1_800_000_000_000;

const BOT: Bot = testBot({ is_default: true });

function fake() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        case "bots.list":
          return { bots: [BOT] };
        case "chat.open":
          return {
            session_id: "s-kami",
            messages: [
              { id: "m1", role: "user", text: "first", ts: 10 },
              { id: "m2", role: "assistant", text: "reply 1", ts: 11 },
              { id: "m3", role: "user", text: "second", ts: 12 },
              { id: "m4", role: "assistant", text: "reply 2", ts: 13 },
            ],
            running: false,
            model: "m",
            provider: "p",
            reasoning: "high",
          };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "chat.send": {
          const text = String(params.text ?? "").trim();
          if (/^\/(?:new|reset|clear)(?:\s|$)/i.test(text)) {
            anyH?.({
              event: "chat.reset",
              bot: String(params.bot),
              ...(params.session ? { session: String(params.session) } : {}),
              session_id: "s-kami",
              target_session_id: "child-1",
              previous_target_session_id: "s-kami",
            });
            return { input_id: "i-reset", reset: true, session_id: "s-kami", target_session_id: "child-1" };
          }
          if (/^\/undo(?:\s|$)/i.test(text)) {
            anyH?.({
              event: "rewound",
              bot: String(params.bot),
              ...(params.session ? { session: String(params.session) } : {}),
              turns: 1,
              text: "Undid 1 turn (2 message(s)).",
            });
            return { input_id: "i-undo", rewound: true };
          }
          return { input_id: "i-msg" };
        }
        case "chat.reset": {
          anyH?.({
            event: "chat.reset",
            bot: String(params.bot),
            ...(params.session ? { session: String(params.session) } : {}),
            session_id: "s-kami",
            target_session_id: "child-direct",
            previous_target_session_id: "s-kami",
          });
          return { session_id: "s-kami", target_session_id: "child-direct", previous_target_session_id: "s-kami" };
        }
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return {
    bridge,
    calls,
    emit: (ev: BridgeEvent) => anyH!(ev),
    ops: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params),
  };
}

describe("canonical chat.reset and /undo state handling (#3575)", () => {
  it("clears the timeline, optimistic /new bubble, suggestion, btw, and bumps resetSeq on /new", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();

    // Seed a btw answer and an official suggestion for an admitted, completed turn.
    f.emit({ event: "btw.answer", bot: "kami", task_id: "b1", question: "q", text: "a", error: "" });
    f.emit({ event: "turn.start", bot: "kami", admission_key: "legacy-submit" });
    f.emit({ event: "turn.end", bot: "kami", outcome: "done", suggestion: { text: "legacy", source: "hermes" } });
    expect(store.getState().chats.kami!.suggestion).toBeUndefined();
    f.emit({ event: "turn.start", bot: "kami", admission_key: "reset-submit" });
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    const official = { event: "prompt.suggestion", bot: "kami", text: "keep going", turn_id: "reset-screen-turn", admission_key: "reset-submit" } as const;
    f.emit(official);
    expect(store.getState().chats.kami!.items.some((i) => i.kind === "user" && i.text === "first")).toBe(true);
    expect(store.getState().chats.kami!.btw?.text).toBe("a");
    expect(store.getState().chats.kami!.suggestion).toBe("keep going");

    await store.actions.send("/new");
    const chat = store.getState().chats.kami!;
    expect(chat.items).toHaveLength(1);
    expect(chat.items[0].kind).toBe("system");
    expect((chat.items[0] as { text: string }).text).toBe("Started a fresh conversation.");
    expect(chat.btw).toBeUndefined();
    expect(chat.suggestion).toBeUndefined();
    expect(chat.turn).toBeNull();
    expect(chat.lastTurn).toBeNull();
    expect(chat.resetSeq).toBe(1);
    f.emit(official);
    expect(store.getState().chats.kami!.suggestion).toBeUndefined();
    expect(f.ops("chat.send").map((p) => p.text)).toEqual(["/new"]);
  });

  it("exposes chatReset action sending canonical chat.reset op for main chat and threads", async () => {
    const f = fake();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();

    const res = await store.actions.chatReset("kami");
    expect(res.target_session_id).toBe("child-direct");
    expect(f.ops("chat.reset")).toEqual([{ bot: "kami" }]);
    expect(store.getState().chats.kami!.resetSeq).toBe(1);

    await store.actions.chatReset("kami", "th-1");
    expect(f.ops("chat.reset")[1]).toEqual({ bot: "kami", session: "th-1" });
  });

  it("rewinds the optimistic /undo bubble plus N turns and preserves bare ACP rewound behavior", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();

    await store.actions.send("/undo");
    const items = store.getState().chats.kami!.items;
    expect(items.filter((i) => i.kind === "user").map((i) => (i as { text: string }).text)).toEqual(["first"]);
    expect(items.filter((i) => i.kind === "assistant").map((i) => (i as { text: string }).text)).toEqual(["reply 1"]);
    const sys = items.at(-1);
    expect(sys?.kind).toBe("system");
    expect((sys as { text: string }).text).toBe("Undid 1 turn (2 message(s)).");

    // Bare ACP rewound (without `turns`) still drops the last user turn cleanly
    f.emit({ event: "rewound", bot: "kami" });
    expect(store.getState().chats.kami!.items).toEqual([]);
  });

  it("preserves messages queued behind /new and delivers them into the fresh session", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();

    // A turn is running; user queues `/new` followed by the first prompt for the new session
    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.send("/new");
    await store.actions.send("fresh follow-up");
    expect(store.getState().chats.kami!.queue).toHaveLength(2);

    // Running turn finishes -> `/new` flushes first, resets, then `fresh follow-up` flushes automatically
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    await new Promise((r) => setTimeout(r, 20));
    expect(f.ops("chat.send").map((p) => p.text)).toEqual(["/new", "fresh follow-up"]);
    const chat = store.getState().chats.kami!;
    expect(chat.items.some((i) => i.kind === "system" && i.text === "Started a fresh conversation.")).toBe(true);
    expect(chat.items.some((i) => i.kind === "user" && i.text === "fresh follow-up")).toBe(true);
  });

  it("preserves messages queued behind /undo without wedging pendingTurn", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();

    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.send("/undo");
    await store.actions.send("retry differently");
    expect(store.getState().chats.kami!.queue).toHaveLength(2);

    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    await new Promise((r) => setTimeout(r, 20));
    expect(f.ops("chat.send").map((p) => p.text)).toEqual(["/undo", "retry differently"]);
    const chat = store.getState().chats.kami!;
    const users = chat.items.filter((i) => i.kind === "user").map((i) => (i as { text: string }).text);
    // "second" was rewound; "first" and queued "retry differently" remain
    expect(users).toEqual(["first", "retry differently"]);
  });

  afterEach(() => {
    getStore().dispatch({ type: "chat.forget", bot: BOT.name });
  });

  it("renders a native New chat button in SessionToolsBar and disables it while a turn runs", () => {
    const store = getStore();
    store.dispatch({ type: "chat.forget", bot: BOT.name });
    const idleHtml = renderToStaticMarkup(<SessionToolsBar bot={BOT} inline />);
    expect(idleHtml).toContain('data-testid="sess-reset-btn"');
    expect(idleHtml).toContain("New chat");
    expect(idleHtml).not.toMatch(/disabled=""[^>]*data-testid="sess-reset-btn"/);

    store.dispatch({ type: "event", ev: { event: "turn.start", bot: BOT.name }, now: T0 });
    const busyHtml = renderToStaticMarkup(<SessionToolsBar bot={BOT} inline />);
    expect(busyHtml).toMatch(/disabled=""[^>]*data-testid="sess-reset-btn"/);
  });
});
