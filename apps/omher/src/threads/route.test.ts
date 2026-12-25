// `routedMessage` for a route card that names no message (an older bridge on another computer): the id of the answer it
// came with, and where one turn ends and the next begins, decide; what cannot be told apart asks about nothing.
import { describe, expect, it } from "vitest";
import type { BridgeEvent } from "../lib/protocol";
import { initialState, reduce, type Action, type AppState } from "../state/store";
import { routedMessage } from "./route";

const BOT = "mac:mini";
const TH = "th-og";
const BLOCK = `\`\`\`omher-thread-route {"thread": "${TH}"}\n\`\`\``;

/** A main chat played through the reducer, one action per call, a second apart. */
function chat() {
  let state: AppState = initialState();
  let now = 1_800_000_000_000;
  let sends = 0;
  const act = (a: Record<string, unknown>) => {
    state = reduce(state, { ...a, bot: BOT, now: (now += 1000) } as unknown as Action);
  };
  const ev = (event: string, fields: object = {}) => act({ type: "event", ev: { event, bot: BOT, ...fields } as unknown as BridgeEvent });
  return {
    act, ev,
    /** The person's message, taken by Hermes. */
    say(text: string, picture?: string) {
      const id = `local-${++sends}`;
      act({ type: "local.user", id, text, ...(picture ? { files: [{ name: picture, size: 1, kind: "image", url: null }] } : {}) });
      act({ type: "send.ok", id, inputId: `i-${sends}` });
    },
    /** What the card that comes with answer `message` is about; a card that is asked is drawn, as the store does. */
    route(message: string) {
      const said = routedMessage(state.chats[BOT]!, { event: "thread.route", bot: BOT, thread: TH, title: "OG 502", message });
      if (said && said !== "later")
        act({ type: "thread.note", message, item: { kind: "threadRoute", id: `route-${message}`, ts: now / 1000, bot: BOT, thread: TH, title: "OG 502", text: said.text, ...(said.turnId ? { turnId: said.turnId } : {}) } });
      return said && said !== "later" ? [said.text, ...(said.files ?? []).map((f) => f.name)] : said;
    },
  };
}

describe("the answer's id decides before what a turn streamed", () => {
  /** A streamed a bare block to the thread and ended; B, with its own picture, runs and streamed nothing. */
  function crossed(end: object) {
    const c = chat();
    c.say("look at A", "a.png");
    c.ev("turn.start");
    c.ev("delta", { text: BLOCK });
    c.ev("turn.end", { outcome: "done", ...end });
    c.say("look at B", "b.png");
    c.ev("turn.start");
    return c;
  }

  it("a card with another answer's id is not A's, though A streamed a block to the same thread", () => {
    const c = crossed({ answer_id: "101" });
    expect(c.route("101")).toEqual(["look at A", "a.png"]);
    expect(c.route("102")).toEqual(["look at B", "b.png"]);
    expect(crossed({ answer_id: "101" }).route("102")).toEqual(["look at B", "b.png"]); // A's own card never came
  });

  it("once A's card came, a second one is not A's either; with no id to tell whose, it asks nothing", () => {
    const c = crossed({});
    expect(c.route("x-1")).toEqual(["look at A", "a.png"]); // late: B already runs
    expect(c.route("x-2")).toBeNull();
  });

  it("a late card for A that arrived after B started does not suppress B's own card once B ends", () => {
    const c = crossed({});
    expect(c.route("x-1")).toEqual(["look at A", "a.png"]); // late: arrived after B started
    c.ev("turn.end", { outcome: "done" }); // B ends without answer_id
    expect(c.route("x-2")).toEqual(["look at B", "b.png"]);
    expect(c.route("x-3")).toBeNull();
  });

  it("a card with an id neither the running turn's answer nor the last one's has asks nothing", () => {
    const c = crossed({});
    c.ev("message", { id: "102", text: "looked at B" });
    expect(c.route("999")).toBeNull();
    c.ev("turn.end", { outcome: "done", answer_id: "102" });
    expect(c.route("999")).toBeNull();
    expect(c.route("102")).toEqual(["look at B", "b.png"]);
  });
});

describe("a card never reaches past its own turn", () => {
  /** The person's turn, answered; then a turn of the bot's own that says something, with a block. */
  function background() {
    const c = chat();
    c.say("look at A", "a.png");
    c.ev("turn.start");
    c.ev("message", { id: "101", text: "looked" });
    c.ev("turn.end", { outcome: "done", answer_id: "101" });
    c.ev("turn.start");
    c.ev("message", { id: "102", text: "nightly is red" });
    return c;
  }

  it("a background turn with an answer of its own asks nothing, while it runs and after", () => {
    const c = background();
    expect(c.route("102")).toBeNull();
    c.ev("turn.end", { outcome: "done", answer_id: "102" });
    expect(c.route("102")).toBeNull();
    // the person's own turn still finds its message, also once later turns are below it
    expect(c.route("101")).toEqual(["look at A", "a.png"]);
  });

  it("a steer into a background turn is what it answers, not one that came after the answer", () => {
    const c = background();
    c.act({ type: "local.user", id: "s1", text: "in that thread", held: true, steer: true });
    c.act({ type: "queue.steered", id: "s1", ok: true });
    c.ev("steer.leftover", { text: "" });
    expect(c.route("102")).toBeNull();

    const during = chat();
    during.ev("turn.start");
    during.act({ type: "local.user", id: "s1", text: "in that thread", held: true, steer: true });
    during.act({ type: "queue.steered", id: "s1", ok: true });
    during.ev("steer.leftover", { text: "" });
    during.ev("message", { id: "102", text: "ok" });
    expect(during.route("102")).toEqual(["in that thread"]);
  });

  it("in the person's own turn, too: the last steer before the answer, never one after it", () => {
    const c = chat();
    const steer = (id: string, text: string) => {
      c.act({ type: "local.user", id, text, held: true, steer: true });
      c.act({ type: "queue.steered", id, ok: true });
      c.ev("steer.leftover", { text: "" });
    };
    c.say("look at A", "a.png");
    c.ev("turn.start");
    steer("s1", "in that thread");
    c.ev("message", { id: "101", text: "ok" });
    steer("s2", "thanks");
    expect(c.route("101")).toEqual(["in that thread"]);
  });

  it("in a chat read back, too: only the message right above the answer, or above the turn found running", () => {
    const row = (id: string, role: "user" | "assistant", text: string) => ({ id, role, text, ts: Number(id) });
    const opened = (messages: object[], running = false) => {
      const c = chat();
      c.act({ type: "chat.opened", res: { session_id: "s", messages, running, lost: [], model: "m", provider: "p", reasoning: "" } });
      return c;
    };
    const saved = [row("1", "user", "look at A"), row("2", "assistant", "looked"), row("3", "assistant", "nightly is red")];
    expect(opened(saved).route("2")).toEqual(["look at A"]);
    expect(opened(saved).route("3")).toBeNull();
    expect(opened(saved).route("9")).toBeNull();
    expect(opened(saved, true).route("9")).toBeNull(); // the running turn is no answer to A
    expect(opened([...saved, row("4", "user", "look at B")], true).route("9")).toEqual(["look at B"]);
  });
});
