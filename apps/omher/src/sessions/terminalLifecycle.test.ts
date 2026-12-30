// Run the real sessions lifecycle and xterm parser without attaching a renderer to the page.
import { Terminal } from "@xterm/xterm";
import { afterEach, expect, it, vi } from "vitest";
import { getShellHost } from "../terminal/host";
import { createStore } from "../state/store";
import { dispatchSessionFg } from "./fg";
import { MockHost } from "./host";
import { createSessions } from "./sessions";
import { termActs } from "./termActivity";
import { termAsks } from "./termAsks";

vi.mock("./term/engine", async (actual) => ({
  ...(await actual<typeof import("./term/engine")>()),
  afterOpen: () => vi.fn(),
}));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function terminalRow(agent: "codex" | "grok" | "shell" = "grok") {
  const host = new MockHost({});
  const store = createStore({ connect: async () => {}, onAny: () => () => {}, onStatus: () => () => {}, request: (async () => ({})) as never });
  const ss = createSessions(host, () => store);
  const id = ss.startTerminal(agent, "/work")!;
  const start = vi.spyOn(host, "start");
  const box = { appendChild: vi.fn() } as unknown as HTMLElement;
  vi.spyOn(Terminal.prototype, "open").mockImplementation(() => {});
  vi.spyOn(Terminal.prototype, "focus").mockImplementation(() => {});
  vi.stubGlobal("document", { visibilityState: "visible", hasFocus: () => true, createElement: () => Object.assign(new EventTarget(), { remove: vi.fn() }) });
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
  vi.stubGlobal("ResizeObserver", class {
    observe = vi.fn();
    disconnect = vi.fn();
  });
  return { id, ss, host, start, attach: () => ss.attach(id, box, "dark") };
}

it("translates each row once on confirmation and reads fresh output on the next scan", async () => {
  const { ss, id, start, attach } = terminalRow("codex");
  start.mockResolvedValueOnce(19);
  const detach = attach();
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
  const term = vi.mocked(Terminal.prototype.open).mock.contexts[0] as Terminal;
  const read = vi.spyOn(term.buffer.active, "getLine");
  const data = start.mock.calls[0][4];
  vi.useFakeTimers();
  try {
    data("\x1b[" + (term.rows - 5) + ";1HDetails\r\nBuild output\r\nChoose a target?\r\n› 1. Debug\r\n  2. Release\r\nEnter to select");
    await vi.advanceTimersByTimeAsync(500); // initial dialog read at 250 ms, sidebar line at 500 ms
    expect(termAsks()).toEqual([]);
    read.mockClear();
    await vi.advanceTimersByTimeAsync(50); // confirmation 300 ms after the first read
    expect(read).toHaveBeenCalledTimes(term.rows);
    expect(new Set(read.mock.calls.map(([y]) => y)).size).toBe(term.rows);
    expect(termAsks()[0]).toMatchObject({ session: id, context: ["Details", "Build output"], menu: { cursor: 0, options: [{ label: "Debug" }, { label: "Release" }] } });
    read.mockClear();
    data("\x1b[2J\x1b[" + term.rows + ";1Hdone");
    await vi.advanceTimersByTimeAsync(250);
    expect(read).toHaveBeenCalledTimes(1);
    expect(termAsks()).toEqual([]);
  } finally {
    ss.close(id);
    ss.close(id);
    detach();
  }
});

it("closes a PTY that starts late and ignores its data after the row is gone", async () => {
  const { id, ss, host, start, attach } = terminalRow();
  let finish!: (pty: number) => void;
  start.mockReturnValueOnce(new Promise<number>((resolve) => (finish = resolve)));
  const close = vi.spyOn(host, "close");
  const detach = attach();
  await vi.waitFor(() => expect(start).toHaveBeenCalledOnce());
  expect(termActs.get(id).runAt).toBeDefined();
  ss.close(id);
  detach();
  start.mock.calls[0][4]("late output");
  finish(17);
  await vi.waitFor(() => expect(close).toHaveBeenCalledWith(17));
  expect(termActs.get(id)).toBe(termActs.get("unknown"));
  expect(ss.getState().list).toEqual([]);
});

it("keeps activity through restart and Undo and forgets it only after a permanent close", async () => {
  const { id, ss, host, start, attach } = terminalRow();
  start.mockRejectedValueOnce(new Error("start interrupted")).mockResolvedValueOnce(18);
  const ack = vi.spyOn(host, "ack");
  const detachFirst = attach();
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("failed"));
  detachFirst();
  termActs.patch(id, { lastLine: "work in progress" });
  await ss.restart(id);
  expect(ss.termRun(id)).toBe(1);
  const detach = attach();
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
  const before = termActs.get(id);
  expect(before.lastLine).toBe("work in progress");
  start.mock.calls[0][4]("old program");
  expect(termActs.get(id)).toBe(before);
  ss.close(id);
  expect(termActs.get(id)).toBe(before);
  start.mock.calls[1][4]("한");
  await vi.waitFor(() => expect(ack).toHaveBeenCalledWith(18, 3));
  expect(ss.undoClose(id)).toBe(true);
  expect(termActs.get(id).lastOut).toBeDefined();
  ss.close(id);
  ss.close(id); // finish the undo window
  detach();
  start.mock.calls[1][4]("late output");
  expect(termActs.get(id)).toBe(termActs.get("unknown"));
  expect(ss.termRun(id)).toBe(0);
  expect(ss.getState().list).toEqual([]);
});

it("releases the PTY once when the shell exits and its row disappears", async () => {
  const { ss, attach } = terminalRow("shell");
  const shell = getShellHost();
  const start = vi.spyOn(shell, "start").mockResolvedValue({ id: 30, cwd: "/work" });
  const close = vi.spyOn(shell, "close").mockResolvedValue(undefined);
  const detach = attach();
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
  const exit = start.mock.calls[0][4];
  exit(0);
  exit(0);
  expect(ss.getState().list).toEqual([]);
  expect(close.mock.calls).toEqual([[30]]);
  detach();
});

it.each(["codex", "shell"] as const)("restores conversation tracking for a %s row after an ask fell in the Undo window", async (agent) => {
  const { id, ss, host, start, attach } = terminalRow(agent);
  const next = "a1000000-0000-4000-8000-000000000001";
  if (agent === "shell") {
    vi.spyOn(getShellHost(), "start").mockResolvedValue({ id: 31, cwd: "/work" });
    vi.spyOn(getShellHost(), "close").mockResolvedValue(undefined);
  } else start.mockResolvedValueOnce(31);
  const ask = vi.spyOn(host, "codexConversation").mockResolvedValue(next);
  vi.useFakeTimers();
  const detach = attach();
  try {
    await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
    if (agent === "shell") dispatchSessionFg({ id: 31, agent: "codex" });
    ss.close(id);
    await vi.advanceTimersByTimeAsync(5500);
    expect(ask).not.toHaveBeenCalled();
    expect(ss.undoClose(id)).toBe(true);
    await vi.advanceTimersByTimeAsync(5100);
    expect(ask.mock.calls).toEqual([[31]]);
    expect(ss.getState().list[0]?.[agent === "shell" ? "fgSession" : "agentSession"]).toBe(next);
    ss.close(id);
    await vi.advanceTimersByTimeAsync(20000);
    expect(ask).toHaveBeenCalledOnce();
    expect(ss.undoClose(id)).toBe(false);
  } finally {
    ss.close(id);
    ss.close(id);
    detach();
  }
});

it("keeps a hidden-hold attach off-screen without resizing or focusing an existing terminal, and starts a fresh one hidden", async () => {
  const { id, ss, host, start } = terminalRow("grok");
  start.mockResolvedValueOnce(41);
  const resize = vi.spyOn(host, "resize");
  const focus = vi.mocked(Terminal.prototype.focus);
  const shownBox = { appendChild: vi.fn() } as unknown as HTMLElement;
  const hiddenBox = { appendChild: vi.fn() } as unknown as HTMLElement;

  const detachShown = ss.attach(id, shownBox, "dark");
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
  detachShown();
  resize.mockClear();
  focus.mockClear();

  const detachHidden = ss.attach(id, hiddenBox, "dark", true);
  await Promise.resolve();
  expect(hiddenBox.appendChild).toHaveBeenCalledOnce();
  expect(resize).not.toHaveBeenCalled();
  expect(focus).not.toHaveBeenCalled();
  detachHidden();
  ss.close(id);
  ss.close(id);

  // Fresh hidden attach (e.g. a restored row opened directly into TermChat) still starts the program without focusing.
  const freshId = ss.startTerminal("grok", "/work")!;
  start.mockResolvedValueOnce(42);
  focus.mockClear();
  const detachFresh = ss.attach(freshId, hiddenBox, "dark", true);
  await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
  expect(start).toHaveBeenCalledTimes(2);
  expect(focus).not.toHaveBeenCalled();
  detachFresh();
  ss.close(freshId);
  ss.close(freshId);
});
