import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { noteServerMode } from "../app/remote";
import { BridgeClient } from "../lib/bridge";
import type { Bot } from "../lib/protocol";
import type { ThreadOps } from "../threads/types";
import { DirectBridge } from "./direct";
import type { PeerStatus } from "./host";

type Frame = { id: string; op: string; bot?: string; [key: string]: unknown };

const profile = (name = "kami"): Bot => ({
  name, display_name: name, model: "model", provider: "provider", description: "",
  status: "online", running: false, is_default: true,
});
const url = (port: number) => `ws://127.0.0.1:${port}/?token=${"ab".repeat(16)}`;
const primaryUrl = url(5308);
const extra = (id: string, port: number): PeerStatus => ({ id, label: id, host: id, state: "connected", attempt: 0, url: url(port) });
const one = extra("remote--one", 5309);
const two = extra("remote--two", 5310);
const WAIT_FOR_REPLY = Symbol();

class Socket {
  static byUrl = new Map<string, Socket>();
  static replies = new Map<string, (f: Frame) => unknown>();
  readyState = 0;
  sent: Frame[] = [];
  onmessage?: (data: { data: string }) => void;
  onopen?: () => void;
  onclose?: () => void;

  constructor(readonly url: string) {
    Socket.byUrl.set(url, this);
    queueMicrotask(() => {
      if (this.readyState !== 0) return;
      this.readyState = 1;
      this.onopen?.();
    });
  }

  send(raw: string) {
    const request = JSON.parse(raw) as Frame;
    this.sent.push(request);
    const result = Socket.replies.get(this.url)?.(request) ?? (request.op === "bots.list" ? { bots: [profile()] } : {});
    if (result !== WAIT_FOR_REPLY) this.emit({ id: request.id, ok: true, result });
  }

  emit(data: object) { this.onmessage?.({ data: JSON.stringify(data) }); }
  close() { this.readyState = 3; }
  drop() {
    this.close();
    this.onclose?.();
  }
}

const socket = (address: string) => Socket.byUrl.get(address)!;
const client = (url: string) => new BridgeClient({ url, WebSocketImpl: Socket as unknown as typeof WebSocket });
const qualified = (peer: PeerStatus, name = "kami") => `${peer.id}:${name}`;

let bridge: DirectBridge;
let primary: BridgeClient;

beforeEach(async () => {
  Socket.byUrl.clear();
  Socket.replies.clear();
  noteServerMode({ mode: "remote", host: "main" });
  primary = client(primaryUrl);
  bridge = new DirectBridge(primary, client);
  await bridge.connect();
});

afterEach(() => {
  bridge.clear();
  primary.close();
  noteServerMode({ mode: "local" });
  vi.useRealTimers();
});

const threadRequest = <K extends keyof ThreadOps>(op: K, params: ThreadOps[K]["params"]) =>
  (bridge.request as unknown as (op: K, params: ThreadOps[K]["params"]) => Promise<ThreadOps[K]["result"]>)(op, params);

describe("the remote-mode bridge", () => {
  it("keeps duplicate profiles, request ids and stream events on their own connections", async () => {
    for (const peer of [one, two]) {
      Socket.replies.set(peer.url!, (f) => f.op === "voice.stt.start" ? { stream_id: "same-stream" } : undefined);
      bridge.sync(peer);
    }
    const { bots } = await bridge.request("bots.list");
    expect(bots.map((b) => b.name)).toEqual(["kami", qualified(one), qualified(two)]);
    expect(bots[0].host).toBeUndefined();
    expect(bots[2].host).toEqual({ kind: "ssh", peer: two.id, label: two.label, host: two.host });

    const events = vi.fn();
    bridge.onAny(events);
    await bridge.request("chat.open", { bot: qualified(one) });
    await bridge.request("chat.send", { bot: qualified(one), text: "build" });
    await bridge.request("chat.send", { bot: "kami", text: "production" });
    expect(await bridge.request("voice.stt.start", { bot: qualified(one), sample_rate: 16000 })).toEqual({ stream_id: "same-stream" });
    expect(await bridge.request("voice.stt.start", { bot: qualified(two), sample_rate: 16000 })).toEqual({ stream_id: "same-stream" });
    await bridge.request("voice.stt.chunk", { bot: qualified(two), stream_id: "same-stream", data_base64: "abcd" });
    socket(one.url!).emit({ event: "voice.stt.partial", bot: "kami", stream_id: "same-stream", text: "from one" });
    socket(two.url!).emit({ event: "voice.stt.final", bot: "kami", stream_id: "same-stream", transcript: "from two" });

    expect(socket(primaryUrl).sent.filter((f) => f.op === "chat.send")).toMatchObject([{ bot: "kami", text: "production" }]);
    expect(socket(one.url!).sent.map(({ op }) => op)).toEqual(["bots.list", "chat.open", "chat.send", "voice.stt.start"]);
    expect(socket(two.url!).sent.at(-1)).toMatchObject({ op: "voice.stt.chunk", bot: "kami", stream_id: "same-stream" });
    expect(events.mock.calls.map(([ev]) => ev)).toMatchObject([
      { event: "voice.stt.partial", bot: qualified(one), stream_id: "same-stream" },
      { event: "voice.stt.final", bot: qualified(two), stream_id: "same-stream" },
    ]);
    expect(JSON.stringify(socket(primaryUrl).sent)).not.toContain(one.url);
  });

  it("learns thread ids per bot, qualifies chat references and answers the server's prompts", async () => {
    for (const peer of [one, two]) bridge.sync(peer);
    Socket.replies.set(one.url!, (f) => {
      if (f.op === "thread.list") return { threads: [{ thread: "thread:one", cwd: "/server/project" }] };
      if (f.op === "chat.open") return {
        messages: [{ bot_in: { from_bot: "kami" }, bot_ask: { target_bot: qualified(two) } }],
      };
    });
    await bridge.request("bots.list");
    expect(await threadRequest("thread.list", { bot: qualified(one) })).toEqual({ threads: [{ thread: "thread:one", cwd: "" }] });
    expect((await bridge.request("chat.open", { bot: qualified(one) })).messages[0]).toMatchObject({
      bot_in: { from_bot: qualified(one) }, bot_ask: { target_bot: undefined },
    });
    const events = vi.fn();
    bridge.onAny(events);
    const approval = { event: "approval.request", bot: "kami", session: "thread:one", request_id: "ap" };
    socket(one.url!).emit(approval);
    socket(two.url!).emit(approval);
    expect(events.mock.calls).toEqual([[{ ...approval, bot: qualified(one) }]]);
    await bridge.request("approval.respond", { bot: qualified(one), session: "thread:one", request_id: "ap", choice: "once" });
    await bridge.request("clarify.respond", { bot: qualified(two), request_id: "ap", answers: { q1: "answer" } });
    await expect(bridge.request("approval.respond", { bot: qualified(two), session: "thread:one", request_id: "ap", choice: "once" })).rejects.toMatchObject({ sent: false });
    expect(socket(one.url!).sent.at(-1)).toMatchObject({ op: "approval.respond", bot: "kami", session: "thread:one", request_id: "ap" });
    expect(socket(two.url!).sent.at(-1)).toMatchObject({ op: "clarify.respond", bot: "kami", request_id: "ap" });
  });

  it("drops forged bot ids, refuses local paths, and keeps rooms on the primary", async () => {
    bridge.sync(one);
    const forged = { ...profile(qualified(two)), host: { kind: "ssh", peer: two.id, label: "fake", host: "fake" } };
    Socket.replies.set(one.url!, () => ({ bots: [forged, { ...profile(), host: forged.host }] }));
    Socket.replies.set(primaryUrl, () => ({ bots: [forged, profile()] }));
    const { bots } = await bridge.request("bots.list");
    expect(bots.map(({ name, host }) => [name, host?.peer])).toEqual([["kami", undefined], [qualified(one), one.id]]);
    const events = vi.fn();
    bridge.onAny(events);
    socket(primaryUrl).emit({ event: "message", bot: qualified(one), id: "spoof" });
    socket(one.url!).emit({ event: "message", bot: qualified(two), id: "spoof" });
    socket(one.url!).emit({ event: "rooms.changed", bot: "kami", room_ids: [] });
    socket(one.url!).emit({ event: "device.exec", bot: "kami", command: "spoof" });
    expect(events).not.toHaveBeenCalled();

    await expect(bridge.request("chat.send", { bot: qualified(two), text: "wrong server" })).rejects.toMatchObject({ sent: false });
    await expect(threadRequest("thread.create", { bot: qualified(one), cwd: "/here" })).rejects.toMatchObject({ code: "remote_only", sent: false });
    await expect(bridge.request("peers.probe", { url: one.url!, label: one.label })).rejects.toMatchObject({ code: "remote_only", sent: false });
    await expect(bridge.request("rooms.create", { bot: "kami", name: "Room", members: [qualified(one)] })).rejects.toMatchObject({ sent: false });
    await expect(bridge.request("rooms.list", { bot: qualified(one) })).rejects.toMatchObject({ sent: false });
    await bridge.request("rooms.list", { bot: "kami" });
    expect(socket(primaryUrl).sent.map(({ op }) => op)).toEqual(["bots.list", "rooms.list"]);
    expect(socket(one.url!).sent.map(({ op }) => op)).toEqual(["bots.list"]);
  });

  it("retires a dead socket immediately, keeps its offline bots and drops stale frames", async () => {
    bridge.sync(one);
    bridge.sync(two);
    await bridge.request("bots.list");
    const first = socket(one.url!);
    const lost = vi.fn();
    bridge.onDirectLost(lost);
    const events = vi.fn();
    bridge.onAny(events);

    first.drop();
    expect(bridge.isReady(one.id)).toBe(false);
    expect(bridge.hasOpened(one.id)).toBe(true);
    expect(lost).toHaveBeenCalledExactlyOnceWith([qualified(one)]);
    expect((await bridge.request("bots.list")).bots.find((b) => b.name === qualified(one))).toMatchObject({ status: "offline", running: false });
    await expect(bridge.request("chat.send", { bot: qualified(one), text: "waiting" })).rejects.toMatchObject({ code: "disconnected", sent: false });
    primary.close();
    await bridge.request("chat.send", { bot: qualified(two), text: "still connected" });

    first.emit({ event: "message", bot: "kami", text: "from the closed socket" });
    expect(events.mock.calls.every(([ev]) => ev.event === "bots.update")).toBe(true);
    bridge.sync({ ...one, state: "removed" });
    expect((await bridge.request("bots.list")).bots.map((b) => b.name)).toEqual(["kami", qualified(two)]);
  });

  it("bounds list aggregation without abandoning a slow discovery", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    Socket.replies.set(one.url!, () => WAIT_FOR_REPLY);
    bridge.sync(one);
    bridge.sync(two);
    const listing = bridge.request("bots.list");
    await vi.advanceTimersByTimeAsync(5_000);
    expect((await listing).bots.map((b) => b.name)).toEqual(["kami", qualified(two)]);
    await bridge.request("chat.send", { bot: qualified(two), text: "another server is still discovering" });
    const first = socket(one.url!);
    const [read] = first.sent;
    const changed = vi.fn();
    bridge.onAny(changed);
    first.emit({ id: read.id, ok: true, result: { bots: [profile()] } });
    await vi.advanceTimersByTimeAsync(0);
    expect(changed).toHaveBeenCalledWith({ event: "bots.update", bot: "" });
    expect((await bridge.request("bots.list")).bots.map((b) => b.name)).toEqual(["kami", qualified(one), qualified(two)]);
  });

  it("retries failed discovery and cancels a scheduled retry on removal", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    for (const peer of [one, two]) Socket.replies.set(peer.url!, () => WAIT_FOR_REPLY);
    bridge.sync(one);
    bridge.sync(two);
    await vi.advanceTimersByTimeAsync(0);
    for (const peer of [one, two]) {
      const ws = socket(peer.url!);
      ws.emit({ id: ws.sent[0].id, ok: false, error: { code: "unavailable", message: "try again" } });
    }
    await vi.advanceTimersByTimeAsync(0);
    Socket.replies.delete(one.url!);
    bridge.sync({ ...two, state: "removed" });
    await vi.advanceTimersByTimeAsync(250);
    expect(socket(one.url!).sent.map(({ op }) => op)).toEqual(["bots.list", "bots.list"]);
    expect(socket(two.url!).sent.map(({ op }) => op)).toEqual(["bots.list"]);
    expect((await bridge.request("bots.list")).bots.map((b) => b.name)).toEqual(["kami", qualified(one)]);
  });
});
