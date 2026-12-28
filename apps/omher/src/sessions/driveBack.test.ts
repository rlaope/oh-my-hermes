// @vitest-environment node
// A terminal whose drive was not mounted at omher's start (#4223, unmountedDrive.test.ts) starts by itself when the
// drive comes a moment later, and only then.
import { Terminal } from "@xterm/xterm";
import { afterEach, beforeEach, expect, it, vi, type MockInstance } from "vitest";
import { createStore } from "../state/store";
import { DRIVE_WATCH_MS } from "../terminal/drive";
import { getShellHost, type ShellHost } from "../terminal/host";
import { attachTerm, disposeTerm } from "../terminal/terms";
import { MockHost } from "./host";
import { createSessions } from "./sessions";

vi.mock("./term/engine", async (actual) => ({ ...(await actual<typeof import("./term/engine")>()), afterOpen: () => vi.fn() }));

const FOLDER = "/Volumes/Ext/web app";
const CONV = "a1000000-0000-4000-8000-000000000001";
const LINE = `claude --resume ${CONV}\r`;
const shell = getShellHost() as ShellHost;
const el = () => Object.assign(new EventTarget(), { style: {}, appendChild: vi.fn(), removeChild: vi.fn(), remove: vi.fn() });
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms);
let drive = false;
let page: { activeElement: unknown; body: unknown };
let start: MockInstance<ShellHost["start"]>;
let write: MockInstance<ShellHost["write"]>;
let look: MockInstance<NonNullable<ShellHost["driveMissing"]>>;
let focus: MockInstance<Terminal["focus"]>;

beforeEach(() => {
  vi.useFakeTimers();
  const mem = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v), removeItem: (k: string) => void mem.delete(k), key: () => null, length: 0, clear: () => mem.clear() });
  vi.stubGlobal("window", Object.assign(new EventTarget(), { setTimeout, clearTimeout }));
  page = Object.assign(new EventTarget(), { visibilityState: "visible", hasFocus: () => true, body: el(), activeElement: null, createElement: el });
  vi.stubGlobal("document", page);
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
  vi.stubGlobal("ResizeObserver", class { observe = vi.fn(); disconnect = vi.fn(); });
  vi.spyOn(Terminal.prototype, "open").mockImplementation(() => {});
  focus = vi.spyOn(Terminal.prototype, "focus").mockImplementation(() => {});
  drive = false;
  look = vi.fn(async () => !drive) as never;
  shell.driveMissing = look as never;
  start = vi.spyOn(shell, "start").mockImplementation(async (cwd, _c, _r, onData) => {
    if (!drive) throw new Error("drive not mounted: /Volumes/Ext");
    setTimeout(() => onData("you@mac % "), 20);
    return { id: 77, cwd: cwd ?? "/Users/you" };
  });
  vi.spyOn(shell, "shellInFront").mockResolvedValue(true);
  vi.spyOn(shell, "close").mockResolvedValue(undefined);
  write = vi.spyOn(shell, "write").mockResolvedValue(undefined);
});
afterEach(() => {
  delete shell.driveMissing;
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const open = async () => {
  const store = createStore({ connect: async () => {}, onAny: () => () => {}, onStatus: () => () => {}, request: (async () => ({})) as never });
  const ss = createSessions(new MockHost({}), () => store);
  ss.restore([{ id: "s1", agent: "shell", cwd: FOLDER, startedAt: 1, view: "terminal", running: true, fgCli: "claude", fgSession: CONV } as never]);
  await vi.dynamicImportSettled(); // xterm is loaded on real time, the clock below is not
  await pass(100);
  return { ss, row: () => ss.getState().list[0] };
};
const typed = () => write.mock.calls.map((c) => c[1]);

it("a drive that comes a few seconds later resumes the row in its folder, off the page too", async () => {
  const { row } = await open();
  expect(row()).toMatchObject({ cwd: FOLDER, paused: true });
  await pass(5_000);
  expect(row().paused).toBe(true);
  expect(start).toHaveBeenCalledTimes(1); // it only looks: no start is tried without the drive
  drive = true;
  await pass(10_000);
  expect(row()).toMatchObject({ cwd: FOLDER, status: "running" });
  expect(row().paused).toBeUndefined();
  expect(start.mock.calls.map((c) => c[0])).toEqual([FOLDER, FOLDER]);
  expect(typed()).toEqual([LINE]);
});

it("a drive that comes after a minute waits for the person's Resume", async () => {
  const { ss, row } = await open();
  await pass(DRIVE_WATCH_MS + 5_000);
  const looks = look.mock.calls.length;
  drive = true;
  await pass(DRIVE_WATCH_MS);
  expect(look).toHaveBeenCalledTimes(looks);
  expect(row()).toMatchObject({ cwd: FOLDER, paused: true });
  expect(start).toHaveBeenCalledTimes(1);
  await ss.resume("s1");
  expect(row().status).toBe("starting");
});

it("a row closed while omher looks for its drive starts nothing", async () => {
  const { ss } = await open();
  await pass(2_000);
  ss.close("s1");
  drive = true;
  await pass(DRIVE_WATCH_MS);
  expect(start).toHaveBeenCalledTimes(1);
});

it("a Resume without the drive leaves one look a second, not two", async () => {
  const { ss, row } = await open();
  await ss.resume("s1");
  ss.attach("s1", el() as never, "dark");
  await pass(100);
  expect(row().paused).toBe(true);
  expect(start).toHaveBeenCalledTimes(2);
  look.mockClear();
  await pass(10_000);
  expect(look).toHaveBeenCalledTimes(10);
});

it("a look that fails ends the wait and leaves the row paused", async () => {
  look.mockRejectedValue(new Error("no such command"));
  const { row } = await open();
  drive = true;
  await pass(DRIVE_WATCH_MS);
  expect(look).toHaveBeenCalledTimes(1);
  expect(row()).toMatchObject({ cwd: FOLDER, paused: true });
});

it("a row on the page that resumes by itself leaves the keyboard in the field the person types in", async () => {
  for (const typing of [true, false]) {
    drive = false;
    const { ss, row } = await open();
    // the row's view, as SessionView: it makes the terminal as soon as the row is no longer paused
    let shown = false;
    const stop = ss.subscribe(() => {
      if (shown || row()?.status !== "starting") return;
      shown = true;
      ss.attach("s1", el() as never, "dark");
    });
    page.activeElement = typing ? el() : page.body;
    focus.mockClear();
    drive = true;
    await pass(3_000);
    expect(row().status).toBe("running");
    expect(shown).toBe(true);
    expect(focus).toHaveBeenCalledTimes(typing ? 0 : 1);
    stop();
    ss.close("s1");
  }
});

it("a bottom-panel tab starts in its folder without Enter, once", async () => {
  attachTerm(1, FOLDER, el() as never, "dark", true);
  attachTerm(2, FOLDER, el() as never, "dark", true);
  await vi.dynamicImportSettled();
  await pass(3_000);
  expect(start).toHaveBeenCalledTimes(2);
  disposeTerm(2); // closed while omher looks: its shell never starts
  drive = true;
  await pass(DRIVE_WATCH_MS);
  expect(start).toHaveBeenCalledTimes(3);
  expect(start.mock.calls[2][0]).toBe(FOLDER);
  disposeTerm(1);
});

it("clicking an off-page row right after drive auto-resume still gives it keyboard focus", async () => {
  const { ss, row } = await open();
  drive = true;
  await pass(1_200);
  expect(row().status).toBe("running");
  // Sidebar button holds focus when the person clicks the row within 1s of auto-resume.
  page.activeElement = el();
  focus.mockClear();
  const detach = ss.attach("s1", el() as never, "dark");
  expect(focus).toHaveBeenCalledTimes(1);
  detach();
  ss.close("s1");
});
