import { afterEach, expect, it, vi } from "vitest";
import { parseBench, runBench } from "./windowBench";

const mocks = vi.hoisted(() => ({ sessions: vi.fn(), live: vi.fn() }));
vi.mock("../sessions/sessions", () => ({ getSessions: mocks.sessions }));
vi.mock("../sessions/term/engine", () => ({ live: mocks.live }));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

const errors: string[] = [];

async function replay(spec: string, loseMarker = false, delay = 0) {
  errors.length = 0;
  let restoring = false;
  vi.useFakeTimers();
  vi.spyOn(console, "info").mockImplementation(() => undefined);
  const marks: string[] = [];
  const terms = new Set();
  let parked = 0;
  let text = "BENCH_FILLED";
  vi.stubGlobal("document", { querySelector: () => true });
  vi.stubGlobal("navigator", { userAgent: "vitest" });
  vi.stubGlobal("window", {
    __omherTerms: terms,
    __omherPark: {
      set: ({ hiddenMs }: { hiddenMs: number }) => {
        if (Number.isFinite(hiddenMs)) parked = terms.size - 1;
      },
      restoring: () => restoring, parked: () => parked, held: () => [], snapshotBytes: () => 0,
    },
  });
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    const m = JSON.parse(String(init.body));
    marks.push(m.phase);
    if (m.error) errors.push(m.error);
  });
  mocks.sessions.mockReturnValue({
    startTerminal() {
      const active = { length: 1, cursorY: 0, baseY: 0, getLine: () => ({ translateToString: () => text }) };
      terms.add({ buffer: { active }, input: vi.fn() });
      return String(terms.size);
    },
    ptyOf: () => 1,
    subscribe: () => () => undefined,
  });
  mocks.live.mockImplementation((term) => {
    parked--;
    if (loseMarker || delay) text = "";
    if (delay) {
      restoring = true;
      if (Number.isFinite(delay)) setTimeout(() => {
        restoring = false;
        text = "BENCH_FILLED";
      }, delay);
    }
    return term;
  });
  const run = runBench(parseBench("n=3,hold=2,secs=1,observe=100,cycles=3," + spec));
  await vi.runAllTimersAsync();
  await run;
  return marks.slice(marks.indexOf("bg-end") + 1);
}

it("keeps the control live for the observation period", async () => {
  expect(await replay("park=0")).toEqual(["control", "done"]);
  expect(mocks.live).not.toHaveBeenCalled();
});

it("restores every hidden terminal between successive park samples", async () => {
  expect(await replay("park=1")).toEqual([
    "park-start", "parked", "restore-1", "restored-1", "parked-2", "restore-2", "restored-2", "parked-3", "done",
  ]);
  expect(mocks.live).toHaveBeenCalledTimes(4);
});

it("fails a restore that loses the fill marker", async () => {
  expect(await replay("park=1", true)).toEqual(["park-start", "parked", "restore-1", "error"]);
  expect(errors[0]).toContain("missing fill marker after restore");
});

it("waits for a throttled restore callback before checking the marker", async () => {
  expect((await replay("park=1", false, 11_000)).at(-1)).toBe("done");
});

it("reports a stalled restore separately from a missing marker", async () => {
  expect((await replay("park=1", false, Infinity)).at(-1)).toBe("error");
  expect(errors[0]).toContain("restore timed out");
});
