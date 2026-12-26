// A send whose answer never came: the request went out, then the link dropped or the bridge ran out of time. Hermes may
// have the message, so the row does not say "Not sent", a read of the chat settles it, and "Send again" reads first.
import { afterEach, describe, expect, it, vi } from "vitest";
import { createStore, type BridgeLike, type MessageItem, type Store } from "./store";
import type { BridgeStatus } from "../lib/bridge";

type Answer = "ok" | "lost" | { code: string; message: string; sent?: boolean };

/** One bot whose Hermes keeps what it takes. */
interface FakeHermes {
  bridge: BridgeLike;
  sends: string[];
  /** The next `chat.send`: whether the message arrives, and what comes back. */
  next: { takes: boolean; answer: Answer };
  readFails: boolean;
  /** Reads of the chat that were asked for. */
  reads: number;
  linkDrops(): void;
  linkBack(): void;
}

function fakeHermes(): FakeHermes {
  let status!: (s: BridgeStatus) => void;
  const history: { id: string; role: string; text: string; ts: number }[] = [];
  let drop!: (e: unknown) => void;
  const lost = new Promise<never>((_, reject) => (drop = reject)); // no Promise.withResolvers in the app's ES2022 lib
  const h: FakeHermes = {
    sends: [],
    next: { takes: true, answer: "ok" },
    readFails: false,
    reads: 0,
    linkDrops() {
      status("closed");
      drop({ code: "disconnected", message: "bridge connection lost" });
    },
    linkBack() {
      status("connecting");
      status("open");
    },
    bridge: {
      connect: async () => status("open"),
      onAny: () => () => {},
      onStatus: (fn) => ((status = fn), () => {}),
      request: (async (op: string, p: Record<string, unknown>) => {
        switch (op) {
          case "hello":
            return { bridge: "mock", version: "0", hermes: { home: "/h" } };
          case "bots.list":
            return { bots: [{ name: "a", display_name: "a", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false }] };
          case "chat.open":
            h.reads += 1;
            if (h.readFails) throw { code: "bot_offline", message: "a is offline" };
            return { session_id: "s", messages: [...history], running: false, model: "m", provider: "p", reasoning: "", lost: [] };
          case "chat.send": {
            h.sends.push(String(p.text));
            const { takes, answer } = h.next;
            if (takes) history.push({ id: `u${h.sends.length}`, role: "user", text: String(p.text), ts: Date.now() / 1000 });
            if (answer === "lost") return lost;
            if (answer !== "ok") throw answer;
            return { input_id: `i${h.sends.length}` };
          }
          case "thread.list":
            return { threads: [] };
          case "elsewhere.list":
            return { sessions: [] };
          case "routines.list":
            return { routines: [] };
          case "automations.list":
            return { automations: [] };
          case "models.options":
            return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
          default:
            return {};
        }
      }) as BridgeLike["request"],
    },
  };
  return h;
}

let open: Store | null = null;
afterEach(() => {
  open?.dispose();
  open = null;
});
const chat = (store: Store) => store.getState().chats.a;
const mine = (store: Store) => chat(store).items.filter((i): i is MessageItem => i.kind === "user");

async function start(h: FakeHermes): Promise<Store> {
  const store = createStore(h.bridge);
  open = store;
  await store.actions.init();
  await vi.waitFor(() => expect(chat(store)?.loaded).toBe(true));
  return store;
}
/** Sends `text` and drops the link before its answer. */
async function sendAndDrop(h: FakeHermes, store: Store, text: string) {
  h.next.answer = "lost";
  const before = h.sends.length;
  const sending = store.actions.send(text);
  await vi.waitFor(() => expect(h.sends).toHaveLength(before + 1));
  h.linkDrops();
  await sending;
}
/** The link is back and the chat was read again. */
async function linkBack(h: FakeHermes, store: Store) {
  expect(chat(store).stale).toBe(true);
  h.linkBack();
  await vi.waitFor(() => expect(chat(store).stale).toBe(false));
}

describe("a send whose answer never came", () => {
  it("is one plain message again once the chat is read and Hermes has it, and is sent once", async () => {
    const h = fakeHermes();
    const store = await start(h);
    await sendAndDrop(h, store, "Delete the old backups");
    expect(mine(store)).toMatchObject([{ text: "Delete the old backups", unsure: true, error: "bridge connection lost" }]);
    await linkBack(h, store);
    expect(mine(store)).toHaveLength(1);
    expect(mine(store)[0]).toMatchObject({ id: "u1", text: "Delete the old backups" });
    expect(mine(store)[0].error).toBeUndefined();
    expect(mine(store)[0].unsure).toBeUndefined();
    expect(h.sends).toEqual(["Delete the old backups"]);
  });

  it("pressed while the link is down, Send again puts nothing in the queue that would go out twice", async () => {
    const h = fakeHermes();
    const store = await start(h);
    await sendAndDrop(h, store, "Delete the old backups");
    await store.actions.retryMessage("a", mine(store)[0].id);
    expect(mine(store)[0].held).toBeUndefined();
    expect(chat(store).queue ?? []).toEqual([]);
    await linkBack(h, store);
    expect(chat(store).queue ?? []).toEqual([]);
    expect(mine(store)).toHaveLength(1);
    expect(h.sends).toEqual(["Delete the old backups"]);
  });

  it("Hermes never took it: the row stays, and Send again sends it once", async () => {
    const h = fakeHermes();
    const store = await start(h);
    h.next.takes = false;
    await sendAndDrop(h, store, "hi");
    await linkBack(h, store);
    expect(mine(store)).toMatchObject([{ text: "hi", unsure: true }]);
    h.next = { takes: true, answer: "ok" };
    await store.actions.retryMessage("a", mine(store)[0].id);
    await vi.waitFor(() => expect(h.sends).toEqual(["hi", "hi"]));
    expect(mine(store)).toHaveLength(1);
    expect(mine(store)[0].error).toBeUndefined();
  });

  it("the bridge ran out of time with the link up: the chat is read at once and settles the row", async () => {
    const h = fakeHermes();
    const store = await start(h);
    h.next.answer = { code: "timeout", message: "the gateway did not answer in time" };
    await store.actions.send("hi");
    await vi.waitFor(() => expect(mine(store)).toMatchObject([{ id: "u1", text: "hi" }]));
    expect(mine(store)[0].error).toBeUndefined();
  });

  it("a read that fails proves nothing: Send again sends nothing", async () => {
    const h = fakeHermes();
    const store = await start(h);
    h.readFails = true;
    h.next.answer = { code: "timeout", message: "the gateway did not answer in time" };
    const reads = h.reads;
    await store.actions.send("hi");
    await vi.waitFor(() => expect(chat(store).openError).toBe("a is offline"));
    await store.actions.retryMessage("a", mine(store)[0].id);
    expect(h.reads).toBeGreaterThan(reads);
    expect(chat(store).queue ?? []).toEqual([]);
    expect(h.sends).toEqual(["hi"]);
    expect(mine(store)).toMatchObject([{ text: "hi", unsure: true }]);
  });

  it.each([
    { code: "gateway_error", message: "no such model" },
    { code: "disconnected", message: "bridge is not connected", sent: false },
  ])("$message: still Not sent, and sent again without a read", async (answer) => {
    const h = fakeHermes();
    const store = await start(h);
    h.next = { takes: false, answer };
    await store.actions.send("hi");
    expect(mine(store)).toMatchObject([{ error: answer.message }]);
    expect(mine(store)[0].unsure).toBeUndefined();
    h.next.answer = "ok";
    const reads = h.reads;
    await store.actions.retryMessage("a", mine(store)[0].id);
    await vi.waitFor(() => expect(h.sends).toEqual(["hi", "hi"]));
    expect(h.reads).toBe(reads);
  });

  it("an earlier message with the same words is not taken for the lost one", async () => {
    const h = fakeHermes();
    const store = await start(h);
    await store.actions.send("go on");
    h.next.takes = false;
    await sendAndDrop(h, store, "go on");
    await linkBack(h, store);
    expect(mine(store).map((i) => [i.text, !!i.unsure])).toEqual([["go on", false], ["go on", true]]);
  });
});
