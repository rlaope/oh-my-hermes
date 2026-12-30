import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { closeNodeSessionClient, subscribeNodeSession } from "./client";

const transport = vi.hoisted(() => {
  const events = new Set<(ev: object) => void>();
  const statuses = new Set<(s: string) => void>();
  const rpc = vi.fn<(op: string, arg: { action: string; sub_id: string }) => Promise<unknown>>();
  const client = {
    connect: async () => {},
    close() {},
    status: "open",
    on: (_name: string, handler: (ev: object) => void) => {
      events.add(handler);
      return () => events.delete(handler);
    },
    onStatus: (handler: (s: string) => void) => {
      statuses.add(handler);
      return () => statuses.delete(handler);
    },
    request: rpc,
  };
  return { client, events, statuses, rpc };
});
vi.mock("../lib/bridge", () => ({ BridgeClient: class { constructor() { return transport.client; } } }));

const { client, events, statuses, rpc } = transport;
const requests = () => rpc.mock.calls.map(([, p]) => p).filter(p => p.action === "subscribe");
const status = (s: string) => {
  client.status = s;
  for (const fn of [...statuses]) fn(s);
};
const ref = "claude:chat";
const emit = (sub_id: string, seq: number) => {
  for (const fn of events) fn({ sub_id, seq, ref, ops: [] });
};
const tick = () => vi.advanceTimersByTimeAsync(0);
const watch = () => {
  const seen: string[] = [];
  const stop = subscribeNodeSession("", { ref }, ev => seen.push("event " + ev.seq), {
    onSnapshot: r => seen.push(r.why ?? "snapshot"),
    onFallback: () => seen.push("fallback"),
  });
  return { seen, stop };
};
beforeEach(() => {
  vi.useFakeTimers();
  client.status = "open";
  rpc.mockReset().mockImplementation(async (_op, p) => ({ subscribed: p.action === "subscribe", sub_id: p.sub_id, session: null }));
});
afterEach(() => {
  closeNodeSessionClient();
  events.clear();
  statuses.clear();
  vi.useRealTimers();
});

it("applies the initial snapshot before buffered changes and ignores duplicate updates", async () => {
  let reply!: (result: unknown) => void;
  rpc.mockImplementationOnce(() => new Promise(resolve => { reply = resolve; }));
  const { seen, stop } = watch();
  await tick();
  const id = requests()[0].sub_id;
  emit(id, 1);
  expect(seen).toEqual([]);
  reply({ subscribed: true, sub_id: id, session: null });
  await tick();
  emit(id, 1);
  emit(id, 2);
  expect(seen).toEqual(["snapshot", "event 1", "event 2"]);
  stop();
  expect(events.size + statuses.size).toBe(0);
});

it("does not apply a patch across a gap or accept stale events from a previous connection", async () => {
  const { seen, stop } = watch();
  await tick();
  const first = requests()[0].sub_id;
  emit(first, 1);
  emit(first, 3);
  emit(first, 4);
  await vi.advanceTimersByTimeAsync(1000);
  expect(requests()).toHaveLength(2);
  const second = requests()[1].sub_id;
  expect(second).not.toBe(first);
  emit(first, 2);
  status("closed");
  status("open");
  await tick();
  const third = requests()[2].sub_id;
  expect(third).not.toBe(second);
  emit(second, 1);
  emit(third, 1);
  expect(seen).toEqual(["snapshot", "event 1", "snapshot", "snapshot", "event 1"]);
  stop();
});

it("cancels the in-flight subscription immediately and cannot start another one on wake", async () => {
  let reply!: (result: unknown) => void;
  rpc.mockImplementationOnce(() => new Promise(resolve => { reply = resolve; }));
  const { seen, stop } = watch();
  await tick();
  const id = requests()[0].sub_id;
  stop();
  stop();
  expect(rpc.mock.calls.map(([, params]) => params.action)).toEqual(["subscribe", "unsubscribe"]);
  reply({ subscribed: true, sub_id: id });
  status("closed");
  status("open");
  await tick();
  expect(seen).toEqual([]);
  expect(requests()).toHaveLength(1);
});

it("recovers from a lost resubscribe response on a socket that stays open", async () => {
  const { seen, stop } = watch();
  await tick();
  status("closed");
  rpc.mockRejectedValueOnce({ code: "timeout" });
  status("open");
  await vi.advanceTimersByTimeAsync(2000);
  expect(requests()).toHaveLength(3);
  expect(seen).toEqual(["snapshot", "snapshot"]);
  stop();
});

it("falls back to a single reader on an older bridge", async () => {
  rpc.mockRejectedValueOnce({ code: "unknown_op" });
  const { seen, stop } = watch();
  await tick();
  status("closed");
  status("open");
  await tick();
  expect(seen).toEqual(["fallback"]);
  expect(requests()).toHaveLength(1);
  expect(events.size + statuses.size).toBe(0);
  stop();
});

it("rejects a snapshot that names a different file and reopens with a fresh id", async () => {
  rpc.mockImplementationOnce(async (_op, p) => ({ subscribed: true, sub_id: p.sub_id, session: { ref: "claude:other" } }));
  const { stop, seen } = watch();
  await tick();
  expect(seen).toEqual([]);
  await vi.advanceTimersByTimeAsync(250);
  expect(requests()).toHaveLength(2);
  expect(seen).toEqual(["snapshot"]);
  stop();
});

it("rechecks an empty first read once, without a perpetual second reader", async () => {
  const { stop, seen } = watch();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(requests()).toHaveLength(2);
  expect(seen).toEqual(["snapshot", "snapshot"]);
  stop();
});

it("passes why='linked' through without scheduling the empty-file recheck", async () => {
  rpc.mockImplementationOnce(async (_op, p) => ({ subscribed: true, sub_id: p.sub_id, session: null, why: "linked" }));
  const { stop, seen } = watch();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(requests()).toHaveLength(1);
  expect(seen).toEqual(["linked"]);
  stop();
});
