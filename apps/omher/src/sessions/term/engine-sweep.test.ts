import { Terminal } from "@xterm/xterm";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { afterOpen, bracketedPaste, feed, isParked, live, onVisible, type Remake } from "./engine";
import { PARK_HIDDEN_MS, PARK_SWEEP_MS } from "./park";
import { readTermSettings } from "./settings";

// A real xterm parser and serializer, without a renderer or input surface.
vi.mock("./engine-input", () => ({ attachInput: () => () => {} }));
vi.mock("./engine-file-links", () => ({ attachFileLinks: () => () => {} }));
vi.mock("./engine-links", () => ({ attachLinks: () => () => {}, isMacPlatform: () => false }));
vi.mock("./engine-ime", () => ({ attachIme: () => () => {} }));

const cleanups: (() => void)[] = [];
function terminal() {
  const term = new Terminal({ allowProposedApi: true });
  const el = Object.assign(new EventTarget(), { isConnected: false }) as unknown as HTMLElement;
  const undo = afterOpen(term, el, { ...readTermSettings(), gpu: "off", images: false }, () => {
    throw new Error("a sweep should never restore a terminal");
  });
  cleanups.push(() => {
    const parked = isParked(term);
    undo();
    if (!parked) term.dispose();
  });
  return term;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
});

afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function sweep() {
  await vi.dynamicImportSettled();
  vi.advanceTimersByTime(PARK_HIDDEN_MS);
  await vi.dynamicImportSettled();
}

it("queues restored text before one intact PTY message while grapheme widths load", async () => {
  const term = terminal();
  const writes = vi.spyOn(term, "write");
  const history = "x".repeat(16 * 1024 + 1);
  const live = new Uint8Array(64 * 1024).fill(121);
  const order: string[] = [];
  feed(term, history, () => order.push("divider"));
  feed(term, live, () => order.push("credit"));
  expect(writes).not.toHaveBeenCalled();
  await vi.dynamicImportSettled();
  await vi.advanceTimersByTimeAsync(500);
  expect(writes.mock.calls.map(([part]) => part.length)).toEqual([16 * 1024, 1, live.length]);
  expect(writes.mock.calls[2][0]).toBe(live);
  expect(order).toEqual(["divider", "credit"]);
});

it("parks one terminal per posted task, skips terminals shown meanwhile and closes both ports", async () => {
  const posted: (() => void)[] = [];
  const close1 = vi.fn();
  const close2 = vi.fn();
  vi.stubGlobal("MessageChannel", class {
    port1 = { onmessage: () => {}, close: close1 };
    port2 = { postMessage: () => posted.push(this.port1.onmessage), close: close2 };
  });
  const first = terminal();
  const shown = terminal();
  const last = terminal();
  await sweep();
  expect([first, shown, last].map(isParked)).toEqual([true, false, false]);
  onVisible(shown, true);
  // Even if the timer ticks again while a message is queued, there is only one active sweep.
  vi.advanceTimersByTime(PARK_SWEEP_MS);
  expect(posted).toHaveLength(1);
  posted.shift()!();
  await Promise.resolve();
  expect([first, shown, last].map(isParked)).toEqual([true, false, true]);
  expect(posted).toHaveLength(0);
  expect(close1).toHaveBeenCalledTimes(1);
  expect(close2).toHaveBeenCalledTimes(1);
});

it("falls back to separate timer tasks when message channels are unavailable", async () => {
  vi.stubGlobal("MessageChannel", undefined);
  const first = terminal();
  const last = terminal();
  await sweep();
  expect([first, last].map(isParked)).toEqual([true, false]);
  await vi.advanceTimersByTimeAsync(1);
  expect(isParked(last)).toBe(true);
});

it("restores all rows before the next PTY write and reuses the shown terminal", async () => {
  const el = Object.assign(new EventTarget(), { isConnected: false }) as unknown as HTMLElement;
  let current: Terminal;
  let undo: () => void;
  const remake: Remake = ({ cols, rows }) => {
    current = new Terminal({ cols, rows, scrollback: 800, allowProposedApi: true });
    undo = afterOpen(current, el, { ...readTermSettings(), gpu: "off", images: false }, remake);
    return current;
  };
  const first = remake({ cols: 80, rows: 24 });
  cleanups.push(() => {
    const parked = isParked(current);
    undo();
    if (!parked) current.dispose();
  });
  const lines = Array.from({ length: 510 }, (_, i) => `line ${i} 한글 👩‍💻 ${"x".repeat(30)}`);
  feed(first, lines.join("\r\n") + "\x1b[?2004h");
  await sweep();
  expect(isParked(first)).toBe(true);
  expect(bracketedPaste(first)).toBe(true);
  const next = live(first);
  expect(next).not.toBe(first);
  expect(bracketedPaste(next)).toBe(true);
  onVisible(next, true);
  const credit = vi.fn();
  feed(first, new TextEncoder().encode("\r\nnext output"), credit);
  expect(credit).not.toHaveBeenCalled();
  await vi.dynamicImportSettled();
  await vi.advanceTimersByTimeAsync(500);
  expect(credit).toHaveBeenCalledTimes(1);
  const b = next.buffer.active;
  expect(Array.from({ length: b.length }, (_, i) => b.getLine(i)?.translateToString(true))).toEqual([...lines, "next output"]);
  await sweep();
  expect(live(first)).toBe(next);
  expect(isParked(next)).toBe(false);
});
