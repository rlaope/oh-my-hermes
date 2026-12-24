// Which message a "Send this to <thread>?" card is about. A bot can answer with the `omher-thread-route` block alone:
// no `message` event comes, so there is no answer row to look above, and the card took the chat's last message. That
// was the one still waiting behind the turn: picture B went to the thread the bot had named for A. The bridge now names
// the message (`input_id`, `admission_key`, as `chat.send` answered it); an older bridge on another computer names
// none, and then a message that has not reached the bot is never the one.
import { describe, expect, it, vi } from "vitest";
import { createStore, type BridgeLike, type MessageItem, type OutFile, type ThreadRouteItem } from "./store";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { threadKey } from "../threads/types";

const TH = "th-og";
const HOST: Bot["host"] = { kind: "ssh", peer: "mac", label: "Mac mini", host: "demo@host.example" };
const png = (name: string): OutFile => ({ name, size: 8, kind: "image", attach: "image", url: null, read: async () => `bytes-of-${name}` });

async function fixture(bot: string, saved: unknown[] = [], running = false) {
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  let anyH: ((e: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  let sends = 0;
  const hold = { sends: false }; // while true, `chat.send` does not answer
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h: (e: BridgeEvent) => void) => ((anyH = h), () => {}),
    onStatus: (h: (s: BridgeStatus) => void) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        case "bots.list":
          return { bots: [{ name: bot, display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false, ...(bot.includes(":") ? { host: HOST } : {}) }] };
        case "chat.open":
          return { session_id: "s-main", messages: saved, running, lost: [], model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [{ thread: TH, title: "OG 502", cwd: "", started_at: 1, running: false, needs: false, message_count: 2, last: 1 }] };
        case "thread.open":
          return { thread: TH, session_id: TH, title: "OG 502", cwd: "", running: false, messages: [] };
        case "chat.attach":
          return { kind: "image", name: params.name, text: `[User attached image: ${params.name}]`, ref_text: "", attachment_id: `aid-${params.name}` };
        case "chat.send":
          await vi.waitFor(() => expect(hold.sends).toBe(false));
          sends += 1;
          return { input_id: `i-${sends}`, admission_key: `k-${sends}` };
        case "chat.steer":
          return { status: "queued" };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  // the main chat is read and the thread is listed: a route to it can be asked
  await vi.waitFor(() => {
    expect(store.getState().chats[bot]?.loaded).toBe(true);
    expect(store.getState().threads[bot]?.map((r) => r.thread)).toEqual([TH]);
  });
  const emit = (e: object) => anyH!({ bot, ...e } as unknown as BridgeEvent);
  const items = () => store.getState().chats[bot]!.items;
  return {
    store, emit, items, hold,
    users: () => items().filter((i): i is MessageItem => i.kind === "user"),
    card: () => items().find((i): i is ThreadRouteItem => i.kind === "threadRoute"),
    params: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params),
    /** The bot answered with the block alone: its answer row never comes. */
    route: (named: object = {}) => emit({ event: "thread.route", thread: TH, title: "OG 502", message: "no-such-row", ...named }),
  };
}

for (const bot of ["kami", "mac:mini"]) {
  describe(`a route card of ${bot}`, () => {
    it("is about the picture its turn answered, not the one queued in Hermes behind it", async () => {
      const f = await fixture(bot);
      await f.store.actions.sendWithFiles("look at A", [png("a.png")]);
      f.emit({ event: "turn.start", admission_key: "k-1" });
      await f.store.actions.sendWithFiles("look at B", [png("b.png")]);
      expect(f.users().map((i) => [i.text, i.inputId, !!i.waiting])).toEqual([["look at A", "i-1", false], ["look at B", "i-2", true]]);
      f.route({ input_id: "i-1", admission_key: "k-1" });
      expect(f.card()).toMatchObject({ text: "look at A", files: [{ name: "a.png" }] });
      // Send there moves A and its picture, never B's
      await f.store.actions.answerRoute(bot, f.card()!.id, "send");
      expect(f.params("chat.attach").filter((p) => p.session === TH)).toEqual([
        { bot, session: TH, kind: "image", name: "a.png", data_base64: "bytes-of-a.png" },
      ]);
      expect(f.params("chat.send").at(-1)).toMatchObject({ bot, session: TH, attachment_ids: ["aid-a.png"] });
      expect(f.store.getState().chats[threadKey(bot, TH)]!.items.filter((i) => i.kind === "user").map((i) => (i as MessageItem).text)).toEqual(["look at A"]);
    });

    it("is still about it when the next message's turn already started", async () => {
      const f = await fixture(bot);
      await f.store.actions.sendWithFiles("look at A", [png("a.png")]);
      f.emit({ event: "turn.start", admission_key: "k-1" });
      await f.store.actions.sendWithFiles("look at B", [png("b.png")]);
      f.emit({ event: "turn.end", outcome: "done" });
      f.emit({ event: "turn.start", admission_key: "k-2" });
      expect(f.users().some((i) => i.waiting)).toBe(false);
      f.route({ input_id: "i-1", admission_key: "k-1" });
      expect(f.card()).toMatchObject({ text: "look at A", files: [{ name: "a.png" }] });
    });

    it("without a name from an older bridge, never takes a message that has not reached the bot", async () => {
      const queued = await fixture(bot);
      await queued.store.actions.sendWithFiles("look at A", [png("a.png")]);
      queued.emit({ event: "turn.start" });
      await queued.store.actions.sendWithFiles("look at B", [png("b.png")]); // in Hermes' queue
      queued.route();
      expect(queued.card()).toMatchObject({ text: "look at A", files: [{ name: "a.png" }] });

      const held = await fixture(bot);
      await held.store.actions.sendWithFiles("look at A", [png("a.png")]);
      held.emit({ event: "turn.start" });
      await held.store.actions.send("then B", { queue: true }); // held here until the turn ends
      expect(held.users().at(-1)).toMatchObject({ text: "then B", held: true });
      held.route();
      expect(held.card()).toMatchObject({ text: "look at A" });

      const next = await fixture(bot);
      await next.store.actions.sendWithFiles("look at A", [png("a.png")]);
      next.emit({ event: "turn.start" });
      await next.store.actions.send("then B", { queue: true });
      next.emit({ event: "turn.end", outcome: "done" }); // B goes out; its own turn has not started
      expect(next.users().at(-1)?.held).toBeUndefined();
      next.route();
      expect(next.card()).toMatchObject({ text: "look at A" });
    });

    it("asks nothing when only waiting or failed messages are left", async () => {
      const f = await fixture(bot);
      f.store.dispatch({ type: "local.user", bot, id: "w", text: "waiting in Hermes", now: 1, queued: true });
      f.store.dispatch({ type: "local.user", bot, id: "e", text: "never sent", now: 2 });
      f.store.dispatch({ type: "send.failed", bot, id: "e", error: "offline" });
      f.route();
      expect(f.card()).toBeUndefined();
    });
  });
}

describe("the message a route names", () => {
  const SAVED = [
    { id: "7", role: "user", text: "look at A", ts: 1, admission_key: "k-a" },
    { id: "q-adm", role: "user", text: "look at B", ts: 2, queued: true, admission_key: "k-b" },
  ];

  it("is found after a reload by its admission, which the saved row carries", async () => {
    const f = await fixture("kami", SAVED);
    f.route({ input_id: "i-gone", admission_key: "k-a" });
    expect(f.card()?.text).toBe("look at A");
  });

  it("is the steer the turn had read, by its own words, not a later one nor the send that started the turn", async () => {
    const f = await fixture("kami");
    await f.store.actions.sendWithFiles("look at A", [png("a.png")]);
    f.emit({ event: "turn.start", admission_key: "k-1" });
    for (const text of ["in the other thread", "and be quick"]) {
      await f.store.actions.sendTo("kami", text); // steered into the running turn
      await vi.waitFor(() => expect(f.users().at(-1)).toMatchObject({ text, steered: true }));
    }
    f.emit({ event: "steer.leftover", text: "" }); // Hermes read both
    f.route({ steer: "in the other thread", admission_key: "k-1" });
    expect(f.card()?.text).toBe("in the other thread");
    expect(f.card()).not.toHaveProperty("files"); // the picture was A's
  });

  it("is the send itself while its input is named, whatever was steered in after it", async () => {
    const f = await fixture("kami");
    await f.store.actions.sendTo("kami", "look at A");
    f.emit({ event: "turn.start", admission_key: "k-1" });
    await f.store.actions.sendTo("kami", "and be quick");
    await vi.waitFor(() => expect(f.users().at(-1)?.steered).toBe(true));
    f.route({ input_id: "i-1", admission_key: "k-1" });
    expect(f.card()?.text).toBe("look at A");
  });

  it("that no row here carries gets no card, and names that disagree get none either", async () => {
    const f = await fixture("kami");
    await f.store.actions.sendTo("kami", "look at A");
    f.emit({ event: "turn.start", admission_key: "k-1" });
    f.emit({ event: "turn.end", outcome: "done" });
    f.emit({ event: "turn.start", admission_key: "k-cron" }); // an automation's turn
    f.route({ admission_key: "k-cron" });
    expect(f.card()).toBeUndefined();
    f.emit({ event: "turn.end", outcome: "done" });
    await f.store.actions.sendTo("kami", "look at B");
    expect(f.users().map((i) => i.admissionKey)).toEqual(["k-1", "k-2"]);
    f.route({ input_id: "i-1", admission_key: "k-2" }); // A's input, B's admission
    f.route({ input_id: "i-9", admission_key: "k-1" }); // A's admission, an input that is not A's
    expect(f.card()).toBeUndefined();
  });

  it("is waited for while a send has not come back with its name, then asked about once", async () => {
    const f = await fixture("kami");
    f.hold.sends = true;
    const sending = f.store.actions.sendWithFiles("look at A", [png("a.png")]);
    await vi.waitFor(() => expect(f.users()).toHaveLength(1));
    f.emit({ event: "turn.start", admission_key: "k-1" });
    f.route({ input_id: "i-1", admission_key: "k-1" });
    f.emit({ event: "turn.end", outcome: "done" });
    expect(f.card()).toBeUndefined(); // no guess
    f.hold.sends = false;
    await sending;
    expect(f.card()).toMatchObject({ text: "look at A", files: [{ name: "a.png" }] });
    await f.store.actions.sendTo("kami", "look at B");
    expect(f.items().filter((i) => i.kind === "threadRoute")).toHaveLength(1);
  });

  it("is not the send on its way when the name turns out to be another turn's", async () => {
    const f = await fixture("kami");
    f.hold.sends = true;
    const sending = f.store.actions.sendTo("kami", "look at A");
    await vi.waitFor(() => expect(f.users()).toHaveLength(1));
    f.emit({ event: "turn.start", admission_key: "k-cron" });
    f.route({ admission_key: "k-cron" });
    f.hold.sends = false;
    await sending;
    expect(f.users()[0]?.admissionKey).toBe("k-1");
    expect(f.card()).toBeUndefined();
  });
});

// An older bridge on another computer names no message, and its card can come after the next turn already started.
describe("a late route without a name, once B's turn runs", () => {
  const BLOCK = `\`\`\`omher-thread-route {"thread": "${TH}"}\n\`\`\``;
  /** A answered with the block alone, B queued behind it with its own picture, B's turn started. */
  async function crossed(opts: { streamed?: boolean; answerId?: string } = {}) {
    const f = await fixture("mac:mini");
    await f.store.actions.sendWithFiles("look at A", [png("a.png")]);
    f.emit({ event: "turn.start" });
    if (opts.streamed) f.emit({ event: "delta", text: BLOCK });
    await f.store.actions.sendWithFiles("look at B", [png("b.png")]);
    f.emit({ event: "turn.end", outcome: "done", ...(opts.answerId ? { answer_id: opts.answerId } : {}) });
    f.emit({ event: "turn.start" });
    expect(f.users().some((i) => i.waiting)).toBe(false);
    return f;
  }

  it("asks nothing when either turn may have written it", async () => {
    const f = await crossed();
    f.route();
    expect(f.card()).toBeUndefined();
  });

  it("is about A when A's turn is known to have written it: it streamed the block, or ended on that answer", async () => {
    for (const [opts, message] of [[{ streamed: true }, "no-such-row"], [{ answerId: "230081" }, "230081"]] as const) {
      const f = await crossed(opts);
      f.route({ message });
      expect(f.card()).toMatchObject({ text: "look at A", files: [{ name: "a.png" }] });
    }
  });

  it("is about B when B's turn is: it streamed the block, or A's answer already came whole", async () => {
    const streamed = await crossed();
    streamed.emit({ event: "delta", text: BLOCK });
    streamed.route();
    expect(streamed.card()?.text).toBe("look at B");

    const f = await fixture("mac:mini");
    await f.store.actions.sendTo("mac:mini", "look at A");
    f.emit({ event: "turn.start" });
    f.emit({ event: "message", id: "m-1", text: "looked" });
    f.emit({ event: "turn.end", outcome: "done", answer_id: "m-1" });
    await f.store.actions.sendTo("mac:mini", "look at B");
    f.emit({ event: "turn.start" });
    f.route();
    expect(f.card()?.text).toBe("look at B");
  });

  it("is about the last saved message when the page opened on its running turn", async () => {
    const f = await fixture("mac:mini", [
      { id: "1", role: "user", text: "earlier", ts: 1 },
      { id: "2", role: "assistant", text: "done", ts: 2 },
      { id: "3", role: "user", text: "look at A", ts: 3 },
    ], true);
    expect(f.store.getState().chats["mac:mini"]!.turn).toBeTruthy();
    f.route();
    expect(f.card()?.text).toBe("look at A");
  });

  it("asks nothing for a turn no message started, or when two messages went out before it", async () => {
    const cron = await fixture("mac:mini");
    await cron.store.actions.sendTo("mac:mini", "look at A");
    cron.emit({ event: "turn.start" });
    cron.emit({ event: "message", id: "m-1", text: "looked" });
    cron.emit({ event: "turn.end", outcome: "done", answer_id: "m-1" });
    cron.emit({ event: "turn.start" });
    cron.route();
    expect(cron.card()).toBeUndefined();

    const two = await fixture("mac:mini");
    await two.store.actions.sendTo("mac:mini", "look at A");
    await two.store.actions.sendTo("mac:mini", "look at B");
    two.emit({ event: "turn.start" });
    two.route();
    expect(two.card()).toBeUndefined();
  });
});
