import { afterEach, expect, it, vi } from "vitest";
import { startPushWatcher } from "./push.mjs";

const cleanup = [];
afterEach(() => {
  for (const stop of cleanup.splice(0)) stop();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function watch({ enabled = true, bots = ["bot"], listed, hold } = {}) {
  vi.useFakeTimers();
  const sockets = [], calls = [], events = [], waiting = [];
  let onChange;
  const push = {
    watchEnabled: () => enabled,
    onWatchChange(listener) { onChange = listener; return () => { onChange = null; }; },
    setBridgeCaller: vi.fn(),
    handleBridgeEvent: ev => events.push(ev),
  };
  class Socket {
    constructor(url, options) {
      this.headers = options.headers;
      this.readyState = 1;
      sockets.push(this);
      queueMicrotask(() => this.onopen());
    }
    emit(message) { this.onmessage({ data: JSON.stringify(message) }); }
    send(text) {
      const q = JSON.parse(text);
      calls.push(q);
      const reply = result => this.emit({ id: q.id, ok: true, result });
      if (hold?.(q)) waiting.push({ q, reply });
      else if (q.op === "bots.list") reply({ bots: bots.map(name => ({ name, status: "online" })) });
      else if (q.op === "chat.open") this.emit({ id: q.id, ok: false, error: { code: "not_found" } });
      else if (q.op === "thread.list") reply({ watch_only: true, threads: listed ?? [] });
      else if (q.op === "thread.open") {
        reply({ thread: q.thread });
        this.emit({ event: "approval.request", bot: q.bot, session: q.thread, request_id: "occurrence" });
      }
    }
    close() { this.readyState = 3; this.onclose(); }
  }
  vi.stubGlobal("WebSocket", Socket);
  const watcher = startPushWatcher({ push, findBridge: async () => "ws://127.0.0.1:32100", pollMs: 0, way: "tailscale" });
  cleanup.push(watcher.close);
  const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
  await tick();
  return {
    calls, events, waiting, sockets, tick, close: watcher.close,
    set(v) { enabled = v; onChange?.(v); },
    opened: () => calls.filter(c => c.op === "thread.open").map(c => c.thread),
  };
}

it("restores only active threads, including when there is no main chat, with no writes or UI visit", async () => {
  const w = await watch({ listed: [
    { thread: "idle" }, { thread: "stream", running: true }, { thread: "waiting", needs: true },
    { thread: "waiting", running: true }, { thread: "", needs: true }, { thread: "bad", needs: "false" },
  ] });
  expect(w.sockets[0].headers).toEqual({ "X-Omher-Client": "phone", "X-Omher-Push": "1", "X-Omher-Way": "tailscale" });
  expect(w.calls.find(q => q.op === "chat.open")?.existing_only).toBe(true);
  expect(w.calls.find(q => q.op === "thread.list")?.watch_only).toBe(true);
  expect(w.opened()).toEqual(["waiting", "stream"]);
  expect(w.calls.filter(q => q.op === "thread.open").every(q => q.watch_only === true)).toBe(true);
  expect(w.events.map(e => e.session)).toEqual(["waiting", "stream"]);
  expect(w.calls.every(q => ["bots.list", "chat.open", "thread.list", "thread.open"].includes(q.op))).toBe(true);
  w.sockets[0].emit({ event: "bot.status", bot: "bot", status: "online" });
  await w.tick();
  expect(w.opened()).toEqual(["waiting", "stream"]);
});

it("does no bridge reads without an active destination and cancels outstanding lists when consent is revoked", async () => {
  const w = await watch({ enabled: false, hold: q => q.op === "thread.list" });
  expect(w.calls).toEqual([]);
  w.set(true);
  await w.tick();
  expect(w.waiting).toHaveLength(1);
  w.set(false);
  w.waiting.shift().reply({ watch_only: true, threads: [{ thread: "old", needs: true }] });
  await w.tick(20_000);
  expect(w.opened()).toEqual([]);
  w.set(true);
  await w.tick();
  expect(w.waiting).toHaveLength(1);
  w.waiting.shift().reply({ watch_only: true, threads: [{ thread: "new", needs: true }] });
  await w.tick();
  expect(w.opened()).toEqual(["new"]);
});

it("discards old bot and socket lists after a restart, reconnect or close", async () => {
  const w = await watch({ hold: q => q.op === "thread.list" });
  const a = w.sockets[0];
  a.emit({ event: "bot.restarted", bot: "bot" });
  await w.tick();
  expect(w.waiting).toHaveLength(2);
  w.waiting[0].reply({ watch_only: true, threads: [{ thread: "retired", running: true }] });
  await w.tick();
  a.close();
  await w.tick(3000);
  expect(w.waiting).toHaveLength(3);
  w.waiting[1].reply({ watch_only: true, threads: [{ thread: "late", needs: true }] });
  w.waiting[2].reply({ watch_only: true, threads: [{ thread: "fresh", needs: true }] });
  await w.tick();
  expect(w.opened()).toEqual(["fresh"]);
  w.sockets[1].emit({ event: "bot.restarted", bot: "bot" });
  await w.tick();
  const n = w.calls.length;
  w.close();
  w.waiting[3].reply({ watch_only: true, threads: [{ thread: "after close", needs: true }] });
  await w.tick(30_000);
  expect(w.calls).toHaveLength(n);
  expect(vi.getTimerCount()).toBe(0);
});

it("bounds recovery across many busy bots without abandoning later rows", async () => {
  const w = await watch({
    bots: ["one", "two", "three", "four", "five"],
    listed: Array.from({ length: 10 }, (_, i) => ({ thread: String(i), needs: true })),
    hold: q => q.op === "thread.open",
  });
  expect(w.waiting.length).toBeGreaterThan(0);
  while (w.waiting.length) {
    expect(w.waiting.length).toBeLessThanOrEqual(4);
    w.waiting.shift().reply({});
    await w.tick();
  }
  expect(w.opened()).toHaveLength(50);
});

it("waits for the watcher contract, retries partial results, and ignores a stale bot roster", async () => {
  const w = await watch({ hold: q => q.op === "bots.list" || q.op === "thread.list" });
  const a = w.sockets[0];
  a.emit({ event: "bot.status", bot: "gone", status: "offline" });
  w.waiting.shift().reply({ bots: [{ name: "gone", status: "online" }, { name: "live", status: "online" }] });
  await w.tick();
  expect(w.waiting.map(p => p.q.bot)).toEqual(["live"]);
  w.waiting.shift().reply({ watch_only: true, partial: true, threads: [{ thread: "replay", needs: true }] });
  await w.tick(2000);
  expect(w.opened()).toEqual(["replay"]);
  w.waiting.shift().reply({ watch_only: true, threads: [{ thread: "replay", needs: true }, { thread: "second", running: true }] });
  await w.tick();
  a.emit({ event: "bot.restarted", bot: "live" });
  await w.tick();
  w.waiting.shift().reply({ threads: [{ thread: "legacy", needs: true }] });
  await w.tick(75_000);
  expect(w.opened()).toEqual(["replay", "second"]);
  expect(w.waiting).toHaveLength(0);
});

it("releases a timed-out slot, retires removed targets and cancels retries when disabled", async () => {
  const w = await watch({
    listed: Array.from({ length: 6 }, (_, i) => ({ thread: String(i), needs: true })),
    hold: q => q.op === "thread.open",
  });
  w.sockets[0].emit({ event: "thread.removed", bot: "bot", thread: "4" });
  await w.tick(10_001);
  expect(w.opened()).toEqual(["0", "1", "2", "3", "5"]);
  const n = w.calls.length;
  w.set(false);
  await w.tick(120_000);
  expect(w.calls).toHaveLength(n);
  expect(vi.getTimerCount()).toBe(0);
});
