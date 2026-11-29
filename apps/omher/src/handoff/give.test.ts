// Give to <bot> on a handoff card (rule 58) through the store: the answer goes as plain text on both paths, a main
// chat's and a thread's, so a skill token in the other bot's answer never becomes a command, and a Reply chip the
// person left set stays theirs.
import { describe, expect, it, vi } from "vitest";
import { createStore, givenRow, heldDrafts, heldGiven, type BridgeLike, type HandoffItem } from "../state/store";
import { getDraft } from "../app/drafts";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { en } from "../i18n/en";
import { ja } from "../i18n/ja";
import { ko } from "../i18n/ko";
import { zh } from "../i18n/zh";

const T0 = 1_800_000_000_000;
const tick = () => new Promise((r) => setTimeout(r, 0));

function fake() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, any> }[] = [];
  let refuse = false;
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
          return { bots: ["kami", "friren"].map((name) => ({ name, display_name: name === "kami" ? "Kami" : "Friren", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false })) };
        case "chat.open":
          return { session_id: `s-${params.bot}`, messages: [{ id: "a1", role: "assistant", text: "Retry three times.", ts: T0 / 1000 - 60 }], running: false, model: "m", provider: "p", reasoning: "high" };
        case "thread.create":
          return { thread: "th1", title: params.title ?? "", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 };
        case "skills.list":
          return { skills: [{ name: "deploy", description: "ship it", category: "" }] };
        case "chat.steer":
          return { status: "rejected" };
        case "chat.send":
          if (refuse) throw { code: "bot_offline", message: "bot is offline" };
          return { input_id: "i" };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "models.options":
          return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return { bridge, calls, emit: (ev: BridgeEvent) => anyH!(ev), refuse: (v: boolean) => (refuse = v) };
}

/** Kami's answer `a1` in chat `chat` handed to Friren's thread th1, whose turn answered `answer`: the card is done. */
async function doneCard(answer: string, chat = "kami") {
  const f = fake();
  let clock = T0;
  const store = createStore(f.bridge, { now: () => (clock += 10) });
  await store.actions.init();
  await store.actions.skills("kami");
  if (chat !== "kami") store.dispatch({ type: "chat.opened", bot: chat, res: { session_id: "k1", messages: [{ id: "a1", role: "assistant", text: "Retry three times.", ts: T0 / 1000 - 60 }], running: false, model: "m", provider: "p", reasoning: "" }, now: T0 });
  await store.actions.startTaskThread("friren", "From Kami: x", "Handoff from omher: …", { chat, message: "a1" });
  f.emit({ event: "turn.start", bot: "friren", session: "th1" });
  f.emit({ event: "message", bot: "friren", session: "th1", id: "f1", text: answer });
  f.emit({ event: "turn.end", bot: "friren", session: "th1", outcome: "done" });
  const card = () => store.getState().chats[chat].items.find((i): i is HandoffItem => i.kind === "handoff")!;
  expect(card().phase).toBe("done");
  const sends = () => f.calls.filter((c) => c.op === "chat.send" && c.params.bot === "kami").map((c) => c.params);
  return { f, store, card, sends };
}

describe("the handoff strings", () => {
  it("Give reads as giving back, never as the chip's hand to, and a thread is the app's own word for one", () => {
    for (const [lang, d] of Object.entries({ en, ko, ja, zh })) {
      expect(d["handoff.give"], lang).not.toBe(d["handoff.chip"]);
      expect(d["handoff.give"], lang).not.toBe(d["handoff.action"]);
    }
    expect(ja["handoff.give"]).toBe("{bot} に返す");
    expect(zh["handoff.give"]).toBe("交回 {bot}");
    const zhHandoff = Object.entries(zh).filter(([k]) => k.startsWith("handoff."));
    expect(zhHandoff.filter(([, v]) => v.includes("话题"))).toEqual([]);
    expect(zh["thread.untitled"]).toContain("线程");
    expect(zh["handoff.open"]).toContain("线程");
    // a bot's name may already end in 봇: the ko line never appends one after it
    expect(ko["handoff.pickGone"]).not.toMatch(/\{bot\}\s*봇/);
    // the line after a reload: the name, or none in the nameless form
    for (const [lang, d] of Object.entries({ en, ko, ja, zh })) {
      expect(d["handoff.dropped"], lang).toContain("{bot}");
      expect(d["handoff.droppedAny"], lang).not.toContain("{bot}");
    }
  });
});

describe("Give to <bot>", () => {
  it("a main chat: the wire is the plain text, a $skill in the answer is not hoisted, and the Reply chip stays set", async () => {
    const { store, card, sends } = await doneCard("$deploy now, then check the logs.");
    const chip = { session_id: "slack-1", source: "slack", place: "#og-dev", kind: "thread" as const };
    store.actions.setReplyTo(chip, "kami");
    await store.actions.handoffGive("kami", card().id);
    expect(sends()).toEqual([{ bot: "kami", text: "Answer from Friren:\n\n$deploy now, then check the logs." }]);
    expect(store.getState().replyTo.kami).toEqual(chip);
    const row = store.getState().chats.kami.items.find((i) => i.kind === "user" && i.text.startsWith("Answer from Friren:"));
    expect(row).toMatchObject({ kind: "user" });
    expect(row && "sent" in row ? row.sent : undefined).toBeUndefined();
    expect(card().given).toBe(row?.id);
  });

  it("a thread: the same plain text, with the thread as session", async () => {
    const { store, card, sends } = await doneCard("$deploy it.", "fold:kami:k1");
    await store.actions.handoffGive("fold:kami:k1", card().id);
    expect(sends()).toEqual([{ bot: "kami", session: "k1", text: "Answer from Friren:\n\n$deploy it." }]);
    expect(card().given).toBeTruthy();
  });

  it("a busy chat: steered in as a typed message, held when Hermes refuses the steer; deleting that row offers Give again", async () => {
    const { f, store, card, sends } = await doneCard("$deploy now.");
    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.handoffGive("kami", card().id);
    await tick();
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params.text)).toEqual(["Answer from Friren:\n\n$deploy now."]);
    expect(sends()).toEqual([]);
    const row = card().given!;
    expect(store.getState().chats.kami.queue).toEqual([row]);
    store.actions.queueDelete(row, "kami");
    expect(card().given).toBeUndefined();
    expect(sends()).toEqual([]);
  });

  it("a held Give has no Edit and never reaches the message box: it goes as the plain text Give made", async () => {
    const { f, store, card, sends } = await doneCard("$deploy now.");
    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.handoffGive("kami", card().id);
    await tick();
    const row = card().given!;
    expect(store.getState().chats.kami.queue).toEqual([row]);
    expect(givenRow(store.getState().chats.kami, row)).toBe(true);
    // Edit does nothing: the row waits, Give stays given, the box stays as the person left it
    store.actions.queueEdit(row, "kami");
    expect(store.getState().chats.kami.queue).toEqual([row]);
    expect(card().given).toBe(row);
    expect(getDraft("kami")).toBe("");
    // a reload puts no held Give back in the box (its card is gone after it); a typed held message is
    store.actions.send("and typed by me");
    expect(heldDrafts(store.getState(), {})).toEqual({ kami: "and typed by me" });
    // what the reload drops is said once after it, in that chat (resumeBoot.ts saves this, then dispatches given.dropped)
    expect(heldGiven(store.getState())).toEqual({ kami: "Friren" });
    // Send now: once the turn ends it goes as Give made it, no `$deploy` hoisted to a leading `/deploy`
    await store.actions.queueSendNow(row, "kami");
    f.emit({ event: "turn.end", bot: "kami", outcome: "interrupted" });
    await tick();
    await tick();
    expect(sends()[0]).toEqual({ bot: "kami", text: "Answer from Friren:\n\n$deploy now.", queued: true });
    expect(card().given).toBe(row);
  });

  it("after a reload, each chat that held a given answer says once that it was not sent; a bot no longer listed says nothing", async () => {
    const { store } = await doneCard("Five seconds.");
    const lines = (key: string) => store.getState().chats[key]?.items.filter((i) => i.kind === "system").map((i) => (i.kind === "system" ? i.text : "")) ?? [];
    store.dispatch({ type: "given.dropped", given: { kami: "Friren", "fold:kami:k1": "", ghost: "Friren" }, now: T0 + 99 });
    expect(lines("kami")).toEqual([en["handoff.dropped"].replaceAll("{bot}", "Friren")]);
    expect(lines("fold:kami:k1")).toEqual([en["handoff.droppedAny"]]);
    expect(store.getState().chats.ghost).toBeUndefined();
    // a sent or deleted Give is not waiting: nothing to say at the next reload
    expect(heldGiven(store.getState())).toEqual({});
  });

  it("a refused send offers Give again", async () => {
    const { f, store, card } = await doneCard("Five seconds.");
    f.refuse(true);
    await store.actions.handoffGive("kami", card().id);
    await tick();
    expect(card().given).toBeUndefined();
    f.refuse(false);
    await store.actions.handoffGive("kami", card().id);
    expect(card().given).toBeTruthy();
  });
});

describe("Hand over", () => {
  it("a first turn that starts long after the send (Hermes builds the thread's agent on its first prompt) leaves the card working", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();
    vi.useFakeTimers();
    try {
      await store.actions.startTaskThread("friren", "From Kami: x", "Handoff from omher: …", { chat: "kami", message: "a1" });
      const card = () => store.getState().chats.kami.items.find((i): i is HandoffItem => i.kind === "handoff")!;
      // a cold build with MCP discovery: Hermes sends message.start (the bridge's turn.start) only once the agent exists
      vi.advanceTimersByTime(60_000);
      expect(card().phase).toBe("working");
      f.emit({ event: "turn.start", bot: "friren", session: "th1" });
      f.emit({ event: "message", bot: "friren", session: "th1", id: "f1", text: "Five seconds." });
      f.emit({ event: "turn.end", bot: "friren", session: "th1", outcome: "done" });
      expect(card()).toMatchObject({ phase: "done", answer: "Five seconds." });
    } finally {
      vi.useRealTimers();
    }
  });

  it("the bot it was handed to goes offline before the turn starts: the card stops, the bot's only event then", async () => {
    const f = fake();
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();
    await store.actions.startTaskThread("friren", "From Kami: x", "Handoff from omher: …", { chat: "kami", message: "a1" });
    const card = () => store.getState().chats.kami.items.find((i): i is HandoffItem => i.kind === "handoff")!;
    f.emit({ event: "bot.status", bot: "kami", status: "offline", running: false });
    expect(card().phase).toBe("working");
    f.emit({ event: "bot.status", bot: "friren", status: "offline", running: false });
    expect(card()).toMatchObject({ phase: "stopped", outcome: "interrupted", lost: true });
  });
});
