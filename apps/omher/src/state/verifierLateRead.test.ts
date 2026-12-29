// Steer queue (a bot's main chat): a message typed while a turn runs is steered into it at once (chat.steer, no
// interrupt). Where Hermes refuses the steer it is held in omher and goes out with chat.send when the turn ends, in
// order, exactly once; its ↵ buttons send it now (one interrupt), steer it again, edit or delete it. Holds across a
// reconnect, a bot switch and Stop.
import { afterEach, expect, it, vi } from "vitest";
import { CHAT_READ_MS, TURN_QUIET_MS, type BridgeLike } from "./store";
import { busy } from "./__fixtures__/steerQueue";

afterEach(() => vi.useRealTimers());

it("a timed-out main chat recovery reply is ignored during the retry backoff, before the next open", async () => {
  const { f, a, chat } = await busy();
  vi.useFakeTimers();
  const original = f.bridge.request.bind(f.bridge);
  let release: (res: unknown) => void = () => { throw new Error("no pending chat.open"); };
  let attempts = 0;
  f.bridge.request = (async (op: string, p: Record<string, unknown>) => {
    if (op === "chat.open" && p.bot === "kami" && ++attempts === 1) return new Promise((r) => { release = r as (res: unknown) => void; });
    return (original as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, p);
  }) as BridgeLike["request"];
  await a.send("still waiting");
  await vi.advanceTimersByTimeAsync(TURN_QUIET_MS + CHAT_READ_MS + 1);
  expect(attempts).toBe(1);
  expect(f.sends()).toEqual([]);
  const model = chat().model;
  release({ session_id: "s-kami", messages: [], running: true, model: "expired-snapshot", provider: "p", reasoning: "high" });
  await vi.advanceTimersByTimeAsync(0);
  expect(attempts).toBe(1); // reply was delivered during backoff, not after another request
  expect(chat().model).toBe(model);
});
