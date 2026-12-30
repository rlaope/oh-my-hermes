import { expect, it, vi } from "vitest";
import type { BridgeEvent } from "../lib/protocol";
import { HELD_POLL_MS, LIVE_POLL_MS, refreshRuns, useRunsPoll } from "./live";

let event: (ev: BridgeEvent) => void;
const reads = vi.fn(async () => ({ runs: [] }));
const inspectMainChat = vi.fn(() => ({ chats: {} }));
vi.mock("../state/store", () => ({
  onBridgeEvent: (fn: typeof event) => { event = fn; return () => {}; },
  getStore: () => ({ getState: inspectMainChat, actions: { runsList: reads } }),
  useBridgeConnection: () => 1,
}));
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useSyncExternalStore: (_subscribe: unknown, snapshot: () => unknown) => snapshot(),
  useRef: <T,>(v: T) => ({ current: v }),
  useEffect: (effect: () => void) => effect(),
}));

it("refreshes Plans for a thread's delegation without opening the main chat panel", async () => {
  vi.stubGlobal("document", { addEventListener: () => {} });
  const tick = () => new Promise(resolve => setTimeout(resolve, 0));
  try {
    useRunsPoll("kami");
    await tick();
    const start = { event: "tool.start", bot: "kami", session: "th1", tool_id: "x", name: "delegate_task", detail: "" } as const;
    event({ ...start, bot: "other" });
    event({ ...start, name: "read_file" });
    expect(reads).toHaveBeenCalledTimes(1);
    event(start);
    await tick();
    expect(reads).toHaveBeenCalledTimes(2);
    event({ ...start, event: "tool.end", ok: true, ms: 100 });
    await tick();
    event({ event: "turn.end", bot: "kami", session: "th1", outcome: "done" });
    await tick();
    expect(reads).toHaveBeenCalledTimes(4);
    expect(inspectMainChat).not.toHaveBeenCalled();
    event({ ...start, session: undefined });
    expect(inspectMainChat).toHaveBeenCalledTimes(1);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("reads a paused or repairable run again slowly, and a finished one not at all", async () => {
  vi.stubGlobal("document", { addEventListener: () => {} });
  const every = vi.spyOn(globalThis, "setInterval").mockReturnValue(0 as never);
  try {
    for (const [state, ms] of [["paused", HELD_POLL_MS], ["needs_repair", HELD_POLL_MS], ["running", LIVE_POLL_MS], ["stopped", null], ["done", null]] as const) {
      reads.mockResolvedValue({ runs: [{ id: "r", state, updated: 1 }] } as never);
      await refreshRuns(state);
      every.mockClear();
      useRunsPoll(state);
      expect(every.mock.calls.map((c) => c[1]), state).toEqual(ms === null ? [] : [ms]);
    }
  } finally {
    every.mockRestore();
    vi.unstubAllGlobals();
  }
});
