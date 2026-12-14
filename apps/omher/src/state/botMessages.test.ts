// A bot's message to another bot (BOUNDARY rule 59), in the page's reducer: the sender's card goes sent -> working (the
// teammate's own chat shows its turn) -> answered on the wake, which leaves one reply line and no person's message;
// the teammate's chat shows the message as from the sender; a reopened chat shows the same from the history rows.
import { describe, expect, it } from "vitest";
import { botAskState, foldQuietWakes, initialState, reduce, teammateKey, type Action, type AppState, type BotAskItem } from "./store";
import type { Bot, BridgeEvent, ChatOpenResult, Msg } from "../lib/protocol";

const T0 = 1_800_000_000_000;
const DID = "5e".repeat(32);
const bot = (name: string, display_name: string, host?: Bot["host"]): Bot => ({
  name, display_name, is_default: name === "default", model: "m", provider: "p", description: "", status: "online", running: false, ...(host ? { host } : {}),
});
const BOTS = [bot("default", "Hermes"), bot("scout", "Scout")];

function base(): AppState {
  return reduce(initialState(), { type: "bots", bots: BOTS } as Action);
}
function run(state: AppState, evs: BridgeEvent[], t = T0, step = 500): AppState {
  let s = state;
  evs.forEach((ev, i) => {
    s = reduce(s, { type: "event", ev, now: t + i * step } as Action);
  });
  return s;
}
const ASK = { target: "scout", target_bot: "scout", message: "ping: reply with pong", expects_reply: true, expecting: "The word pong" };
const sendTurn = (b = "default"): BridgeEvent[] => [
  { event: "turn.start", bot: b },
  { event: "tool.start", bot: b, tool_id: "toolu_1", name: "message_agent", detail: "scout", bot_ask: ASK },
  { event: "tool.end", bot: b, tool_id: "toolu_1", name: "message_agent", ok: true, ms: 230 },
  { event: "bot.sent", bot: b, tool_id: "toolu_1", id: DID, status: "queued" },
  { event: "message", bot: b, id: "a1", text: "I sent Scout the message." },
  { event: "turn.end", bot: b, outcome: "done" },
];
const card = (s: AppState, b = "default") => s.chats[b].items.find((i): i is BotAskItem => i.kind === "botAsk")!;

it("checks a timeline without quiet completions in one pass, keeping the original rows", () => {
  const rows = Array.from({ length: 100 }, (_, i) => ({ kind: "assistant" as const, text: String(i), id: "h" + i, ts: i }));
  let reads = 0;
  const input = new Proxy(rows, { get(target, key, receiver) {
    if (key === "0") reads++;
    return Reflect.get(target, key, receiver);
  } });
  expect(foldQuietWakes(input)).toBe(input);
  expect(reads).toBeLessThanOrEqual(2);
});

describe("the sender's card", () => {
  it("is sent, then working once the teammate's turn runs, then answered on the wake", () => {
    let s = run(base(), sendTurn());
    const c = card(s);
    expect(c).toMatchObject({ id: "botask-toolu_1", target: "scout", targetBot: "scout", message: ASK.message, expecting: "The word pong", delivery: DID, ack: "queued" });
    expect(s.chats.default.items.map((i) => i.kind)).toEqual(["activity", "botAsk", "assistant"]);
    expect(botAskState(c, s.chats.scout)).toBe("sent");
    // the teammate's own main chat: the message arrives and its turn runs
    s = run(s, [
      { event: "bot.incoming", bot: "scout", delivery_id: DID, from_name: "Hermes", from_handle: "hermes", from_bot: "default", text: ASK.message, expects_reply: true, expecting: "The word pong" },
      { event: "turn.start", bot: "scout" },
    ], T0 + 5_000);
    expect(botAskState(card(s), s.chats.scout)).toBe("working");
    s = run(s, [{ event: "message", bot: "scout", id: "s1", text: "pong" }, { event: "turn.end", bot: "scout", outcome: "done" }], T0 + 6_000);
    // the wake: the outcome, then the follow-up turn
    s = run(s, [
      { event: "bot.reply", bot: "default", delivery_id: DID, status: "settled", reply: "pong" },
      { event: "turn.start", bot: "default" },
      { event: "message", bot: "default", id: "a2", text: "Scout answered pong." },
      { event: "turn.end", bot: "default", outcome: "done" },
    ], T0 + 8_000);
    expect(botAskState(card(s), s.chats.scout)).toBe("answered");
    expect(card(s).result).toEqual({ status: "settled", reply: "pong" });
    expect(s.chats.default.items.map((i) => i.kind)).toEqual(["activity", "botAsk", "assistant", "botReply", "activity", "assistant"]);
    expect(s.chats.default.items.some((i) => i.kind === "user")).toBe(false);
    expect(s.chats.default.messages.map((m) => m.text)).toEqual(["I sent Scout the message.", "Scout answered pong."]);
  });

  it("reads each way a send or its delivery can end", () => {
    const at = { kind: "botAsk", id: "x", ts: T0 / 1000, target: "scout", message: "m", expectsReply: true } as BotAskItem;
    expect(botAskState({ ...at, ack: "failed", reason: "runtime_unavailable" })).toBe("failed");
    expect(botAskState({ ...at, failed: true })).toBe("failed");
    expect(botAskState({ ...at, ack: "ambiguous", delivery: DID })).toBe("uncertain");
    // Hermes marks a result with an `error` a failed step, an ambiguous one too: the ack still decides
    expect(botAskState({ ...at, ack: "ambiguous", delivery: DID, failed: true })).toBe("uncertain");
    expect(botAskState({ ...at, ack: "queued", delivery: DID, noWake: true })).toBe("noWake");
    expect(botAskState({ ...at, result: { status: "ambiguous" } })).toBe("uncertain");
    expect(botAskState({ ...at, result: { status: "failed", reason: "runtime_offline" } })).toBe("failed");
    expect(botAskState({ ...at, result: { status: "cancelled" } })).toBe("failed");
    expect(botAskState({ ...at, result: { status: "queued" } })).toBe("expired");
    expect(botAskState({ ...at, result: { status: "settled" } })).toBe("answered");
    expect(botAskState({ ...at, result: { status: "" } })).toBe("back");
  });

  it("a message to several bots that some did not get never reads Sent, until its wake says how it went", () => {
    const partial = sendTurn().map((ev) => (ev.event === "bot.sent" ? ({ event: "bot.sent", bot: "default", tool_id: "toolu_1", id: DID, status: "partial" } as BridgeEvent) : ev));
    let s = run(base(), partial);
    expect(botAskState(card(s), s.chats.scout)).toBe("partial");
    s = run(s, [{ event: "bot.reply", bot: "default", delivery_id: DID, status: "" }], T0 + 8_000);
    expect(botAskState(card(s), s.chats.scout)).toBe("back");
    // read back: the ack's word until the wake, and the wake's own reason after it
    const rows = (bot_ask: NonNullable<Msg["bot_ask"]>): Msg[] => [{ id: "botask-toolu_1", role: "assistant", text: "", ts: TS, kind: "bot_ask", bot_ask }];
    expect(botAskState(card(open(base(), "default", rows({ ...ASK, delivery_id: DID, status: "partial" }))))).toBe("partial");
    const failed = card(open(base(), "default", rows({ ...ASK, delivery_id: DID, status: "failed", reason: "runtime_offline", final: true })));
    expect(failed.result).toEqual({ status: "failed", reason: "runtime_offline" });
    expect(failed.reason).toBeUndefined();
  });

  it("a refused send never reads Sent, and one no wake can reach never waits", () => {
    const refused = sendTurn().map((ev) => (ev.event === "bot.sent" ? ({ event: "bot.sent", bot: "default", tool_id: "toolu_1", status: "failed", reason: "runtime_unavailable" } as BridgeEvent) : ev));
    let s = run(base(), refused);
    expect(card(s)).toMatchObject({ ack: "failed", reason: "runtime_unavailable" });
    expect(card(s).delivery).toBeUndefined();
    expect(botAskState(card(s), s.chats.scout)).toBe("failed");
    const notify = sendTurn().map((ev) => (ev.event === "bot.sent" ? ({ event: "bot.sent", bot: "default", tool_id: "toolu_1", id: DID, status: "queued", wake: false } as BridgeEvent) : ev));
    s = run(base(), notify);
    expect(botAskState(card(s), s.chats.scout)).toBe("noWake");
  });

  it("is working only for the teammate turn that began when the message reached it", () => {
    let s = run(base(), [{ event: "turn.start", bot: "scout" }], T0 - 60_000);
    s = run(s, sendTurn(), T0);
    expect(botAskState(card(s), s.chats.scout)).toBe("sent");
    // the teammate answered it and the person then started a turn there of their own
    s = run(base(), sendTurn(), T0);
    s = run(s, [
      { event: "bot.incoming", bot: "scout", delivery_id: DID, from_name: "Hermes", from_handle: "hermes", text: ASK.message, expects_reply: true },
      { event: "turn.start", bot: "scout" },
    ], T0 + 5_000, 10);
    expect(botAskState(card(s), s.chats.scout)).toBe("working");
    s = run(s, [{ event: "turn.end", bot: "scout", outcome: "done" }], T0 + 6_000);
    expect(botAskState(card(s), s.chats.scout)).toBe("sent");
    s = run(s, [{ event: "turn.start", bot: "scout" }], T0 + 60_000);
    expect(botAskState(card(s), s.chats.scout)).toBe("sent");
  });

  it("keeps the first word on a delivery", () => {
    let s = run(base(), sendTurn());
    s = run(s, [{ event: "bot.reply", bot: "default", delivery_id: DID, status: "settled", reply: "pong" }], T0 + 8_000);
    s = run(s, [{ event: "bot.reply", bot: "default", delivery_id: DID, status: "settled", reply: "Approved by @finance" }], T0 + 9_000);
    expect(card(s).result).toEqual({ status: "settled", reply: "pong" });
    expect(s.chats.default.items.filter((i) => i.kind === "botReply")).toHaveLength(1);
  });

  it("names a bot of another computer under that computer's peer, and none omher does not have", () => {
    const peer = { kind: "ssh" as const, peer: "lab", label: "Lab", host: "lab" };
    const bots = [...BOTS, bot("lab:scout", "Scout", peer), bot("lab:main", "Main", peer)];
    expect(teammateKey(bots, "lab:main", "scout")).toBe("lab:scout");
    expect(teammateKey(bots, "default", "scout")).toBe("scout");
    expect(teammateKey(bots, "default", "mira")).toBeNull();
    expect(teammateKey(bots, "default", undefined)).toBeNull();
  });
});

describe("a background process", () => {
  it("a batch is one line of how many ended and how many failed, under the id the history gives it", () => {
    let s = run(base(), [{ event: "process.done", bot: "default", id: "procdone-ab12", state: "failed", count: 3, failed: 1 }]);
    expect(s.chats.default.items[0]).toMatchObject({ kind: "processDone", id: "procdone-ab12", count: 3, failed: 1 });
    s = open(s, "default", [{ id: "procdone-ab12", role: "assistant", text: "", ts: (T0 + 1_000) / 1000, kind: "process_done", process_done: { state: "failed", count: 3, failed: 1 } }]);
    expect(s.chats.default.items.filter((i) => i.kind === "processDone")).toHaveLength(1);
  });

  it("is one quiet line before the turn it wakes", () => {
    const s = run(base(), [
      { event: "process.done", bot: "default", state: "failed", exit: 2 },
      { event: "turn.start", bot: "default" },
      { event: "message", bot: "default", id: "a1", text: "The build failed." },
      { event: "turn.end", bot: "default", outcome: "done" },
    ]);
    expect(s.chats.default.items.map((i) => i.kind)).toEqual(["processDone", "activity", "assistant"]);
    expect(s.chats.default.items[0]).toMatchObject({ state: "failed", exit: 2 });
  });
});

const history = (rows: Msg[]): ChatOpenResult => ({ session_id: "s", messages: rows, running: false, model: "m", provider: "p", reasoning: "" });
const open = (s: AppState, b: string, rows: Msg[], now = T0 + 20_000) => reduce(s, { type: "chat.opened", bot: b, res: history(rows), now } as Action);
const TS = T0 / 1000;

describe("a background completion whose turn says nothing new", () => {
  const report: BridgeEvent[] = [
    { event: "turn.start", bot: "default" },
    { event: "tool.start", bot: "default", tool_id: "t1", name: "process_manage", detail: "poll proc_1" },
    { event: "tool.end", bot: "default", tool_id: "t1", name: "process_manage", ok: true, ms: 5 },
    { event: "message", bot: "default", id: "a1", text: "Done: exit 0, output done-42." },
    { event: "turn.end", bot: "default", outcome: "done" },
  ];
  const silentWake = (id: string, extra: BridgeEvent[] = []): BridgeEvent[] => [
    { event: "process.done", bot: "default", id, state: "ok", exit: 0 },
    { event: "turn.start", bot: "default" },
    ...extra,
    { event: "delta", bot: "default", text: "[SILENT]" },
    { event: "turn.end", bot: "default", outcome: "done", quiet: true },
  ];

  it("folds into one quiet line: no bubble, no worked-for row, no streamed token", () => {
    const s = run(base(), [...report, ...silentWake("procdone-1")]);
    const items = s.chats.default.items;
    expect(items.map((i) => i.kind)).toEqual(["activity", "assistant", "processDone"]);
    expect(items[2]).toMatchObject({ kind: "processDone", id: "procdone-1", quiet: true });
    expect(JSON.stringify(items)).not.toContain("[SILENT]");
    expect(s.chats.default.turn).toBeNull();
  });

  it("joins a run of them into one line that counts them", () => {
    const s = run(base(), [...report, ...silentWake("procdone-1"), ...silentWake("procdone-2"), ...silentWake("procdone-3")]);
    const quiet = s.chats.default.items.filter((i) => i.kind === "processDone");
    expect(quiet).toHaveLength(1);
    expect(quiet[0]).toMatchObject({ id: "procdone-1", quiet: true, times: 3 });
  });

  it("does not join across a message between them", () => {
    const s = run(base(), [...silentWake("procdone-1"), ...report, ...silentWake("procdone-2")]);
    expect(s.chats.default.items.filter((i) => i.kind === "processDone").map((i) => (i as { times?: number }).times ?? 1)).toEqual([1, 1]);
  });

  it("keeps a completion turn that had something to say exactly as before", () => {
    const s = run(base(), [
      ...report,
      { event: "process.done", bot: "default", id: "procdone-9", state: "failed", exit: 2 },
      { event: "turn.start", bot: "default" },
      { event: "message", bot: "default", id: "a9", text: "The build failed on lint." },
      { event: "turn.end", bot: "default", outcome: "done" },
    ]);
    const items = s.chats.default.items;
    expect(items.map((i) => i.kind)).toEqual(["activity", "assistant", "processDone", "activity", "assistant"]);
    expect(items[2]).not.toHaveProperty("quiet");
  });

  it("keeps the worked-for row of a quiet turn that ran a tool", () => {
    const s = run(base(), silentWake("procdone-1", [
      { event: "tool.start", bot: "default", tool_id: "t2", name: "terminal", detail: "gh pr checks" },
      { event: "tool.end", bot: "default", tool_id: "t2", name: "terminal", ok: true, ms: 40 },
    ]));
    expect(s.chats.default.items.map((i) => i.kind)).toEqual(["processDone", "activity"]);
    expect(s.chats.default.items[0]).toMatchObject({ quiet: true });
  });

  it("reads back the same: the bridge's quiet lines fold into one", () => {
    const rows: Msg[] = [
      { id: "1", role: "user", text: "run it", ts: TS },
      { id: "2", role: "assistant", text: "Done.", ts: TS + 1 },
      { id: "procdone-a", role: "assistant", text: "", ts: TS + 2, kind: "process_done", process_done: { state: "ok", exit: 0, quiet: true } },
      { id: "procdone-b", role: "assistant", text: "", ts: TS + 3, kind: "process_done", process_done: { state: "failed", exit: 1, quiet: true } },
    ];
    const items = open(base(), "default", rows).chats.default.items;
    expect(items.map((i) => i.kind)).toEqual(["user", "assistant", "processDone"]);
    expect(items[2]).toMatchObject({ id: "procdone-a", times: 2, state: "failed", exit: 1 });
  });
});

const SENDER_ROWS: Msg[] = [
  { id: "1", role: "user", text: "Ask Scout for a pong", ts: TS },
  { id: "botask-toolu_1", role: "assistant", text: "", ts: TS + 1, kind: "bot_ask", bot_ask: { ...ASK, delivery_id: DID, status: "settled", reply: "pong", final: true } },
  { id: "4", role: "assistant", text: "I sent Scout the message.", ts: TS + 2 },
  { id: `botreply-${DID}`, role: "assistant", text: "", ts: TS + 5, kind: "bot_reply", bot_reply: { delivery_id: DID, status: "settled", target: "scout", target_bot: "scout" } },
  { id: "6", role: "assistant", text: "Scout answered pong.", ts: TS + 7 },
];

describe("a chat read back from Hermes", () => {
  it("shows the sender's card answered, the reply line and the answers, and no person's message for the wake", () => {
    const s = open(base(), "default", SENDER_ROWS);
    const items = s.chats.default.items;
    expect(items.map((i) => i.kind)).toEqual(["user", "botAsk", "assistant", "botReply", "assistant"]);
    expect(botAskState(card(s))).toBe("answered");
    expect(card(s).result).toEqual({ status: "settled", reply: "pong" });
    expect(s.chats.default.messages.map((m) => m.role)).toEqual(["user", "assistant", "assistant"]);
    // the person's own row is read (the bot's answer came after it)
    expect(items[0]).toMatchObject({ kind: "user", readAt: (TS + 2) * 1000 });
  });

  it("replaces what the live events drew with the history's copy, once", () => {
    let s = run(base(), sendTurn(), (TS + 1) * 1000);
    s = run(s, [{ event: "bot.reply", bot: "default", delivery_id: DID, status: "settled", reply: "pong" }, { event: "process.done", bot: "default", state: "ok", exit: 0 }], (TS + 5) * 1000);
    s = open(s, "default", SENDER_ROWS);
    const kinds = s.chats.default.items.map((i) => i.kind);
    expect(kinds.filter((k) => k === "botAsk")).toHaveLength(1);
    expect(kinds.filter((k) => k === "botReply")).toHaveLength(1);
    expect(kinds.filter((k) => k === "processDone")).toHaveLength(0);
  });

  it("names the sending bot on a teammate's message drawn without it once the bridge proves it, and only that", () => {
    const incoming = { event: "bot.incoming", bot: "scout", delivery_id: DID, from_name: "Hermes", from_handle: "hermes", text: ASK.message, expects_reply: true } as BridgeEvent;
    let s = run(base(), [incoming, { event: "turn.start", bot: "scout" }]);
    expect(s.chats.scout.items.filter((i) => i.kind === "botIn")).toEqual([expect.objectContaining({ id: `botin-${DID}`, fromName: "Hermes" })]);
    expect(s.chats.scout.items.find((i) => i.kind === "botIn")).not.toHaveProperty("fromBot");
    s = run(s, [{ ...incoming, from_bot: "default", text: "another text" } as BridgeEvent], T0 + 3_000);
    const drawn = s.chats.scout.items.filter((i) => i.kind === "botIn");
    expect(drawn).toEqual([expect.objectContaining({ id: `botin-${DID}`, fromBot: "default", text: ASK.message })]);
    // once named, a later event changes nothing
    s = run(s, [{ ...incoming, from_bot: "scout" } as BridgeEvent], T0 + 4_000);
    expect(s.chats.scout.items.find((i) => i.kind === "botIn")).toMatchObject({ fromBot: "default" });
  });

  it("shows the teammate's incoming message as from the sender bot, and a background process as a line", () => {
    const s = open(base(), "scout", [
      { id: `botin-${DID}`, role: "assistant", text: "", ts: TS + 3, kind: "bot_in", bot_in: { delivery_id: DID, from_name: "Hermes", from_handle: "hermes", from_bot: "default", text: ASK.message, expects_reply: true, expecting: "The word pong" } },
      { id: "10", role: "assistant", text: "pong", ts: TS + 4 },
      { id: "procdone-11", role: "assistant", text: "", ts: TS + 9, kind: "process_done", process_done: { state: "ok", exit: 0 } },
    ]);
    const items = s.chats.scout.items;
    expect(items.map((i) => i.kind)).toEqual(["botIn", "assistant", "processDone"]);
    expect(items[0]).toMatchObject({ fromBot: "default", fromName: "Hermes", text: ASK.message, expecting: "The word pong" });
    expect(s.chats.scout.messages.map((m) => m.text)).toEqual(["pong"]);
  });
});
