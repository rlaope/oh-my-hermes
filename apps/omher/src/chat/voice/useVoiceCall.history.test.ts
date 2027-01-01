import type { ReactElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Bot, VoiceLiveHistoryMessage, VoiceLiveStatus } from "../../lib/protocol";
import type { MessageItem } from "../../state/store";
import type { VoiceCallCard } from "./VoiceCallCard";
import { useVoiceCall } from "./useVoiceCall";

function conversation(sessionId?: string | null, resetSeq?: number, text = "original") {
  const items: MessageItem[] = [
    { id: "1", kind: "user", text, ts: 1 },
    { id: "2", kind: "assistant", text: "reply", ts: 2 },
  ];
  return { loaded: true, sessionId, resetSeq, items, turn: null };
}

const info: VoiceLiveStatus = {
  mode: "gpt-live", supported: true, available: true, model: "fixed", voice: "sol",
  reason: null, stt: { enabled: false, provider: "", where: "off" }, tts: { provider: "", where: "off" },
  picker: { auth: "subscription", ready: ["subscription"], route: "subscription",
    modes: ["subscription"], voices: ["sol"], models: [] },
};

const env = vi.hoisted(() => ({
  chat: undefined as ReturnType<typeof conversation> | undefined,
  ready: () => {},
  slots: [] as unknown[], index: 0, cleanups: [] as (() => void)[],
  status: vi.fn<() => Promise<VoiceLiveStatus>>(), save: vi.fn<() => Promise<VoiceLiveStatus>>(),
  consent: vi.fn(), start: vi.fn(), session: vi.fn(), cancelDictation: vi.fn(),
}));

// Keep hook state across explicit renders so we can drive the real button and card callbacks in Node.
vi.mock("react", async load => ({
  ...await load<typeof import("react")>(),
  useRef: (current: unknown) => env.slots[env.index++] ??= { current },
  useState: (init: unknown) => {
    const i = env.index++;
    if (!(i in env.slots)) env.slots[i] = typeof init === "function" ? init() : init;
    return [env.slots[i], (next: unknown) => {
      env.slots[i] = typeof next === "function" ? next(env.slots[i]) : next;
    }];
  },
  useEffect: (effect: () => void | (() => void)) => {
    const i = env.index++;
    if (i in env.slots) return;
    env.slots[i] = true;
    const cleanup = effect();
    if (cleanup) env.cleanups.push(cleanup);
  },
}));
vi.mock("../../state/store", async load => ({
  ...await load<typeof import("../../state/store")>(),
  getStore: () => ({
    getState: () => ({ chats: { bot: env.chat } }),
    subscribe: () => () => {},
    actions: { voiceLiveStatus: env.status, voiceSetMode: env.save, voiceLiveSession: env.session },
  }),
}));
vi.mock("../../app/remote", async load => ({
  ...await load<typeof import("../../app/remote")>(), useServerMode: () => ({ mode: "local" }),
}));
vi.mock("./speech", () => ({ stopSpeech: vi.fn() }));
vi.mock("./voice", () => ({ canRecord: () => true, voiceAllowed: () => true, allowVoice: env.consent }));
vi.mock("./voiceLive", async load => ({
  ...await load<typeof import("./voiceLive")>(),
  VoiceLiveSession: class {
    constructor(handlers: { onReady(): void }, private exchange: (sdp: string, history: VoiceLiveHistoryMessage[]) => Promise<unknown>) {
      env.ready = handlers.onReady;
    }
    async start(history: VoiceLiveHistoryMessage[]) {
      await env.start(history);
      await this.exchange("offer", history);
    }
    close() {}
  },
}));

function render() {
  env.index = 0;
  return useVoiceCall({ bot: { name: "bot" } as Bot, chatKey: "bot", offline: false,
    onVoiceSend: vi.fn(), onStop: vi.fn(), cancelDictation: env.cancelDictation });
}
function open() {
  const button = render().button as ReactElement<{ children: ReactElement<{ onClick(): void }>[] }>;
  button.props.children[1].props.onClick();
}
function card() {
  const ui = render();
  expect(ui.cardOpen).toBe(true);
  return (ui.strip as ReactElement<Parameters<typeof VoiceCallCard>[0]>).props;
}
function defer() {
  let resolve!: (value: VoiceLiveStatus) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<VoiceLiveStatus>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve: () => resolve(info), reject: () => reject(new Error("offline")) };
}
const flush = () => vi.advanceTimersByTimeAsync(0);
function noCall() {
  expect(env.consent).not.toHaveBeenCalled();
  expect(env.cancelDictation).not.toHaveBeenCalled();
  expect(env.start).not.toHaveBeenCalled();
  expect(env.session).not.toHaveBeenCalled();
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal("window", Object.assign(new EventTarget(), { setInterval, clearInterval, setTimeout, clearTimeout }));
  vi.stubGlobal("document", new EventTarget());
  vi.stubGlobal("requestAnimationFrame", vi.fn());
  env.status.mockResolvedValue(info);
  env.chat = conversation("old", 0);
  open();
  await flush();
});
afterEach(() => {
  for (const cleanup of env.cleanups.splice(0)) cleanup();
  env.slots.length = 0;
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

function startChecking() {
  const check = defer();
  env.status.mockReturnValueOnce(check.promise);
  card().onStart("gpt-live");
  expect(card().checking).toBe(true);
  noCall();
  return check;
}

function reopenDuringSave() {
  const save = defer();
  env.save.mockReturnValueOnce(save.promise);
  card().onSetting({ field: "voice", value: "sol", route: "subscription" });
  card().onCancel();
  open();
  expect(card().checking).toBe(true);
  return save;
}

const changes = ["session", "reset", "delete", "assign"] as const;
function replace(change: typeof changes[number]) {
  if (change === "delete") env.chat = undefined;
  else Object.assign(env.chat!, conversation(change === "reset" ? "old" : "new", change === "reset" ? 1 : 0, "replacement"));
}
for (const change of changes) {
  it(`withdraws Start on same-key ${change} before consent or media`, async () => {
    if (change === "assign") env.chat = conversation(undefined, 0);
    if (change === "delete") env.chat = conversation();
    const check = startChecking();
    replace(change);
    check.resolve();
    await flush();
    noCall();
    expect(render().cardOpen).toBe(false);
  });

  it(`dismisses a reopened picker on ${change} while saving`, async () => {
    if (change === "assign") env.chat = conversation(undefined, 0);
    if (change === "delete") env.chat = conversation();
    const save = reopenDuringSave();
    replace(change);
    save.resolve();
    await flush();
    expect(env.status).toHaveBeenCalledTimes(1);
    expect(render().cardOpen).toBe(false);
    noCall();
  });
}

it.each(["resolve", "reject"] as const)("ignores stale readback after reopening: %s", async result => {
  const save = reopenDuringSave();
  const check = defer();
  env.status.mockReturnValueOnce(check.promise);
  save.resolve();
  await flush();
  expect(env.status).toHaveBeenCalledTimes(2);
  replace("reset");
  check[result]();
  await flush();
  expect(render().cardOpen).toBe(false);
  noCall();
});

it("only refreshes the newest card when two generations await the same save", async () => {
  const save = reopenDuringSave();
  card().onCancel();
  replace("session");
  open();
  expect(card().checking).toBe(true);
  save.resolve();
  await flush();
  expect(env.status).toHaveBeenCalledTimes(2);
  expect(card().checking).toBe(false);
  noCall();
});

it("dismisses a failed Start check for a replaced chat", async () => {
  const check = startChecking();
  replace("session");
  check.reject();
  await flush();
  expect(render().cardOpen).toBe(false);
  noCall();
});

it("shows a failed check for the same chat without starting", async () => {
  startChecking().reject();
  await flush();
  expect(card()).toMatchObject({ checking: false, failed: true });
  noCall();
});

it.each(["resolve", "reject"] as const)("keeps a new Start pending when a cancelled check settles: %s", async result => {
  const old = startChecking();
  card().onCancel();
  replace("session");
  open();
  await flush();
  const next = startChecking();
  old[result]();
  await flush();
  expect(card().checking).toBe(true);
  noCall();
  next.resolve();
  await flush();
  expect(env.consent).toHaveBeenCalledTimes(1);
  expect(env.start).toHaveBeenCalledTimes(1);
  expect(env.session).toHaveBeenCalledTimes(1);
  expect(env.session.mock.calls[0][2][0].content[0].text).toBe("replacement");
});

it.each(["delete", "assign"] as const)("withdraws seeded SDP on chat %s even after a poll", async change => {
  env.chat = conversation();
  const ice = defer();
  env.start.mockReturnValueOnce(ice.promise);
  card().onStart("gpt-live");
  await flush();
  expect(env.start.mock.calls[0][0][0].content[0].text).toBe("original");
  expect(env.session).not.toHaveBeenCalled();
  if (change === "delete") env.chat = undefined;
  else Object.assign(env.chat, conversation("first", undefined, "replacement"));
  await vi.advanceTimersByTimeAsync(300);
  ice.resolve();
  await flush();
  expect(env.session).not.toHaveBeenCalled();
  expect(render().active).toBe(false);
});

it("allows the initial chat load during SDP when there was no seed", async () => {
  env.chat = { ...conversation(null), loaded: false, items: [] };
  const ice = defer();
  env.start.mockReturnValueOnce(ice.promise);
  card().onStart("gpt-live");
  await flush();
  expect(env.start).toHaveBeenCalledWith([]);
  env.chat = conversation("first");
  ice.resolve();
  await flush();
  expect(env.session).toHaveBeenCalledTimes(1);
  expect(env.session.mock.calls[0][2]).toEqual([]);
});

it("adopts the first chat ID after connection but not a later replacement", async () => {
  env.chat = conversation(null);
  card().onStart("gpt-live");
  await flush();
  expect(env.session).toHaveBeenCalledTimes(1);
  env.ready();
  env.chat = conversation("first");
  await vi.advanceTimersByTimeAsync(300);
  expect(render().active).toBe(true);
  env.chat = conversation("second");
  await vi.advanceTimersByTimeAsync(300);
  expect(render().active).toBe(false);
});
