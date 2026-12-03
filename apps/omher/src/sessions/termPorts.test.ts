import { afterEach, describe, expect, it, vi } from "vitest";
import { onEndNotice } from "../app/sessionEnd";
import { chipsOf, cleanPorts, clearPorts, PORTS_ASK_TIMEOUT_MS, portsOf, portUrl, setPorts, startPortsPoll, type PortsDeps, type TermPort } from "./termPorts";

const p = (port: number, name = "node", wide = false): TermPort => ({ port, wide, name });

afterEach(() => {
  clearPorts();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("what the shell sends", () => {
  it("keeps only ports with their shape, one per port, by number", () => {
    const got = cleanPorts([
      { port: 5173, wide: false, name: "vite" },
      { port: 3000, wide: true, name: "node" },
      { port: 3000, wide: false, name: "node" },
      { port: 0, wide: false, name: "x" },
      { port: 70_000, wide: false, name: "x" },
      { port: 80.5, wide: false, name: "x" },
      { port: "8080", wide: false, name: "x" },
      { port: 9000, wide: false, name: "" },
      { port: 9001, wide: false, name: "a\u001b[31m" },
      { port: 9002, wide: false, name: "x".repeat(65) },
      { port: 9003, wide: "yes", name: "py" },
      null,
      "garbage",
    ]);
    expect(got).toEqual([p(3000, "node", true), p(5173, "vite"), p(9003, "py")]);
    expect(cleanPorts(null)).toEqual([]);
    expect(cleanPorts({ port: 1 })).toEqual([]);
  });

  it("leaves out a loopback-only port in the dynamic range (an agent CLI's inner port), keeps a reachable one", () => {
    const got = cleanPorts([
      { port: 61138, wide: false, name: "claude" },
      { port: 49151, wide: false, name: "x" },
      { port: 49152, wide: false, name: "x" },
      { port: 50000, wide: true, name: "python3" },
      { port: 55000, wide: false, name: "vite" },
      { port: 55000, wide: true, name: "vite" },
    ]);
    expect(got).toEqual([p(49151, "x"), p(50000, "python3", true), p(55000, "vite", true)]);
  });

  it("shows two chips and counts the rest", () => {
    const ports = [p(3000), p(3001), p(5173), p(8080), p(9229)];
    expect(chipsOf(ports)).toEqual({ shown: [p(3000), p(3001)], more: 3 });
    expect(chipsOf([p(3000)])).toEqual({ shown: [p(3000)], more: 0 });
  });

  it("a chip opens only this computer's port", () => {
    expect(portUrl(3000)).toBe("http://localhost:3000");
  });
});

describe("the poll", () => {
  const deps = (over: Partial<PortsDeps> & { asks?: number[][] } = {}): PortsDeps => ({
    on: () => true,
    inFront: () => true,
    rows: () => [{ id: "a", pty: 7 }],
    ask: async (ptys) => {
      over.asks?.push(ptys);
      return ptys.map((pty) => ({ pty, ports: [p(3000)] }));
    },
    ...over,
  });

  it("asks with the drawn rows' pty ids every 2 s and sets each row's ports", async () => {
    vi.useFakeTimers();
    const asks: number[][] = [];
    const stop = startPortsPoll(deps({ asks, rows: () => [{ id: "a", pty: 7 }, { id: "b", pty: 9 }], ask: async (ptys) => (asks.push(ptys), [{ pty: 7, ports: [p(3000)] }]) }), 2_000);
    await vi.advanceTimersByTimeAsync(0);
    expect(asks).toEqual([[7, 9]]);
    expect(portsOf("a")).toEqual([p(3000)]);
    // a row the answer leaves out has none
    expect(portsOf("b")).toEqual([]);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(asks.length).toBe(2);
    stop();
  });

  it("with the setting off: never asks, and forgets what rows had", async () => {
    vi.useFakeTimers();
    setPorts("a", [p(3000)]);
    const asks: number[][] = [];
    const stop = startPortsPoll(deps({ asks, on: () => false }), 1_000);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asks).toEqual([]);
    expect(portsOf("a")).toEqual([]);
    stop();
  });

  it("asks nothing while the window is not in front or no row is drawn, and keeps what it showed", async () => {
    vi.useFakeTimers();
    let front = false;
    let rows = [{ id: "a", pty: 7 }];
    const asks: number[][] = [];
    setPorts("a", [p(4000)]);
    const stop = startPortsPoll(deps({ asks, inFront: () => front, rows: () => rows }), 1_000);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(asks).toEqual([]);
    expect(portsOf("a")).toEqual([p(4000)]);
    front = true;
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asks).toEqual([[7]]);
    // the row is no longer drawn: forgotten, and nothing is asked
    rows = [];
    await vi.advanceTimersByTimeAsync(3_000);
    expect(asks.length).toBe(1);
    expect(portsOf("a")).toEqual([]);
    stop();
  });

  it("sends no second ask while one is out, for up to 8 s", async () => {
    vi.useFakeTimers();
    let asks = 0;
    const stop = startPortsPoll(deps({ ask: () => (asks++, new Promise(() => undefined)) }), 1_000);
    await vi.advanceTimersByTimeAsync(0);
    expect(asks).toBe(1);
    await vi.advanceTimersByTimeAsync(PORTS_ASK_TIMEOUT_MS - 1_500);
    expect(asks).toBe(1);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(asks).toBe(2);
    stop();
  });

  it("an answer in time leaves no 8 s timer behind, only the next tick's", async () => {
    vi.useFakeTimers();
    const stop = startPortsPoll(deps(), 2_000);
    await vi.advanceTimersByTimeAsync(0);
    expect(portsOf("a")).toEqual([p(3000)]);
    expect(vi.getTimerCount()).toBe(1);
    stop();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("asks nothing while the session ends, and goes on after", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", {});
    const asks: number[][] = [];
    await onEndNotice({ ending: true, ttlMs: 120_000 });
    const stop = startPortsPoll(deps({ asks }), 1_000);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(asks).toEqual([]);
    await onEndNotice({ ending: false, ttlMs: 0 });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asks).toEqual([[7]]);
    stop();
  });

  it("a row that ended while the ask was out is not set again", async () => {
    vi.useFakeTimers();
    let rows = [{ id: "a", pty: 7 }];
    let answer: (v: { pty: number; ports: unknown }[]) => void = () => undefined;
    const stop = startPortsPoll(deps({ rows: () => rows, ask: () => new Promise((res) => (answer = res)) }), 1_000);
    await vi.advanceTimersByTimeAsync(0);
    rows = [];
    answer([{ pty: 7, ports: [p(3000)] }]);
    await vi.advanceTimersByTimeAsync(0);
    expect(portsOf("a")).toEqual([]);
    stop();
  });
});
