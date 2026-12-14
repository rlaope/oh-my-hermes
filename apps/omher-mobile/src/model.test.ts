import { describe, expect, it, vi } from "vitest";
import type { Bot } from "../../omher/src/lib/protocol";
import { BACKGROUND_OPENS, MobileStore, RECONNECT_DELAYS, voiceScope, type Schedule } from "./model";
import { MobileBridge } from "./transport";
import { connectionFailure, forwardedUrl, type Forward, type ManualServer, type SshServer, type SshTunnels } from "./tunnel";
import { iosDevice, readShortcut } from "./shortcuts";
import { voiceInfoOnce } from "../../omher/src/chat/voice/speech";

const BOT: Bot = {
  name: "kami", display_name: "Kami", is_default: true, model: "test", provider: "test",
  description: "", status: "online", running: false,
};
const TOKENS = ["a".repeat(32), "b".repeat(32)];
const north: ManualServer = { id: "north", kind: "manual", label: "North", host: "north.example", port: 4101 };
const south: ManualServer = { ...north, id: "south", label: "South", host: "south.example", port: 4102 };
const native: SshServer = { ...north, kind: "ssh", port: 22, user: "operator", pinned: "SHA256:" + "A".repeat(43) };
const routes = [north, south].map(({ id }) => ({ serverId: id, bot: BOT.name }));

type Frame = { id: string; op: string; [field: string]: unknown };

function fakeBridge(roster: { bots: Bot[] } = { bots: [BOT, { ...BOT, name: "other:kami" }] }, hold: readonly string[] = []) {
  const sockets = new Map<number, FakeSocket>();
  class FakeSocket {
    readyState = 0;
    onopen?: () => void;
    onclose?: () => void;
    onmessage?: (event: { data: string }) => void;
    readonly endpoint: URL;
    readonly requests: Frame[] = [];
    readonly delayed = new Set<string>(hold);
    readonly answered = new Set<string>();
    constructor(url: string) {
      this.endpoint = new URL(url);
      sockets.set(Number(this.endpoint.port), this);
      queueMicrotask(() => {
        if (this.readyState !== 0) return;
        this.readyState = 1;
        this.onopen?.();
      });
    }
    send(data: string) {
      const request = JSON.parse(data) as Frame;
      this.requests.push(request);
      if (this.delayed.has(request.op)) return;
      const response = request.op === "bots.list" ? { bots: roster.bots }
        : request.op === "chat.open" ? { session_id: "main", running: false, messages: [] }
        : request.op === "chat.send" ? { input_id: "send-1" }
        : {};
      queueMicrotask(() => this.reply(request.id, response));
    }
    waiting(op: string) {
      return this.requests.filter((frame) => frame.op === op && !this.answered.has(frame.id));
    }
    reply(id: string, result: unknown) {
      this.answered.add(id);
      this.onmessage?.({ data: JSON.stringify({ id, ok: true, result }) });
    }
    emit(event: string, fields: Record<string, unknown> = {}) {
      this.onmessage?.({ data: JSON.stringify({ event, bot: BOT.name, ...fields }) });
    }
    close() {
      if (this.readyState === 3) return;
      this.readyState = 3;
      this.onclose?.();
    }
  }
  const bridge = vi.fn((forward: Forward) => new MobileBridge(forward, FakeSocket as unknown as typeof WebSocket));
  return { bridge, sockets };
}

describe("mobile bridge", () => {
  it("validates loopback endpoints and denies unrelated ops, folder chats and attachments", async () => {
    const { bridge, sockets } = fakeBridge();
    const client = bridge({ port: north.port, token: TOKENS[0] });
    await client.connect();
    const socket = sockets.get(north.port)!;
    expect(socket.endpoint.toString()).toBe(`ws://127.0.0.1:${north.port}/?token=${TOKENS[0]}`);
    expect(() => forwardedUrl({ port: 0, token: TOKENS[0] })).toThrow();
    expect(() => forwardedUrl({ port: north.port, token: "other" })).toThrow();
    const request = (op: string, params: object) => client.request(op as never, params as never);
    for (const [op, params] of [
      ["thread.open", { bot: "kami", thread: "123" }],
      ["rooms.list", { bot: "kami" }],
      ["voice.info", { bot: "peer:kami" }],
      ["chat.open", { bot: "__proto__" }],
      ["chat.interrupt", { bot: "kami", session: "folder" }],
      ["chat.send", { bot: "kami", text: "Hi", auto_thread: true }],
      ["chat.send", { bot: "kami", text: "Hi", auto_thread: false, attachment_ids: ["123"] }],
    ] as const) {
      await expect(request(op, params)).rejects.toMatchObject({ code: "mobile_scope", sent: false });
    }
    expect(socket.requests).toEqual([]);
    client.close();
  });
});

describe("mobile server state", () => {
  it("isolates same-name bots, concurrent answers, voice routes and transport loss", async () => {
    const { bridge, sockets } = fakeBridge();
    const save = vi.fn();
    const store = new MobileStore({ servers: [north, south], bridge, save });
    expect(sockets.size).toBe(0);
    await Promise.all([store.connect(north, TOKENS[0]), store.connect(south, TOKENS[1])]);
    await Promise.all(routes.map((route) => store.open(route)));
    const a = sockets.get(north.port)!;
    const b = sockets.get(south.port)!;
    expect(store.view(north.id)?.turnState.bots.map((bot) => bot.name)).toEqual([BOT.name]);
    expect(JSON.stringify(save.mock.calls)).not.toContain(TOKENS[0]);
    expect(JSON.stringify(save.mock.calls)).not.toContain(TOKENS[1]);
    await store.send(routes[0], "North message");
    a.emit("turn.start");
    a.emit("delta", { text: "North " });
    a.emit("message", { id: "reply", text: "North reply" });
    a.emit("turn.end", { outcome: "done" });
    expect(store.view(north.id)?.turnState.chats[BOT.name].messages.map((message) => message.text)).toEqual(["North message", "North reply"]);
    expect(store.view(south.id)?.turnState.chats[BOT.name].messages).toEqual([]);
    const request = { request_id: "same", title: "Approval", choices: ["deny", "once"], command: "" };
    a.emit("approval.request", request);
    b.emit("approval.request", request);
    b.emit("approval.request", { ...request, request_id: "folder", session: "other-chat" });
    const items = store.view(south.id)!.turnState.chats[BOT.name].items;
    const ask = items.find((item) => item.kind === "approval");
    expect(ask).toBeDefined();
    expect(items.filter((item) => item.kind === "approval")).toHaveLength(1);
    if (!ask || ask.kind !== "approval") throw new Error("Missing approval");
    b.delayed.add("approval.respond");
    const answer = store.answer(routes[1], ask, "once");
    expect(store.askPending(store.view(south.id)!, BOT.name, ask)).toBe(true);
    await expect(store.answer(routes[1], ask, "deny")).rejects.toBeDefined();
    const sent = b.requests.find((frame) => frame.op === "approval.respond")!;
    b.reply(sent.id, {});
    await answer;
    expect(a.requests.some((frame) => frame.op === "approval.respond")).toBe(false);
    const northVoice = store.voiceKey(routes[0]);
    await store.voiceRequest(northVoice, "voice.info", {});
    a.close();
    expect(store.view(north.id)?.status).toBe("offline");
    await expect(store.send(routes[0], "Will not send")).rejects.toMatchObject({ sent: false });
    await expect(store.voiceRequest(northVoice, "voice.info", {})).rejects.toBeDefined();
    await store.send(routes[1], "South message");
    await store.connect(north, TOKENS[0]);
    await expect(store.voiceRequest(northVoice, "voice.info", {})).rejects.toBeDefined();
    expect(b.requests.filter((frame) => frame.op === "chat.send")).toHaveLength(1);
    store.disconnect(north.id);
    store.disconnect(south.id);
  });

  it("disconnects promptly before native registration and fences a late successful forward", async () => {
    const { bridge } = fakeBridge();
    let complete!: (forward: Forward) => void;
    const ssh: SshTunnels = {
      publicKey: vi.fn(), fingerprint: vi.fn(), disconnect: vi.fn(async () => {}),
      connect: vi.fn(() => new Promise<Forward>((resolve) => { complete = resolve; })),
    };
    const store = new MobileStore({ ssh, servers: [native], bridge, save: vi.fn() });
    const first = store.connect(native).catch((error) => error);
    await vi.waitFor(() => expect(ssh.connect).toHaveBeenCalledTimes(1));
    const resolveLate = complete;
    store.disconnect(native.id);
    expect(ssh.disconnect).toHaveBeenCalledWith(native.id);
    expect(store.view(native.id)?.status).toBe("offline");
    const second = store.connect(native);
    expect(ssh.connect).toHaveBeenCalledTimes(1);
    resolveLate({ port: north.port, token: TOKENS[0] });
    await first;
    await vi.waitFor(() => expect(ssh.connect).toHaveBeenCalledTimes(2));
    expect(ssh.disconnect).toHaveBeenCalledTimes(2);
    expect(bridge).not.toHaveBeenCalled();
    complete({ port: north.port, token: TOKENS[1] });
    await second;
    expect(bridge).toHaveBeenCalledExactlyOnceWith({ port: north.port, token: TOKENS[1] });
    store.disconnect(native.id);
  });

  it("requires explicit first connect and reuses only the confirmed pin on native network recovery", async () => {
    const { bridge } = fakeBridge();
    const ssh: SshTunnels = {
      publicKey: vi.fn(), fingerprint: vi.fn(), disconnect: vi.fn(async () => {}),
      connect: vi.fn(async () => ({ port: north.port, token: TOKENS[0] })),
    };
    const store = new MobileStore({ ssh, servers: [native], bridge, save: vi.fn() });
    store.resumeNetwork();
    expect(ssh.connect).not.toHaveBeenCalled();
    await store.connect(native);
    store.suspendNetwork();
    store.resumeNetwork();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    expect(ssh.connect).toHaveBeenCalledTimes(2);
    expect(ssh.connect).toHaveBeenLastCalledWith(native);
    expect(ssh.fingerprint).not.toHaveBeenCalled();
    store.disconnect(native.id);
    store.resumeNetwork();
    expect(ssh.connect).toHaveBeenCalledTimes(2);
    expect(connectionFailure("The SSH host key changed. Check it.")).toBe("hostKeyChanged");
    expect(connectionFailure(new Error("The server refused the SSH key. Check it."))).toBe("publicKeyRefused");
  });
});

function manualClock() {
  const timers: { run: () => void; ms: number; cancelled: boolean }[] = [];
  const schedule: Schedule = (run, ms) => {
    const timer = { run, ms, cancelled: false };
    timers.push(timer);
    return () => { timer.cancelled = true; };
  };
  const live = () => timers.filter((timer) => !timer.cancelled);
  return { timers, schedule, live, fire: () => {
    const [timer] = live();
    if (!timer) throw new Error("No scheduled retry");
    timer.cancelled = true;
    timer.run();
  } };
}

function nativeTunnels() {
  let port = 5100;
  const outcomes: (Error | null)[] = [];
  const ssh: SshTunnels = {
    publicKey: vi.fn(), fingerprint: vi.fn(), disconnect: vi.fn(async () => {}),
    connect: vi.fn(async () => {
      const outcome = outcomes.shift();
      if (outcome) throw outcome;
      return { port: ++port, token: TOKENS[0] };
    }),
  };
  return { ssh, outcomes, port: () => port };
}

describe("automatic reconnect", () => {
  it("retries an unexpected SSH loss with bounded backoff and the confirmed pin only", async () => {
    const { bridge, sockets } = fakeBridge();
    const { ssh, outcomes, port } = nativeTunnels();
    const clock = manualClock();
    const store = new MobileStore({ ssh, servers: [native], bridge, save: vi.fn(), schedule: clock.schedule, active: () => true });
    await store.connect(native);
    sockets.get(port())!.close();
    expect(store.view(native.id)?.status).toBe("offline");
    expect(ssh.disconnect).toHaveBeenCalledWith(native.id);
    expect(clock.live().map((timer) => timer.ms)).toEqual([RECONNECT_DELAYS[0]]);
    clock.fire();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    expect(ssh.connect).toHaveBeenCalledTimes(2);
    expect(ssh.connect).toHaveBeenLastCalledWith(native);
    expect(ssh.fingerprint).not.toHaveBeenCalled();
    expect(store.getSnapshot().activity.map((event) => event.kind)).toEqual(["connected", "disconnected", "connected"]);

    // Each failed attempt waits longer, and the attempts stop after the last delay.
    outcomes.push(...RECONNECT_DELAYS.map(() => new Error("Network is unreachable")));
    sockets.get(port())!.close();
    for (const [index, delay] of RECONNECT_DELAYS.entries()) {
      await vi.waitFor(() => expect(clock.live().map((timer) => timer.ms)).toEqual([delay]));
      clock.fire();
      await vi.waitFor(() => expect(ssh.connect).toHaveBeenCalledTimes(3 + index));
    }
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("offline"));
    await Promise.resolve();
    expect(clock.live()).toEqual([]);
    expect(store.getSnapshot().activity.filter((event) => event.kind === "disconnected")).toHaveLength(2);
    // Coming back to the foreground or the network starts a fresh budget.
    store.resumeNetwork();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    expect(ssh.connect).toHaveBeenCalledTimes(3 + RECONNECT_DELAYS.length);
    expect(vi.mocked(ssh.connect).mock.calls.every(([server]) => server === native)).toBe(true);
    store.disconnect(native.id);
  });

  it("waits while hidden or offline and catches a loss detected after resume", async () => {
    const { bridge, sockets } = fakeBridge();
    const { ssh, port } = nativeTunnels();
    const clock = manualClock();
    let active = true;
    const store = new MobileStore({ ssh, servers: [native], bridge, save: vi.fn(), schedule: clock.schedule, active: () => active });
    await store.connect(native);
    active = false;
    sockets.get(port())!.close();
    expect(clock.live()).toEqual([]);
    active = true;
    store.resumeNetwork();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    expect(ssh.connect).toHaveBeenCalledTimes(2);

    // The app resumes while the dead socket still looks open; its close arrives afterwards.
    store.resumeNetwork();
    expect(ssh.connect).toHaveBeenCalledTimes(2);
    sockets.get(port())!.close();
    expect(clock.live().map((timer) => timer.ms)).toEqual([RECONNECT_DELAYS[0]]);
    clock.fire();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    expect(ssh.connect).toHaveBeenCalledTimes(3);

    // The device going offline cancels the wait. A stale timer does nothing.
    sockets.get(port())!.close();
    const [stale] = clock.live();
    store.suspendNetwork();
    expect(clock.live()).toEqual([]);
    stale.run();
    await Promise.resolve();
    expect(ssh.connect).toHaveBeenCalledTimes(3);
    store.resumeNetwork();
    await vi.waitFor(() => expect(store.view(native.id)?.status).toBe("online"));
    store.disconnect(native.id);
  });

  it("never retries changed keys, refusals, manual disconnects, removal, browser servers or failed setup", async () => {
    const { bridge, sockets } = fakeBridge();
    const { ssh, outcomes, port } = nativeTunnels();
    const clock = manualClock();
    const save = vi.fn();
    const store = new MobileStore({ ssh, servers: [native, north], bridge, save, schedule: clock.schedule, active: () => true });

    outcomes.push(new Error("Network is unreachable"));
    await expect(store.connect(native)).rejects.toBeDefined();
    expect(clock.live()).toEqual([]);
    store.resumeNetwork();
    expect(ssh.connect).toHaveBeenCalledTimes(1);

    for (const message of ["The SSH host key changed. Check it.", "The server refused the SSH key. Check it."]) {
      await store.connect(native);
      outcomes.push(new Error(message));
      sockets.get(port())!.close();
      const calls = vi.mocked(ssh.connect).mock.calls.length;
      clock.fire();
      await vi.waitFor(() => expect(store.view(native.id)?.failure).toBe(connectionFailure(message)));
      expect(ssh.connect).toHaveBeenCalledTimes(calls + 1);
      expect(clock.live()).toEqual([]);
      store.resumeNetwork();
      expect(ssh.connect).toHaveBeenCalledTimes(calls + 1);
    }

    // Disconnect cancels a pending retry, even if its callback still runs.
    await store.connect(native);
    sockets.get(port())!.close();
    const [pending] = clock.live();
    store.disconnect(native.id);
    pending.run();
    store.resumeNetwork();
    await Promise.resolve();
    const settled = vi.mocked(ssh.connect).mock.calls.length;
    expect(clock.live()).toEqual([]);

    // Removing a server during an automatic attempt closes the native link and schedules nothing.
    await store.connect(native);
    let finish!: (forward: Forward) => void;
    vi.mocked(ssh.connect).mockImplementationOnce(() => new Promise<Forward>((resolve) => { finish = resolve; }));
    sockets.get(port())!.close();
    clock.fire();
    await vi.waitFor(() => expect(ssh.connect).toHaveBeenCalledTimes(settled + 2));
    const disconnects = vi.mocked(ssh.disconnect).mock.calls.length;
    store.remove(native.id);
    expect(ssh.disconnect).toHaveBeenCalledTimes(disconnects + 1);
    finish({ port: 5999, token: TOKENS[0] });
    await vi.waitFor(() => expect(ssh.disconnect).toHaveBeenCalledTimes(disconnects + 2));
    expect(store.view(native.id)).toBeUndefined();
    expect(clock.live()).toEqual([]);
    expect(bridge).not.toHaveBeenCalledWith({ port: 5999, token: TOKENS[0] });

    // A browser server with a session token waits for the person.
    await store.connect(north, TOKENS[0]);
    sockets.get(north.port)!.close();
    store.resumeNetwork();
    expect(clock.live()).toEqual([]);
    expect(store.view(north.id)?.status).toBe("offline");
  });
});

describe("roster refresh", () => {
  const roster = (count: number) => Array.from({ length: count }, (_, index) => ({ ...BOT, name: `bot${index}` }));
  const opens = (socket: { requests: Frame[] }) => socket.requests.filter((frame) => frame.op === "chat.open");
  const background = (socket: { waiting(op: string): Frame[] }) => socket.waiting("chat.open").filter((frame) => frame.existing_only);
  const drain = async (socket: { waiting(op: string): Frame[]; reply(id: string, result: unknown): void }) => {
    let peak = 0;
    for (;;) {
      await Promise.resolve();
      const waiting = socket.waiting("chat.open");
      peak = Math.max(peak, waiting.filter((frame) => frame.existing_only).length);
      if (!waiting.length) return peak;
      for (const frame of waiting) socket.reply(frame.id, { session_id: "main", running: false, messages: [] });
      await vi.waitFor(() => expect(socket.waiting("chat.open").every((frame) => !waiting.includes(frame))).toBe(true));
    }
  };

  it("does not reopen histories on unchanged updates across five servers", async () => {
    const { bridge, sockets } = fakeBridge({ bots: roster(15) });
    const servers = Array.from({ length: 5 }, (_, index) => ({ ...north, id: `s${index}`, port: 4200 + index }));
    const store = new MobileStore({ servers, bridge, save: vi.fn() });
    await Promise.all(servers.map((server) => store.connect(server, TOKENS[0])));
    for (const server of servers) {
      const socket = sockets.get(server.port)!;
      await vi.waitFor(() => expect(opens(socket)).toHaveLength(15));
      expect(new Set(opens(socket).map((frame) => frame.bot)).size).toBe(15);
    }
    for (const server of servers) {
      const socket = sockets.get(server.port)!;
      socket.emit("bots.update");
      await vi.waitFor(() => expect(socket.requests.filter((frame) => frame.op === "bots.list")).toHaveLength(2));
    }
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(servers.map((server) => opens(sockets.get(server.port)!).length)).toEqual([15, 15, 15, 15, 15]);
    for (const server of servers) store.disconnect(server.id);
  });

  it("coalesces updates, bounds background reads, keeps the open chat first and reads new bots", async () => {
    const state = { bots: roster(15) };
    const { bridge, sockets } = fakeBridge(state, ["chat.open"]);
    const store = new MobileStore({ servers: [north], bridge, save: vi.fn() });
    store.focus({ serverId: north.id, bot: "bot7" });
    await store.connect(north, TOKENS[0]);
    const socket = sockets.get(north.port)!;

    // The chat on screen goes first without existing_only, then at most BACKGROUND_OPENS background reads.
    expect(opens(socket)[0]).toMatchObject({ bot: "bot7" });
    expect(opens(socket)[0].existing_only).toBeUndefined();
    await vi.waitFor(() => expect(background(socket)).toHaveLength(BACKGROUND_OPENS));
    expect(store.view(north.id)?.opening.size).toBe(15);

    // A burst of unchanged updates reads the roster at most twice more and opens nothing.
    socket.delayed.add("bots.list");
    for (let index = 0; index < 5; index++) socket.emit("bots.update");
    expect(socket.waiting("bots.list")).toHaveLength(1);
    socket.reply(socket.waiting("bots.list")[0].id, { bots: state.bots });
    await vi.waitFor(() => expect(socket.waiting("bots.list")).toHaveLength(1));
    socket.reply(socket.waiting("bots.list")[0].id, { bots: state.bots });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(socket.requests.filter((frame) => frame.op === "bots.list")).toHaveLength(3);
    expect(opens(socket)).toHaveLength(1 + BACKGROUND_OPENS);

    // Opening a chat still waiting for a background place starts it now, without existing_only.
    const promoted = store.open({ serverId: north.id, bot: "bot14" });
    await vi.waitFor(() => expect(opens(socket).some((frame) => frame.bot === "bot14" && !frame.existing_only)).toBe(true));
    expect(background(socket)).toHaveLength(BACKGROUND_OPENS);
    const peak = await drain(socket);
    await promoted;
    expect(peak).toBeLessThanOrEqual(BACKGROUND_OPENS);
    expect(opens(socket).map((frame) => frame.bot).sort()).toEqual(state.bots.map((bot) => bot.name).sort());
    expect(opens(socket).filter((frame) => frame.bot === "bot14")).toEqual([expect.not.objectContaining({ existing_only: true })]);
    expect(store.view(north.id)?.opening.size).toBe(0);
    expect(store.view(north.id)?.turnState.chats.bot3.loaded).toBe(true);

    // A newly listed bot is read once.
    socket.delayed.delete("bots.list");
    state.bots = [...state.bots, { ...BOT, name: "fresh" }];
    socket.emit("bots.update");
    await vi.waitFor(() => expect(background(socket)).toEqual([expect.objectContaining({ bot: "fresh", existing_only: true })]));
    await drain(socket);
    socket.emit("bots.update");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(opens(socket)).toHaveLength(16);

    // A queued read ends with the link instead of hanging. A reconnect reads every chat again, still bounded.
    store.disconnect(north.id);
    await store.connect(north, TOKENS[0]);
    const again = sockets.get(north.port)!;
    expect(again).not.toBe(socket);
    await vi.waitFor(() => expect(opens(again).length).toBeGreaterThan(0));
    const queued = store.open({ serverId: north.id, bot: "bot12" });
    expect(await drain(again)).toBeLessThanOrEqual(BACKGROUND_OPENS);
    await queued;
    expect(new Set(opens(again).map((frame) => frame.bot))).toEqual(new Set(state.bots.map((bot) => bot.name)));
    expect(store.view(north.id)?.turnState.chats.bot3.stale).toBe(false);
    store.disconnect(north.id);
  });

  it("retires a removed bot so the same name returns fresh and late work of the old one lands nowhere", async () => {
    const other = { ...BOT, name: "ren" };
    const state = { bots: [BOT, other] };
    const { bridge, sockets } = fakeBridge(state);
    const store = new MobileStore({ servers: [north], bridge, save: vi.fn() });
    await store.connect(north, TOKENS[0]);
    const route = routes[0];
    await store.open(route);
    const socket = sockets.get(north.port)!;
    const view = () => store.view(north.id)!;
    socket.emit("approval.request", { request_id: "old", title: "Before removal", choices: ["deny", "once"], command: "" });
    const ask = view().turnState.chats.kami.items.find((item) => item.kind === "approval")!;
    if (ask.kind !== "approval") throw new Error("Missing approval");
    expect(store.activeAsks(view(), BOT.name)).toEqual([ask]);
    const before = store.chatKey(route);
    const voice = store.voiceKey(route);
    const otherVoice = store.voiceKey({ serverId: north.id, bot: other.name });
    const oldInfo = vi.fn(() => Promise.resolve({ old: true } as never));
    await voiceInfoOnce(voice, oldInfo, voiceScope(route));

    // Work of the old bot still in flight when the roster drops it.
    for (const op of ["chat.send", "approval.respond", "chat.open"]) socket.delayed.add(op);
    const sent = store.send(route, "Late message");
    const answered = store.answer(route, ask, "once");
    const reopened = store.open(route);
    await vi.waitFor(() => expect(socket.waiting("chat.open")).toHaveLength(1));
    const late = { send: socket.waiting("chat.send")[0], answer: socket.waiting("approval.respond")[0], open: socket.waiting("chat.open")[0] };

    state.bots = [other];
    socket.emit("bots.update");
    await vi.waitFor(() => expect(view().turnState.bots).toEqual([other]));
    expect(view().turnState.chats.kami).toBeUndefined();
    expect(view().turnState.unread.kami).toBeUndefined();
    expect([...view().sending, ...view().opening, ...view().answering]).toEqual([]);
    expect(store.isAskActive(view(), BOT.name, ask)).toBe(false);
    expect(store.isCurrentChat(before)).toBe(false);

    socket.reply(late.send.id, { input_id: "late" });
    socket.reply(late.answer.id, {});
    socket.reply(late.open.id, { session_id: "main", running: false, messages: [{ id: "old", role: "assistant", text: "Old content", ts: 1 }] });
    await Promise.all([sent, answered, reopened]);
    expect(view().turnState.chats.kami).toBeUndefined();

    // The same name listed again reads its history once, without the old chat, approval or voice info.
    const opened = socket.requests.filter((frame) => frame.op === "chat.open").length;
    state.bots = [other, { ...BOT, display_name: "Recreated" }];
    socket.emit("bots.update");
    await vi.waitFor(() => expect(socket.waiting("chat.open")).toEqual([expect.objectContaining({ bot: BOT.name, existing_only: true })]));
    socket.reply(socket.waiting("chat.open")[0].id, { session_id: "main", running: false, messages: [] });
    await vi.waitFor(() => expect(view().turnState.chats.kami?.loaded).toBe(true));
    expect(socket.requests.filter((frame) => frame.op === "chat.open")).toHaveLength(opened + 1);
    expect(view().turnState.chats.kami.items).toEqual([]);
    expect(store.isAskActive(view(), BOT.name, ask)).toBe(false);
    expect(store.activeAsks(view(), BOT.name)).toEqual([]);
    // The old voice key reaches nothing now, so a late completion of the old chat's voice work cannot start voice on
    // the new bot. The new bot and the other bot answer to their current keys.
    const replacement = store.voiceKey(route);
    expect(replacement).not.toBe(voice);
    expect(JSON.parse(replacement).slice(0, 3)).toEqual(JSON.parse(voice).slice(0, 3));
    expect(store.voiceRoute(voice)).toBeUndefined();
    const voiceFrames = () => socket.requests.filter((frame) => frame.op.startsWith("voice."));
    await expect(store.voiceRequest(voice, "voice.stt.start", { sample_rate: 16_000 })).rejects.toMatchObject({ code: "disconnected" });
    expect(voiceFrames()).toEqual([]);
    expect(store.voiceRoute(replacement)?.bot).toBe(BOT.name);
    expect(store.voiceKey({ serverId: north.id, bot: other.name })).toBe(otherVoice);
    expect(store.voiceRoute(otherVoice)?.bot).toBe(other.name);
    await store.voiceRequest(replacement, "voice.info", {});
    expect(voiceFrames()).toEqual([expect.objectContaining({ op: "voice.info", bot: BOT.name })]);
    const newInfo = vi.fn(() => Promise.resolve({ old: false } as never));
    await expect(voiceInfoOnce(voice, newInfo, voiceScope(route))).resolves.toEqual({ old: false });
    expect(newInfo).toHaveBeenCalledOnce();
    const after = store.chatKey(route);
    expect(after).not.toBe(before);
    expect(store.isCurrentChat(after)).toBe(true);

    // A rename, an unchanged read, a disconnect and a reconnect keep this generation and read nothing more.
    state.bots = [other, { ...BOT, display_name: "Renamed" }];
    socket.emit("bots.update");
    await vi.waitFor(() => expect(view().turnState.bots[1].display_name).toBe("Renamed"));
    socket.emit("bots.update");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(socket.requests.filter((frame) => frame.op === "chat.open")).toHaveLength(opened + 1);
    expect(store.voiceKey(route)).toBe(replacement);
    store.disconnect(north.id);
    expect(view().turnState.bots).toHaveLength(2);
    expect(store.chatKey(route)).toBe(after);
    await store.connect(north, TOKENS[0]);
    expect(store.chatKey(route)).toBe(after);
    expect(store.isCurrentChat(after)).toBe(true);
    store.remove(north.id);
    expect(store.isCurrentChat(after)).toBe(false);
  });

  it("keeps a newer roster read over a slower older one", async () => {
    const { bridge, sockets } = fakeBridge({ bots: [BOT] }, ["bots.list"]);
    const store = new MobileStore({ servers: [north], bridge, save: vi.fn() });
    const connecting = store.connect(north, TOKENS[0]);
    await vi.waitFor(() => expect(sockets.get(north.port)?.waiting("bots.list")).toHaveLength(1));
    const socket = sockets.get(north.port)!;
    const [older] = socket.waiting("bots.list");
    socket.emit("bots.update");
    await vi.waitFor(() => expect(socket.waiting("bots.list")).toHaveLength(2));
    const newer = socket.waiting("bots.list")[1];
    socket.reply(newer.id, { bots: [{ ...BOT, name: "newer" }] });
    await vi.waitFor(() => expect(store.view(north.id)?.turnState.bots.map((bot) => bot.name)).toEqual(["newer"]));
    socket.reply(older.id, { bots: [BOT] });
    await connecting;
    expect(store.view(north.id)?.turnState.bots.map((bot) => bot.name)).toEqual(["newer"]);
    store.disconnect(north.id);
  });
});

it("accepts only the iOS navigation intents", () => {
  expect(iosDevice("iPhone", 5)).toBe(true);
  expect(iosDevice("Macintosh", 5)).toBe(true);
  expect(iosDevice("Macintosh", 0)).toBe(false);
  expect(iosDevice("Android", 5)).toBe(false);
  expect(readShortcut("bots")).toBe("bots");
  expect(readShortcut("voice")).toBe("voice");
  expect(readShortcut("voice.start")).toBeNull();
  expect(readShortcut({ intent: "voice" })).toBeNull();
});

describe("a message sent from another device", () => {
  it("shows on the phone once, before its answer, in that server's main chat only", async () => {
    const { bridge, sockets } = fakeBridge();
    const store = new MobileStore({ servers: [north, south], bridge, save: vi.fn() });
    await Promise.all([store.connect(north, TOKENS[0]), store.connect(south, TOKENS[1])]);
    await Promise.all(routes.map((route) => store.open(route)));
    const a = sockets.get(north.port)!;
    const texts = (id: string) => store.view(id)!.turnState.chats[BOT.name].messages.map((message) => message.text);
    const said = { id: "q-a1", input_id: "5b0c7c1e-7d0a-4c63-9a55-0d3f3f2f9a01", text: "From the desktop" };
    a.emit("chat.said", said);
    a.emit("chat.said", said);
    // it is the person's own message: nothing new to read
    expect(store.view(north.id)!.turnState.unread).toEqual({});
    a.emit("turn.start");
    a.emit("message", { id: "reply", text: "Desktop reply" });
    a.emit("turn.end", { outcome: "done" });
    expect(texts(north.id)).toEqual(["From the desktop", "Desktop reply"]);
    expect(texts(south.id)).toEqual([]);
    // a thread's message is not the phone's chat: the phone shows the main chat alone
    a.emit("chat.said", { id: "q-a2", input_id: "9f1d2a44-0b6e-4f0e-8a51-6f2f6c1f7b02", text: "In a thread", session: "thread-1" });
    expect(texts(north.id)).toEqual(["From the desktop", "Desktop reply"]);
    // the phone's own send is drawn when typed; its bridge never says it back
    await store.send(routes[0], "From the phone");
    expect(texts(north.id)).toEqual(["From the desktop", "Desktop reply", "From the phone"]);
  });
});
