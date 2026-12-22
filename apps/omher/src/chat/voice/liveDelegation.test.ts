import { afterEach, expect, it, vi } from "vitest";
import type { Bot, VoiceLiveHistoryMessage } from "../../lib/protocol";
import type { Action, MessageItem } from "../../state/store";
import type { VoiceLiveHandlers, LiveTranscriptFragment } from "./voiceLive";
import { useVoiceCall } from "./useVoiceCall";

// Drive the actual call callbacks and interval without mounting a webview or opening a microphone.
const env = vi.hoisted(() => ({
  chat: { items: [] as MessageItem[], turn: null as null | { id: string; streaming: string } },
  handlers: null as VoiceLiveHandlers | null,
  mode: "gpt-live",
  cleanups: [] as (() => void)[], listeners: new Set<() => void>(),
  start: vi.fn<(history: VoiceLiveHistoryMessage[]) => Promise<void>>().mockResolvedValue(undefined),
  exchange: null as null | ((sdp: string, history: VoiceLiveHistoryMessage[]) => Promise<unknown>),
  liveSession: vi.fn(async () => ({ sdp: "answer", session_id: "live" })),
  speak: vi.fn(() => true), close: vi.fn(), update: vi.fn(),
}));
vi.mock("react", async (load) => ({
  ...await load<typeof import("react")>(), useRef: (current: unknown) => ({ current }),
  useEffect: (effect: () => void | (() => void)) => {
    const cleanup = effect();
    if (cleanup) env.cleanups.push(cleanup);
  },
  useState: (init: unknown) => [typeof init === "function" ? init() : init, env.update],
}));
vi.mock("../../state/store", async load => ({
  mustHold: (await load<typeof import("../../state/store")>()).mustHold,
  subagentEnded: (await load<typeof import("../../state/store")>()).subagentEnded,
  askOpen: (await load<typeof import("../../state/store")>()).askOpen,
  getStore: () => ({
    getState: () => ({ chats: { bot: env.chat } }),
    subscribe: (fn: () => void) => { env.listeners.add(fn); return () => env.listeners.delete(fn); },
    actions: { voiceLiveStatus: async () => ({ mode: env.mode, supported: true, available: true }), voiceLiveSession: env.liveSession },
  }),
}));
vi.mock("../../app/remote", async (load) => ({ ...await load<typeof import("../../app/remote")>(), useServerMode: () => ({ mode: "local" }) }));
vi.mock("./speech", () => ({ stopSpeech: vi.fn() }));
vi.mock("./voice", () => ({ canRecord: () => true, voiceAllowed: () => true, allowVoice: vi.fn() }));
vi.mock("./voiceLive", async (load) => ({
  ...await load<typeof import("./voiceLive")>(),
  VoiceLiveSession: class {
    constructor(handlers: VoiceLiveHandlers, exchange: typeof env.exchange) {
      env.handlers = handlers;
      env.exchange = exchange;
    }
    start = env.start;
    think = vi.fn(() => true);
    speak = env.speak;
    close = env.close;
  },
}));

afterEach(() => {
  for (const cleanup of env.cleanups.splice(0)) cleanup();
  env.listeners.clear();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  env.chat = { items: [], turn: null };
  env.handlers = null;
  env.exchange = null;
  env.mode = "gpt-live";
});

function row(kind: MessageItem["kind"], text: string) {
  env.chat.items.push({ id: String(env.chat.items.length), kind, text, ts: 1 });
}
function open() {
  vi.useFakeTimers();
  vi.stubGlobal("window", Object.assign(new EventTarget(), { setInterval, clearInterval, setTimeout, clearTimeout }));
  vi.stubGlobal("document", new EventTarget());
  const stop = vi.fn();
  const submit = vi.fn((text: string, _opts: { voice_context?: string }) => row("user", text));
  const ui = useVoiceCall({ bot: { name: "bot" } as Bot, chatKey: "bot", offline: false,
    onVoiceSend: submit, onStop: stop, cancelDictation: vi.fn() });
  (ui.button as { props: { children: { props: { onClick(): void } }[] } }).props.children[0].props.onClick();
  return { ui, submit, stop };
}
async function connect() {
  const { ui, submit, stop } = open();
  await vi.advanceTimersByTimeAsync(0);
  const transcript: LiveTranscriptFragment[] = [];
  const say = (text: string, speaker: "user" | "assistant" = "user") => {
    const fragment = { text, speaker, startMs: 0, endMs: 1 };
    transcript.push(fragment);
    env.handlers!.onTranscript?.(fragment);
  };
  const delegate = (id: string) => env.handlers!.onDelegation(id, [...transcript]);
  return { stop, submit, say, delegate, end: ui.end };
}

async function call() {
  const live = await connect();
  live.say("first");
  live.delegate("one");
  vi.advanceTimersByTime(1500);
  return live;
}

it("seeds only settled chat text, filtering before the history budget", async () => {
  Object.assign(env.chat, { loaded: true });
  row("user", "  same   request ");
  row("assistant", "saved answer");
  for (const flags of [
    { error: "failed" }, { held: true }, { wait: "queued" }, { wait: "dropped" }, { waiting: true },
    { goalWait: "notice" }, { steerPending: true }, { steerUnknown: true }, { steerUnused: true },
    { id: "local-unconfirmed" },
  ]) {
    row("user", "not settled");
    Object.assign(env.chat.items.at(-1)!, flags);
  }
  row("user", "normal");
  Object.assign(env.chat.items.at(-1)!, { id: "local-read", readAt: 1 });
  row("assistant", "confirmed");
  row("user", "same request");
  for (const flags of [{ previewOnly: true }, { watch: { name: "job", ts: 1 } }, { command: "/usage" }, { id: "clarify-note-1" }]) {
    row("assistant", "not an answer");
    Object.assign(env.chat.items.at(-1)!, flags);
  }
  for (let i = 0; i < 30; i++) {
    row("user", "failed");
    env.chat.items.at(-1)!.error = "offline";
  }
  await connect();
  expect(env.start).toHaveBeenCalledExactlyOnceWith([
    { type: "message", role: "user", content: [{ type: "input_text", text: "same request" }] },
    { type: "message", role: "assistant", content: [{ type: "output_text", text: "saved answer" }] },
    { type: "message", role: "user", content: [{ type: "input_text", text: "normal" }] },
    { type: "message", role: "assistant", content: [{ type: "output_text", text: "confirmed" }] },
  ]);
});

it.each([{ stale: true }, { openError: "offline" }, { loaded: false }])("does not seed an untrusted snapshot: %j", async state => {
  row("user", "old question");
  row("assistant", "old answer");
  Object.assign(env.chat, { loaded: true }, state);
  await connect();
  expect(env.start).toHaveBeenCalledExactlyOnceWith([]);
});

it.each(["optimistic", "receipt", "running", "before end"])("manual reconnect reflects existing work: %s", async when => {
  const dispatch = await reducerChat(true);
  const bot = "bot", id = "local-chat";
  dispatch({ type: "chat.opened", bot, now: 1000, res: { session_id: "s", running: false, model: "m", provider: "p", reasoning: "high",
    messages: [{ role: "user", text: "same", ts: 0, id: "old" }, { role: "assistant", text: "settled", ts: 1, id: "answer" }] } });
  dispatch({ type: "local.user", bot, id, text: "same", now: 1100 });
  const receipt = () => dispatch({ type: "send.ok", bot, id, admissionKey: "chat", now: 1200 });
  const start = () => dispatch({ type: "event", now: 1300, ev: { event: "turn.start", bot, admission_key: "chat" } });
  const answer = () => dispatch({ type: "event", now: 1400, ev: { event: "message", bot, id: "late", text: "chat only" } });
  if (when !== "optimistic") receipt();
  if (when === "running" || when === "before end") start();
  if (when === "before end") answer();
  const { say, delegate, submit } = await connect();
  env.handlers!.onReady?.();
  expect.soft(env.update).toHaveBeenLastCalledWith("thinking");
  expect(env.start).toHaveBeenCalledExactlyOnceWith([
    { type: "message", role: "user", content: [{ type: "input_text", text: "same" }] },
    { type: "message", role: "assistant", content: [{ type: "output_text", text: "settled" }] },
  ]);
  if (when === "optimistic") receipt();
  if (when === "optimistic" || when === "receipt") start();
  if (when !== "before end") answer();
  vi.advanceTimersByTime(9000);
  expect(env.update).toHaveBeenLastCalledWith("thinking");
  dispatch({ type: "event", now: 1500, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(300);
  expect(env.update).toHaveBeenLastCalledWith("listening");
  expect(env.speak).not.toHaveBeenCalled();
  expect(submit).not.toHaveBeenCalled();
  say("fresh");
  delegate("fresh");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledExactlyOnceWith("fresh", { surface: "voice-live", voice_context: "User: fresh" });
});

it.each(["unkeyed", "keyed", "missing activity", "failed", "missing final"])("keeps a reopened clarification out of live history: %s", async when => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  // The bridge saves a clarification preface as ordinary assistant text, before the reconstructed activity.
  dispatch({ type: "chat.opened", bot, now: 5000, res: { session_id: "s", running: true, model: "m", provider: "p", reasoning: "high",
    messages: [
      { role: "user", id: "1", ts: 1, text: "add the aliases" }, { role: "assistant", id: "2", ts: 2, text: "Saved." },
      { role: "user", id: "3", ts: 3, text: "add the aliases", admission_key: when === "keyed" ? "new" : undefined },
      { role: "assistant", id: "4", ts: 4, text: "Before I apply it:\n\n1) six aliases" },
    ] } });
  if (when === "missing activity") Object.assign(env.chat, { items: env.chat.items.filter(m => m.kind === "user" || m.kind === "assistant") });
  if (when === "failed") dispatch({ type: "event", now: 5100, ev: { event: "turn.end", bot, outcome: "error" } });
  if (when === "missing final") dispatch({ type: "event", now: 5100, ev: { event: "turn.end", bot, outcome: "done", answer_id: "5" } });
  const { submit } = await connect();
  env.handlers!.onReady?.();
  expect(env.start.mock.calls[0][0].map(m => m.content[0].text)).toEqual(["add the aliases", "Saved."]);
  if (when !== "failed" && when !== "missing final") {
    expect(env.update).toHaveBeenLastCalledWith("thinking");
    dispatch({ type: "event", now: 5200, ev: { event: "message", bot, id: "5", text: "Applied." } });
    vi.advanceTimersByTime(300);
    expect(env.update).toHaveBeenLastCalledWith("thinking");
    dispatch({ type: "event", now: 5600, ev: { event: "turn.end", bot, outcome: "done" } });
  }
  vi.advanceTimersByTime(300);
  expect(env.update).toHaveBeenLastCalledWith("listening");
  expect(env.speak).not.toHaveBeenCalled();
  expect(submit).not.toHaveBeenCalled();
});

it.each(["running", "second outage", "failed", "finished"])("keeps the interrupted request boundary across a bridge outage: %s", async when => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  const saved = { session_id: "s", model: "m", provider: "p", reasoning: "high", messages: [
    { role: "user" as const, id: "1", ts: 1, text: "check" },
    { role: "assistant" as const, id: "2", ts: 2, text: "Saved." },
    { role: "user" as const, id: "3", ts: 3, text: "check" },
  ] };
  dispatch({ type: "conn", status: "open", now: 1000 });
  dispatch({ type: "chat.opened", bot, now: 3000, res: { ...saved, running: false } });
  dispatch({ type: "event", now: 3100, ev: { event: "turn.start", bot } });
  const reopen = (now: number) => {
    dispatch({ type: "conn", status: "closed", now });
    dispatch({ type: "conn", status: "open", now: now + 1000 });
    dispatch({ type: "chat.opened", bot, now: now + 1100, res: { ...saved, running: true, messages: [
      ...saved.messages, { role: "assistant", id: "4", ts: 4, text: "Before I apply it:" },
    ] } });
  };
  reopen(3500);
  expect(env.chat.items.map(row => row.kind)).toEqual(["user", "assistant", "user", "activity", "assistant", "activity"]);
  if (when === "second outage") reopen(5100);
  if (when === "failed") dispatch({ type: "event", now: 5300, ev: { event: "turn.end", bot, outcome: "error" } });
  if (when === "finished") {
    dispatch({ type: "event", now: 5200, ev: { event: "message", bot, id: "5", text: "Applied." } });
    dispatch({ type: "event", now: 5300, ev: { event: "turn.end", bot, outcome: "done" } });
  }
  const { submit } = await connect();
  env.handlers!.onReady?.();
  vi.advanceTimersByTime(300);
  expect(env.start.mock.calls[0][0].map(m => m.content[0].text)).toEqual(when === "finished"
    ? ["check", "Saved.", "check", "Applied."] : ["check", "Saved."]);
  expect(env.speak).not.toHaveBeenCalled();
  expect(submit).not.toHaveBeenCalled();
});

it("preserves a completed resumed exchange when a later turn starts without a new user row", async () => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  dispatch({ type: "chat.opened", bot, now: 2000, res: { session_id: "s", running: true, model: "m", provider: "p", reasoning: "high",
    messages: [{ role: "user", id: "1", ts: 1, text: "check" }] } });
  dispatch({ type: "event", now: 2100, ev: { event: "message", bot, id: "2", text: "Checked." } });
  dispatch({ type: "event", now: 2200, ev: { event: "turn.end", bot, outcome: "done" } });
  dispatch({ type: "event", now: 2300, ev: { event: "turn.start", bot } });
  await connect();
  expect(env.start.mock.calls[0][0].map(m => m.content[0].text)).toEqual(["check", "Checked."]);
});

it("does not let a new voice call overtake an open approval without an active turn", async () => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  dispatch({ type: "chat.opened", bot, now: 1000, res: { session_id: "s", running: false, model: "m", provider: "p", reasoning: "high", messages: [] } });
  dispatch({ type: "event", now: 1100, ev: { event: "approval.request", bot, request_id: "r", title: "Run?", command: "test", choices: ["once", "deny"] } });
  expect(env.chat.turn).toBeNull();
  const { submit } = await connect();
  env.handlers!.onReady?.();
  expect(env.update).toHaveBeenLastCalledWith("thinking");
  dispatch({ type: "approval.resolved", bot, request_id: "r", choice: "deny" });
  vi.advanceTimersByTime(300);
  expect(env.update).toHaveBeenLastCalledWith("listening");
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).not.toHaveBeenCalled();
});

it.each(["background", "last turn", "older turn"])("waits for outstanding work on reconnect: %s", async where => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  dispatch({ type: "chat.opened", bot, now: 1000, res: { session_id: "s", running: false, model: "m", provider: "p", reasoning: "high",
    messages: [], bg_waiting: where === "background" ? 1 : 0 } });
  const child = (state: "running" | "done", now: number) => dispatch({ type: "event", now, ev: {
    event: "subagent", bot, id: "child", delegation: "work", index: 0, count: 1, goal: "check", state,
  } });
  if (where !== "background") {
    dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot } });
    child("running", 1200);
    dispatch({ type: "event", now: 1300, ev: { event: "turn.end", bot, outcome: "done" } });
    if (where === "older turn") {
      dispatch({ type: "event", now: 1400, ev: { event: "turn.start", bot } });
      dispatch({ type: "event", now: 1500, ev: { event: "turn.end", bot, outcome: "done" } });
    }
  }
  const { say, delegate, submit } = await connect();
  env.handlers!.onReady?.();
  vi.advanceTimersByTime(300);
  expect(env.update).toHaveBeenLastCalledWith("thinking");
  expect(env.speak).not.toHaveBeenCalled();
  say("busy aside");
  delegate("busy");
  if (where === "background") dispatch({ type: "event", now: 2000, ev: { event: "chat.bg", bot, bg_waiting: 0 } });
  else child("done", 2000);
  vi.advanceTimersByTime(1500);
  expect(env.update).toHaveBeenLastCalledWith("listening");
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledExactlyOnceWith("busy", expect.stringContaining("still in progress"));
  say("fresh");
  delegate("next");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledExactlyOnceWith("fresh", { surface: "voice-live", voice_context: "User: fresh" });
});

it("does not open a replacement chat under the same key during the status lookup", async () => {
  Object.assign(env.chat, { sessionId: "old" });
  open();
  Object.assign(env.chat, { sessionId: "new" });
  await vi.advanceTimersByTimeAsync(0);
  expect(env.start).not.toHaveBeenCalled();
});

it.each([{ sessionId: "new" }, { resetSeq: 1 }])("checks the chat again before exchanging SDP: %j", async change => {
  Object.assign(env.chat, { sessionId: "old" });
  await connect();
  Object.assign(env.chat, change);
  await expect(env.exchange!("offer", [])).rejects.toThrow();
  expect(env.liveSession).not.toHaveBeenCalled();
  expect(env.close).toHaveBeenCalledOnce();
});

it("drops a seed that went stale while waiting for the microphone", async () => {
  Object.assign(env.chat, { sessionId: "old", loaded: true });
  row("assistant", "outdated");
  await connect();
  const history = env.start.mock.calls[0][0];
  expect(history).toHaveLength(1);
  Object.assign(env.chat, { stale: true });
  await env.exchange!("offer", history);
  expect(env.liveSession).toHaveBeenCalledExactlyOnceWith("bot", "offer", []);
});

it.each(["error", "interrupted", "goal notice"] as const)("excludes unsettled turns from history: %s", async outcome => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  dispatch({ type: "chat.opened", bot, now: 1000, res: { session_id: "s", running: false, model: "m", provider: "p", reasoning: "high",
    messages: [{ role: "assistant", text: "previous", ts: 1, id: "saved" }] } });
  const notice = outcome === "goal notice";
  dispatch({ type: "local.user", bot, id: "local-task", text: notice ? "/goal check" : "check", now: 1100 });
  dispatch({ type: "event", now: 1200, ev: { event: "turn.start", bot, goal_pending: notice || undefined } });
  dispatch({ type: "event", now: 1300, ev: { event: "message", bot, id: "unconfirmed", text: "In progress." } });
  dispatch({ type: "event", now: 1400, ev: { event: "turn.end", bot, outcome: notice ? "done" : outcome } });
  await connect();
  expect(env.start.mock.calls[0][0].map(m => m.content[0].text)).toEqual(["previous"]);
});

it("does not let a later answer settle an earlier preview-only exchange", async () => {
  Object.assign(env.chat, { loaded: true });
  row("user", "unfinished task");
  row("assistant", "draft");
  env.chat.items.at(-1)!.previewOnly = true;
  row("user", "other task");
  row("assistant", "other result");
  await connect();
  expect(env.start.mock.calls[0][0].map(m => m.content[0].text)).toEqual(["other task", "other result"]);
});

it("does not replay busy speech when queued work settles during the reconnect hold", async () => {
  Object.assign(env.chat, { loaded: true, sessionId: "s", queue: ["queued"] });
  const { say, delegate, submit, end } = await connect();
  env.handlers!.onReady?.();
  expect(env.update).toHaveBeenLastCalledWith("thinking");
  say("busy aside");
  delegate("busy");
  Object.assign(env.chat, { queue: [] });
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledExactlyOnceWith("busy", expect.stringContaining("still in progress"));
  say("fresh");
  delegate("next");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledExactlyOnceWith("fresh", { surface: "voice-live", voice_context: "User: fresh" });
  end();
  expect(env.listeners.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
});

it.each([false, true])("keeps the newest settled text within the history budget (long=%s)", async long => {
  Object.assign(env.chat, { loaded: true });
  for (let i = 0; i < 25; i++) row("assistant", `message ${i}` + (long ? "x".repeat(1300) : ""));
  await connect();
  const texts = env.start.mock.calls[0][0].map(m => m.content[0].text);
  expect(texts).toHaveLength(long ? 5 : 24);
  expect(texts[0]).toMatch(long ? /^message 20/ : /^message 1$/);
  expect(texts.at(-1)).toMatch(/^message 24/);
  if (long) expect(texts.join("")).toHaveLength(6000);
});

it("holds an early delegation through the last word and isolates the next request", async () => {
  const { say, delegate, submit } = await connect();
  say("Check A.");
  delegate("one");
  vi.advanceTimersByTime(1300);
  say("Okay", "assistant");
  say(" Do not run it.");
  delegate("one");
  vi.advanceTimersByTime(1499);
  expect(submit).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(submit).toHaveBeenCalledExactlyOnceWith("Check A. Do not run it.", {
    surface: "voice-live", voice_context: "User: Check A. Do not run it.",
  });
  row("assistant", "done");
  vi.advanceTimersByTime(150);
  say("Done", "assistant");
  say("New CPU question");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["Check A. Do not run it.", "New CPU question"]);
  expect(submit.mock.calls[1][1].voice_context).not.toContain("Do not run it");
});

it.each(["stop", "취소", "end call"])("cancels before submission on a trailing %s without a spoken acknowledgement", async (word) => {
  const { say, delegate, submit } = await connect();
  say("Delete file.");
  delegate("one");
  say(" " + word);
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.close).toHaveBeenCalledOnce();
});

it("does not turn a busy follow-up into a command if the first finishes during the hold", async () => {
  const { say, delegate, submit } = await call();
  say("busy");
  delegate("two");
  row("assistant", "done");
  vi.advanceTimersByTime(2000);
  expect(submit).toHaveBeenCalledOnce();
  expect(env.speak).toHaveBeenCalledWith("two", expect.stringContaining("still in progress"));
});

it.each([6500, 6501])("judges the original deadline even if its callback is late (last word at %i)", async last => {
  const { say, delegate, submit } = await connect();
  say("Delete");
  delegate("one");
  for (const word of [" the", " current", " backup", " but"]) {
    vi.advanceTimersByTime(1300);
    say(word);
  }
  vi.advanceTimersByTime(last - 5200);
  say(" only if confirmed");
  const clock = vi.spyOn(performance, "now").mockReturnValue(8002);
  try {
    vi.advanceTimersByTime(8000 - last);
  } finally {
    clock.mockRestore();
  }
  if (last === 6500) expect(submit).toHaveBeenCalledOnce();
  else {
    expect(submit).not.toHaveBeenCalled();
    expect(env.speak).toHaveBeenCalledWith("one", expect.stringContaining("repeat"));
  }
});

it.each([" stop", " 취소", " end call"])("keeps all replacement boundaries for %s", async stop => {
  const { say, delegate, submit } = await connect();
  say("Delete");
  delegate("one");
  say(" file.");
  delegate("two");
  say(stop.slice(0, 2));
  delegate("three");
  say(stop.slice(2));
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.close).toHaveBeenCalledOnce();
});

it.each(["word", "replacement", "both", "store only"])("remembers a busy transition during the hold: %s", async overlap => {
  const { say, delegate, submit } = await connect();
  say("Delete");
  delegate("one");
  env.chat.turn = { id: "typed", streaming: "" };
  if (overlap === "store only") for (const notify of env.listeners) notify();
  if (overlap === "word" || overlap === "both") say(" file.");
  if (overlap === "replacement" || overlap === "both") delegate("two");
  env.chat.turn = null;
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledWith(expect.any(String), expect.stringContaining("still in progress"));
});

it("does not mark the next request busy for a delegation with no words", async () => {
  const { say, delegate, submit } = await connect();
  env.chat.turn = { id: "typed", streaming: "" };
  delegate("empty");
  env.chat.turn = null;
  vi.advanceTimersByTime(300);
  say("new task");
  delegate("next");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["new task"]);
});

it("does not restart a watcher when a late stop timer closes the call inside a transcript callback", async () => {
  const { say, submit } = await connect();
  say("stop");
  const clock = vi.spyOn(performance, "now").mockReturnValue(1600);
  try {
    say("later");
  } finally {
    clock.mockRestore();
  }
  expect(env.close).toHaveBeenCalledOnce();
  expect(submit).not.toHaveBeenCalled();
  expect(env.listeners.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
});

it("refuses an unfinished request at the original cap and cannot replay its tail", async () => {
  const { say, delegate, submit } = await connect();
  say("start");
  delegate("one");
  for (let i = 0; i < 7; i++) {
    vi.advanceTimersByTime(1000);
    say(" more");
    delegate(`extra-${i}`);
  }
  vi.advanceTimersByTime(999);
  expect(env.speak).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(env.speak).toHaveBeenCalledExactlyOnceWith("extra-6", expect.stringContaining("repeat"));
  say(" tail");
  delegate("late");
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  say("fresh");
  delegate("new");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh"]);
});

it.each(["hangup", "remote", "pagehide"])("discards a pending delegation on %s", async how => {
  const { say, delegate, submit, end } = await connect();
  say("check");
  delegate("one");
  if (how === "hangup") end();
  else if (how === "remote") env.handlers!.onClosed("closed", null);
  else window.dispatchEvent(new Event("pagehide"));
  vi.advanceTimersByTime(9000);
  expect(submit).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

it("claims only the last settled request immediately, even without an assistant turn", async () => {
  const { say, delegate, submit } = await connect();
  say("old");
  vi.advanceTimersByTime(1500);
  say("new");
  vi.advanceTimersByTime(1500);
  delegate("two");
  expect(submit.mock.calls.map(c => c[0])).toEqual(["new"]);
});

it("does not execute a busy aside whose delegation arrives after completion", async () => {
  const { say, delegate, submit } = await call();
  say("aside");
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledOnce();
});

it("does not recycle an unclaimed request after the context window", async () => {
  const { say, delegate, submit } = await connect();
  say("stale");
  vi.advanceTimersByTime(300_001);
  delegate("late");
  expect(submit).not.toHaveBeenCalled();
});

it("does not submit a clipped command after exceeding the transcript bound", async () => {
  const { say, delegate, submit } = await connect();
  say("Do not");
  delegate("one");
  for (let i = 0; i < 80; i++) say(" delete");
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledWith("one", expect.stringContaining("repeat"));
});

it("keeps a prior spoken clarification as history, not as part of the delegated command", async () => {
  const { say, delegate, submit } = await connect();
  say("Check the weather.");
  say("Which city?", "assistant");
  vi.advanceTimersByTime(1800);
  say("Seoul");
  delegate("one");
  say("Okay", "assistant");
  say(", tomorrow.");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledExactlyOnceWith("Seoul, tomorrow.", {
    surface: "voice-live", voice_context: "User: Check the weather.\nVoice assistant: Which city?\nUser: Seoul, tomorrow.",
  });
});

it("does not lose a qualifier to a burst of assistant transcript deltas", async () => {
  const { say, delegate, submit } = await connect();
  say("Do not");
  delegate("one");
  for (let i = 0; i < 90; i++) say(".", "assistant");
  say(" delete");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["Do not delete"]);
});

it("keeps a word split across the handoff and sends one result to the latest id", async () => {
  const { say, delegate, submit } = await connect();
  say("프로세");
  delegate("one");
  vi.advanceTimersByTime(1499);
  say("서 수");
  delegate("two");
  delegate("one");
  vi.advanceTimersByTime(1500);
  row("assistant", "16");
  vi.advanceTimersByTime(300);
  delegate("three");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["프로세서 수"]);
  expect(env.speak).toHaveBeenCalledExactlyOnceWith("two", "16");
});

it("drops a held delegation when the same bot switches chat sessions", async () => {
  Object.assign(env.chat, { sessionId: "before" });
  const { say, delegate, submit } = await connect();
  say("private task");
  delegate("one");
  Object.assign(env.chat, { sessionId: "after" });
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.close).toHaveBeenCalledOnce();
});

it("prioritizes a correction over old history at the bridge context limit", async () => {
  const { say, delegate, submit } = await connect();
  say("old");
  say("a".repeat(6100), "assistant");
  vi.advanceTimersByTime(1550);
  say("Check A.");
  delegate("one");
  say(" No, B only.");
  vi.advanceTimersByTime(1500);
  const context = submit.mock.calls[0][1].voice_context!;
  expect(context.length).toBeLessThanOrEqual(6000);
  expect(context.endsWith("User: Check A. No, B only.")).toBe(true);
});

it.each(["unmount", "pagehide"])("does not start a call when %s beats status resolution", async (why) => {
  open();
  if (why === "unmount") for (const cleanup of env.cleanups.splice(0)) cleanup();
  else window.dispatchEvent(new Event("pagehide"));
  await vi.advanceTimersByTimeAsync(0);
  expect(env.handlers).toBeNull();
});

it.each(["grant", "deny"])("resets Chained immediately if hidden before a late mic %s", async (outcome) => {
  env.mode = "chained";
  const stop = vi.fn();
  let finish!: () => void;
  const getUserMedia = vi.fn(() => new Promise((resolve, reject) => {
    finish = () => outcome === "grant" ? resolve({ getTracks: () => [{ stop }] }) : reject(new Error("denied"));
  }));
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  open();
  await vi.advanceTimersByTimeAsync(0);
  expect(getUserMedia).toHaveBeenCalledOnce();
  expect(env.update).toHaveBeenLastCalledWith("connecting");
  window.dispatchEvent(new Event("pagehide"));
  expect(env.update).toHaveBeenLastCalledWith("idle");
  env.update.mockClear();
  finish();
  await vi.advanceTimersByTimeAsync(0);
  expect(env.update).not.toHaveBeenCalled();
  expect(stop).toHaveBeenCalledTimes(outcome === "grant" ? 1 : 0);
});

it.each([
  ["Check logical processors. ", "Tell me the count."],
  ["삭제하지 말고 ", "목록만 보여 줘"],
  ["프로세", "서 수"],
])("keeps interleaved user deltas once: %s", async (first, last) => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say(first);
  say("Sure", "assistant");
  say(last);
  delegate("two");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", first + last]);
});

it("does not join a settled previous exchange to an interleaved request", async () => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("old topic");
  say("reply", "assistant");
  vi.advanceTimersByTime(2500);
  say("new topic");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "new topic"]);
});

it("preserves an interleaved request after an older unrelated exchange", async () => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("old topic");
  say("reply", "assistant");
  vi.advanceTimersByTime(2500);
  say("Do not delete. ");
  say("Okay", "assistant");
  say("List only.");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "Do not delete. List only."]);
});

it("does not run an interrupted request after a stop command", async () => {
  const { say, delegate, submit, end } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("do this ");
  say("Okay", "assistant");
  say("취소");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(env.close).toHaveBeenCalledOnce();
  end();
});

it.each([" ", "", "  "])("ignores trailing whitespace %j on a settled exchange", async (space) => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("old topic ");
  say("reply", "assistant");
  say(space);
  vi.advanceTimersByTime(2500);
  say("new topic");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "new topic"]);
});

it.each([["st", "op"], ["취", "소"], ["end ", "call"]])("honors a split cancellation starting with %s", async (prefix, suffix) => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("Delete file. ");
  say("Okay", "assistant");
  say(prefix);
  say("...", "assistant");
  say(suffix);
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first"]);
  expect(env.close).toHaveBeenCalledOnce();
});

it.each([
  ["Define non", "st", "op"],
  ["Define non", "", "stop"],
  ["Explain good", "b", "ye"],
  ["예약", "취", "소"],
])("does not turn the end of a word into a stop after %s", async (prefix, mid, tail) => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say(prefix);
  say("Okay", "assistant");
  say(mid);
  say("...", "assistant");
  say(tail);
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", prefix + mid + tail]);
  expect(env.close).not.toHaveBeenCalled();
});

it.each([" ", ".", "!"])("keeps a stop boundary at %j before a cancellation", async (separator) => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("Look up flights");
  say(separator);
  say("Okay", "assistant");
  say("st");
  say("...", "assistant");
  say("op");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledOnce();
  expect(env.close).toHaveBeenCalledOnce();
});

it("keeps a stop word inside a longer phrase as ordinary text", async () => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("Check ");
  say("Okay", "assistant");
  say("st");
  say("...", "assistant");
  say("op times");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "Check stop times"]);
});

it("never promotes assistant context when the latest user turn is whitespace", async () => {
  const { say, delegate, submit } = await call();
  row("assistant", "done");
  vi.advanceTimersByTime(300);
  say("check status");
  say("I will check", "assistant");
  say(" ");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledTimes(1);
});

// Replay real reducer transitions, including the optimistic row being replaced between polls.
async function reducerChat(empty = false) {
  const { reduce, initialState } = await vi.importActual<typeof import("../../state/store")>("../../state/store");
  let state = initialState();
  if (!empty) state = reduce(state, { type: "local.user", id: "0", bot: "bot", text: "first", now: 1000 });
  const dispatch = (action: Action) => {
    state = reduce(state, action);
    Object.assign(env.chat, state.chats.bot);
    for (const notify of env.listeners) notify();
  };
  return dispatch;
}

it.each(["during", "before", "admitted", "failed during"])("isolates an optimistic typed send before turn.start: %s", async when => {
  const dispatch = await reducerChat(true);
  const { say, delegate, submit } = await connect();
  const bot = "bot", id = "local-1";
  submit.mockImplementation(text => dispatch({ type: "local.user", bot, id: "local-2", text, now: 2500 }));
  const typed = () => dispatch({ type: "local.user", bot, id, text: "typed task", now: 2000 });
  if (when === "before" || when === "admitted") typed();
  if (when === "admitted") dispatch({ type: "send.ok", bot, id, admissionKey: "typed", now: 2100 });
  say("voice task");
  delegate("one");
  vi.advanceTimersByTime(1499);
  if (when === "during" || when === "failed during") typed();
  if (when === "failed during") dispatch({ type: "send.failed", bot, id, error: "offline" });
  vi.advanceTimersByTime(1);
  if (when !== "failed during") {
    dispatch({ type: "event", now: 2600, ev: { event: "turn.start", bot } });
    dispatch({ type: "event", now: 2700, ev: { event: "delta", bot, text: "Private typed answer." } });
    vi.advanceTimersByTime(300);
    dispatch({ type: "event", now: 3000, ev: { event: "turn.end", bot, outcome: "done" } });
  }
  vi.advanceTimersByTime(300);
  expect.soft(env.speak.mock.calls).toEqual([["one", expect.stringContaining("still in progress")]]);
  expect(submit).not.toHaveBeenCalled();
  say("fresh");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh"]);
});

it.each([{ queue: ["held"] }, { stale: true }, { steering: "typed" }])("respects the chat send gate: %j", async gate => {
  const { say, delegate, submit } = await connect();
  Object.assign(env.chat, gate);
  say("do not bypass the queue");
  delegate("one");
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledWith("one", expect.stringContaining("still in progress"));
});

it.each(["before", "during", "after"])("accepts fresh speech with file ack %s its turn", async when => {
  const dispatch = await reducerChat(true);
  const bot = "bot", id = "local-file";
  const { say, delegate, submit } = await connect();
  // The previous turn ended during upload. The queued send is now first in line.
  dispatch({ type: "local.user", bot, id, text: "check attachment", queued: true, now: 1100 });
  const ack = (now: number) => dispatch({ type: "send.ok", bot, id, paused: !!env.chat.turn, admissionKey: "file", now });
  if (when === "before") ack(1150);
  dispatch({ type: "event", now: 1200, ev: { event: "turn.start", bot } });
  if (when === "during") ack(1250);
  dispatch({ type: "event", now: 1300, ev: { event: "turn.end", bot, outcome: "done" } });
  if (when === "after") ack(1350);
  expect.soft(env.chat.items[0].waiting).toBeFalsy();
  say("fresh voice");
  delegate("v");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh voice"]);
});

it.each(["early ack", "late ack", "before ack", "legacy", "legacy keyless", "legacy status", "status", "failed"])("isolates a goal notice: %s", async when => {
  const dispatch = await reducerChat(true);
  const bot = "bot", id = "local-goal";
  const { say, delegate, submit } = await connect();
  const status = when.endsWith("status");
  const legacy = when.startsWith("legacy");
  const pending = !status && when !== "failed";
  dispatch({ type: "local.user", bot, id, text: status ? "/GOAL status" : "/goal check files", now: 1000 });
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot, ...(legacy ? {} : { goal_pending: !status }) } });
  dispatch({ type: "event", now: 1200, ev: { event: "message", bot, id: "note", text: "안내" } });
  dispatch({ type: "event", now: 1300, ev: { event: "turn.end", bot, outcome: "done", answer_id: "note" } });
  const ack = (now: number) => dispatch({ type: "send.ok", bot, id, now, inputId: "input", admissionKey: status || when === "legacy keyless" ? undefined : "typed" });
  if (!pending && !status) dispatch({ type: "send.failed", bot, id, error: "offline" });
  else if (when !== "late ack" && when !== "before ack") ack(1400);
  if (pending) {
    submit.mockImplementation(text => dispatch({ type: "local.user", bot, id: "local-2", text, now: 3000 }));
    say("new voice question");
    delegate("one");
    vi.advanceTimersByTime(1500);
    if (when === "before ack") ack(3050);
    dispatch({ type: "event", now: 3100, ev: { event: "turn.start", bot, ...(legacy ? {} : { admission_key: "typed" }) } });
    dispatch({ type: "event", now: 3200, ev: { event: "delta", bot, text: "Typed task result." } });
    vi.advanceTimersByTime(300);
    expect.soft(submit).not.toHaveBeenCalled();
    expect(env.speak.mock.calls).toEqual([["one", expect.stringContaining("still in progress")]]);
    dispatch({ type: "event", now: 3600, ev: { event: "turn.end", bot, outcome: "done" } });
    if (when === "late ack") ack(3650);
  }
  say("fresh");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh"]);
});

it.each(["voice", "other"])("only speaks an admitted turn after its matching receipt: %s", async key => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot, admission_key: key } });
  dispatch({ type: "event", now: 1200, ev: { event: "delta", bot, text: "Private result." } });
  vi.advanceTimersByTime(300);
  expect.soft(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "send.ok", bot, id: "0", admissionKey: "voice", now: 1550 });
  vi.advanceTimersByTime(300);
  if (key === "voice") expect(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "event", now: 1900, ev: { event: "message", bot, id: "a", text: "Private result." } });
  dispatch({ type: "event", now: 2000, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(600);
  expect(env.speak).toHaveBeenCalledExactlyOnceWith("one", key === "voice" ? "Private result." : expect.stringContaining("check the chat"));
});

it.each(["file", "goal"])("a different admission before the receipt cannot finish a pending %s", async kind => {
  const dispatch = await reducerChat(true);
  const bot = "bot", id = "local-pending";
  const { say, delegate, submit } = await connect();
  dispatch({ type: "local.user", bot, id, text: kind === "goal" ? "/goal search" : "attachment", queued: kind === "file", now: 1000 });
  if (kind === "goal") {
    dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot, goal_pending: true } });
    dispatch({ type: "event", now: 1200, ev: { event: "turn.end", bot, outcome: "done" } });
  }
  const finish = (key: string, now: number) => {
    dispatch({ type: "event", now, ev: { event: "turn.start", bot, admission_key: key } });
    dispatch({ type: "event", now: now + 50, ev: { event: "turn.end", bot, outcome: "done" } });
  };
  finish("other", 1300);
  say("too soon");
  delegate("foreign");
  vi.advanceTimersByTime(1500);
  expect.soft(submit).not.toHaveBeenCalled();
  dispatch({ type: "send.ok", bot, id, admissionKey: "mine", inputId: "i", paused: kind === "file", now: 3000 });
  dispatch({ type: "local.user", bot, id: "local-another", text: "failed", now: 3100 });
  dispatch({ type: "send.failed", bot, id: "local-another", error: "failed" });
  say("still waiting");
  delegate("wait");
  vi.advanceTimersByTime(1500);
  expect.soft(submit).not.toHaveBeenCalled();
  finish("mine", 5000);
  say("ready");
  delegate("ok");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["ready"]);
});

it.each(["mine", "other"])("matches a persistent input added after turn.end: %s", async key => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  dispatch({ type: "event", now: 1000, ev: { event: "turn.start", bot, admission_key: key } });
  dispatch({ type: "event", now: 1100, ev: { event: "turn.end", bot, outcome: "done" } });
  // The foreground persistent action inserts its user row only after receiving the receipt.
  dispatch({ type: "local.user", bot, id: "local-task", text: "/persistent start check", now: 1200 });
  dispatch({ type: "send.ok", bot, id: "local-task", inputId: "task", admissionKey: "mine", now: 1201 });
  const { say, delegate, submit } = await connect();
  say("fresh");
  delegate("v");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(key === "mine" ? ["fresh"] : []);
});

it("dropping a queued goal releases only fresh speech", async () => {
  const dispatch = await reducerChat(true);
  const { say, delegate, submit } = await connect();
  const bot = "bot", id = "local-held";
  say("do not replay");
  delegate("old");
  dispatch({ type: "local.user", bot, id, text: "/goal check", held: true, now: 1000 });
  dispatch({ type: "queue.drop", bot, id });
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  say("fresh");
  delegate("new");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh"]);
});

it("does not compete with a persistent tick awaiting admission", async () => {
  const { say, delegate, submit } = await connect();
  Object.assign(env.chat, { persistentStarts: [{ id: 1 }] });
  say("overlap");
  delegate("early");
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  Object.assign(env.chat, { persistentStarts: [] });
  say("fresh");
  delegate("late");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["fresh"]);
});

it("never forwards another admission's completed answer between polls", async () => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "send.ok", bot, id: "0", admissionKey: "mine", now: 1050 });
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot, admission_key: "other" } });
  dispatch({ type: "event", now: 1150, ev: { event: "message", bot, id: "other", text: "Private result." } });
  dispatch({ type: "event", now: 1200, ev: { event: "turn.end", bot, outcome: "done", answer_id: "other" } });
  vi.advanceTimersByTime(300);
  expect(env.speak.mock.calls).toEqual([["one", expect.stringContaining("check the chat")]]);
});

it("does not overtake a second waiting row when the first typed turn ends", async () => {
  const dispatch = await reducerChat(true);
  const bot = "bot";
  for (const id of ["local-1", "local-2"]) {
    dispatch({ type: "local.user", bot, id, text: id, now: 1000 });
    dispatch({ type: "send.ok", bot, id, paused: true, now: 1100 });
  }
  const finish = () => {
    dispatch({ type: "event", now: 1200, ev: { event: "turn.start", bot } });
    dispatch({ type: "event", now: 1300, ev: { event: "turn.end", bot, outcome: "done" } });
  };
  finish();
  expect(env.chat.items[1]).toMatchObject({ id: "local-2", waiting: true });
  const { say, delegate, submit } = await connect();
  say("too soon");
  delegate("one");
  vi.advanceTimersByTime(1500);
  expect(submit).not.toHaveBeenCalled();
  expect(env.speak).toHaveBeenCalledWith("one", expect.stringContaining("still in progress"));
  finish();
  say("ready");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["ready"]);
});

it("settles a confirmed preview only after the reducer marks the turn done", async () => {
  const dispatch = await reducerChat();
  const { say, delegate, submit } = await call();
  const bot = "bot";
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot } });
  dispatch({ type: "event", now: 1200, ev: { event: "progress", bot, id: "p", text: "Tests passed.", already_streamed: false } });
  dispatch({ type: "event", now: 1300, ev: { event: "message", bot, id: "final", text: "", settles_progress: true } });
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "event", now: 1400, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(300);
  expect(env.speak).toHaveBeenCalledWith("one", "Tests passed.");
  say("next");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledTimes(2);
});

it("follows an admitted request through a paused chat reload between polls", async () => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "send.ok", bot, id: "0", inputId: "i", admissionKey: "a", paused: true, now: 1100 });
  dispatch({ type: "chat.opened", bot, now: 1200, res: { session_id: "s", running: false, model: "m", provider: "p", reasoning: "high",
    messages: [{ role: "user", text: "first", ts: 1, id: "saved", admission_key: "a" }] } });
  expect(env.chat.items.at(-1)).toMatchObject({ id: "saved", inputId: "i", admissionKey: "a" });
  dispatch({ type: "event", now: 1300, ev: { event: "turn.start", bot } });
  dispatch({ type: "event", now: 1400, ev: { event: "message", bot, id: "final", text: "result" } });
  dispatch({ type: "event", now: 1500, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(300);
  expect(env.speak).toHaveBeenCalledWith("one", "result");
});

it("releases an ended turn whose named answer never arrives, without replay", async () => {
  const { say, delegate, submit } = await call();
  Object.assign(env.chat, { lastTurn: { id: "done", outcome: "done", answerId: "missing" } });
  vi.advanceTimersByTime(30_000);
  expect(env.speak).toHaveBeenCalledWith("one", expect.stringContaining("check the chat"));
  say("new task");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "new task"]);
});

it("never interrupts and resubmits a repeated delegation", async () => {
  const { stop, submit, delegate, say } = await call();
  env.chat.turn = { id: "run", streaming: "" };
  say("second");
  delegate("one");
  vi.advanceTimersByTime(1500);
  expect(stop).not.toHaveBeenCalled();
  expect(submit).toHaveBeenCalledTimes(1);
});

it("does not replay earlier speech or use an assistant reply as a command", async () => {
  const { submit, delegate, say } = await call();
  row("assistant", "answer");
  vi.advanceTimersByTime(300);
  say("answer", "assistant");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit).toHaveBeenCalledTimes(1);
  say("second");
  delegate("three");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "second"]);
});

it("does not replay old speech when a timestamp window omits the last consumed fragment", async () => {
  const { say, delegate, submit } = await call();
  row("assistant", "answer");
  vi.advanceTimersByTime(300);
  say("reply", "assistant");
  delegate("two");
  vi.advanceTimersByTime(1500);
  const context = env.handlers!.onDelegation;
  const previous = { speaker: "user" as const, text: "previous", startMs: 0, endMs: 30 };
  env.handlers!.onTranscript?.(previous);
  const later = { speaker: "assistant" as const, text: "ok", startMs: 0, endMs: 10 };
  env.handlers!.onTranscript?.(later);
  context("three", [previous, later]);
  vi.advanceTimersByTime(1500);
  row("assistant", "result");
  vi.advanceTimersByTime(300);
  const late = { speaker: "assistant" as const, text: "ok", startMs: 300_015, endMs: 300_020 };
  env.handlers!.onTranscript?.(late);
  context("four", [previous, late]);
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "previous"]);
});

it("keeps the request through a slow start and a long running turn", async () => {
  await call();
  vi.advanceTimersByTime(20_000);
  env.chat.turn = { id: "run", streaming: "" };
  vi.advanceTimersByTime(45_000);
  env.chat.turn = null;
  row("assistant", "answer");
  vi.advanceTimersByTime(300);
  expect(env.speak).toHaveBeenCalledWith("one", "answer");
});

it("does not attribute another user's reply to the pending delegation", async () => {
  await call();
  row("user", "unrelated");
  row("assistant", "not ours");
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
});

it("leaves the answer in chat and surfaces a failed handoff without retrying", async () => {
  const { submit } = await call();
  env.speak.mockReturnValueOnce(false);
  row("assistant", "answer");
  vi.advanceTimersByTime(1000);
  expect(env.close).toHaveBeenCalledTimes(1);
  expect(env.update).toHaveBeenCalledWith(expect.objectContaining({ head: "voice.liveEnded" }));
  expect(env.chat.items.at(-1)?.text).toBe("answer");
  expect(env.speak).toHaveBeenCalledTimes(1);
  expect(submit).toHaveBeenCalledTimes(1);
});

it("does not confuse an interim note with the actual answer that arrives after turn.end", async () => {
  await call();
  env.chat.turn = { id: "run", streaming: "" };
  vi.advanceTimersByTime(300);
  env.chat.turn = null;
  Object.assign(env.chat, { lastTurn: { id: "run", outcome: "done", answerId: "final" } });
  row("assistant", "intermediate");
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
  env.chat.items.push({ kind: "assistant", text: "result", id: "final", ts: 2 });
  vi.advanceTimersByTime(300);
  expect(env.speak).toHaveBeenCalledWith("one", "result");
});

it("releases a failed turn missed between polls without claiming success", async () => {
  const { say, delegate, submit } = await call();
  Object.assign(env.chat, { lastTurn: { id: "fast", outcome: "error" } });
  vi.advanceTimersByTime(300);
  say("next");
  delegate("two");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "next"]);
});

it("isolates a busy follow-up and dispatches only genuinely new speech after completion", async () => {
  const { say, delegate, submit, stop } = await call();
  env.chat.turn = { id: "run", streaming: "" };
  say("busy");
  delegate("two");
  vi.advanceTimersByTime(1500);
  vi.advanceTimersByTime(300);
  env.chat.turn = null;
  row("assistant", "result");
  vi.advanceTimersByTime(300);
  expect(env.speak).toHaveBeenCalledWith("one", "result");
  expect(stop).not.toHaveBeenCalled();
  say("next");
  delegate("three");
  vi.advanceTimersByTime(1500);
  expect(submit.mock.calls.map(c => c[0])).toEqual(["first", "next"]);
});

it("ignores late callbacks after hangup", async () => {
  const { say, delegate, submit, end } = await call();
  end();
  say("late");
  delegate("two");
  vi.advanceTimersByTime(1500);
  row("assistant", "late");
  vi.advanceTimersByTime(300);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(env.speak).not.toHaveBeenCalled();
});

it("keeps connecting until the channel is ready and ignores late readiness after hangup", async () => {
  const { end } = await connect();
  expect(env.update).toHaveBeenLastCalledWith("connecting");
  env.handlers!.onReady?.();
  expect(env.update).toHaveBeenLastCalledWith("listening");
  end();
  env.update.mockClear();
  env.handlers!.onReady?.();
  expect(env.update).not.toHaveBeenCalled();
});

it.each([true, false])("uses the latest speaking state when the channel opens (speaking=%s)", async speaking => {
  await connect();
  env.handlers!.onSpeakingChange?.(true);
  if (!speaking) env.handlers!.onSpeakingChange?.(false);
  expect(env.update).toHaveBeenLastCalledWith("connecting");
  env.handlers!.onReady?.();
  expect(env.update).toHaveBeenLastCalledWith(speaking ? "speaking" : "listening");
  env.handlers!.onSpeakingChange?.(false);
  expect(env.update).toHaveBeenLastCalledWith("listening");
});

it("clears a recoverable live warning on hangup without storing a fatal error", async () => {
  const { end } = await connect();
  env.update.mockClear();
  env.handlers!.onError("temporary", false);
  expect(env.update).toHaveBeenCalledWith(true);
  expect(env.update).not.toHaveBeenCalledWith(expect.objectContaining({ head: "voice.errFailed" }));
  end();
  expect(env.update).toHaveBeenCalledWith(false);
  expect(env.update).toHaveBeenLastCalledWith("idle");
});

it.each([600, 1800])("does not speak a draft before a tool appears %i ms later", async delay => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot } });
  dispatch({ type: "event", now: 1200, ev: { event: "delta", bot, text: "Approved." } });
  vi.advanceTimersByTime(delay);
  expect(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "event", now: 1300 + delay, ev: { event: "tool.start", bot, tool_id: "t", name: "terminal", detail: "check" } });
  vi.advanceTimersByTime(300);
  dispatch({ type: "event", now: 1600 + delay, ev: { event: "tool.end", bot, tool_id: "t", name: "terminal", ok: false, ms: 300 } });
  dispatch({ type: "event", now: 1700 + delay, ev: { event: "message", bot, id: "a", text: "Denied." } });
  dispatch({ type: "event", now: 1800 + delay, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(600);
  expect(env.speak.mock.calls).toEqual([["one", "Denied."]]);
});

it("does not announce a speculative result before a tool turn is confirmed", async () => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot } });
  dispatch({ type: "event", now: 1200, ev: { event: "tool.start", bot, tool_id: "t", name: "terminal", detail: "check" } });
  dispatch({ type: "event", now: 1300, ev: { event: "delta", bot, text: "Success." } });
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "event", now: 1400, ev: { event: "tool.end", bot, tool_id: "t", name: "terminal", ok: false, ms: 200 } });
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
  dispatch({ type: "event", now: 1500, ev: { event: "message", bot, id: "a", text: "Check failed." } });
  dispatch({ type: "event", now: 1600, ev: { event: "turn.end", bot, outcome: "done" } });
  vi.advanceTimersByTime(300);
  expect(env.speak.mock.calls).toEqual([["one", "Check failed."]]);
});

it.each([true, false])("gates draft speech on pending approval (waiting=%s)", async (waiting) => {
  const dispatch = await reducerChat();
  await call();
  const bot = "bot";
  dispatch({ type: "event", now: 1100, ev: { event: "turn.start", bot } });
  dispatch({ type: "event", now: 1200, ev: { event: "delta", bot, text: "Ready." } });
  if (waiting) dispatch({ type: "event", now: 1300, ev: { event: "approval.request", bot, request_id: "r", title: "Run?", command: "test", choices: ["once", "deny"] } });
  vi.advanceTimersByTime(300);
  expect(env.speak).not.toHaveBeenCalled();
  if (!waiting) {
    dispatch({ type: "event", now: 1700, ev: { event: "message", bot, id: "a", text: "Ready." } });
    dispatch({ type: "event", now: 1800, ev: { event: "turn.end", bot, outcome: "done" } });
    vi.advanceTimersByTime(600);
    expect(env.speak).toHaveBeenCalledExactlyOnceWith("one", "Ready.");
  }
});