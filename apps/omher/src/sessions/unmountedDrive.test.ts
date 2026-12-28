// End-to-end lifecycle tests for terminals whose folder lives on an external drive that is not mounted at launch (#4223).
import { testConnection } from "../state/__fixtures__/bridge";
import { Terminal } from "@xterm/xterm";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createStore } from "../state/store";
import { getShellHost } from "../terminal/host";
import { attachTerm, disposeTerm } from "../terminal/terms";
import { addTerminalTab, getTermPanel, resetTermPanel, setTerminalCwd, TABS_KEY } from "../terminal/state";
import { isFolderGone, setFolderGone } from "./folders";
import { MockHost } from "./host";
import { createSessions } from "./sessions";

vi.mock("./term/engine", async (actual) => ({
  ...(await actual<typeof import("./term/engine")>()),
  afterOpen: () => vi.fn(),
}));

const CONV = "5d0f3c2a-9b1e-4c7d-8a6f-0e1d2c3b4a59";
const NOW = 1_800_000_000_000;

function makeMemoryStorage() {
  const map = new Map<string, string>();
  return {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => {
      map.set(k, v);
    },
    removeItem: (k: string) => {
      map.delete(k);
    },
    clear: () => map.clear(),
  };
}

function makeFakeElement() {
  const el = Object.assign(new EventTarget(), {
    className: "",
    style: { cssText: "" },
    isConnected: false,
    clientWidth: 0,
    clientHeight: 0,
    parentElement: null as unknown,
    appendChild: vi.fn((child: { parentElement?: unknown }) => {
      child.parentElement = el;
      return child;
    }),
    removeChild: vi.fn((child: { parentElement?: unknown }) => {
      child.parentElement = null;
      return child;
    }),
    remove: vi.fn(),
  });
  return el as unknown as HTMLElement;
}

function stubTerminalDom() {
  const storage = makeMemoryStorage();
  const open = vi.spyOn(Terminal.prototype, "open").mockImplementation(() => {});
  vi.spyOn(Terminal.prototype, "focus").mockImplementation(() => {});
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("localStorage", storage);
  const win = Object.assign(new EventTarget(), {
    setTimeout,
    clearTimeout,
  });
  vi.stubGlobal("window", win);
  const doc = Object.assign(new EventTarget(), {
    visibilityState: "visible",
    activeElement: null,
    body: makeFakeElement(),
    hasFocus: () => true,
    createElement: () => makeFakeElement(),
  });
  vi.stubGlobal("document", doc);
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
  return { open, storage };
}

function makeSessions() {
  const host = new MockHost({});
  const store = createStore({
    ...testConnection(),
    request: (async () => ({})) as never,
  });
  const ss = createSessions(host, () => store);
  return { host, store, ss };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setFolderGone("/Volumes/Ext/project", false);
  setFolderGone("/Volumes/Ext/app", false);
  setFolderGone("/Users/alice/deleted", false);
  resetTermPanel();
});

describe("external drive unmounted at launch (#4223)", () => {
  it("preserves original folder and fgBack when drive is missing, types nothing, and resumes claude in its folder after mount", async () => {
    stubTerminalDom();
    const { ss } = makeSessions();
    const shell = getShellHost();
    const extFolder = "/Volumes/Ext/project";
    const start = vi
      .spyOn(shell, "start")
      .mockRejectedValueOnce(new Error("drive not mounted: /Volumes/Ext"))
      .mockResolvedValueOnce({ id: 42, cwd: extFolder });
    const write = vi.spyOn(shell, "write").mockResolvedValue(undefined);
    vi.spyOn(shell, "shellInFront").mockResolvedValue(true);
    vi.spyOn(shell, "close").mockResolvedValue(undefined);

    ss.restore([
      {
        id: "s1",
        agent: "shell",
        cwd: extFolder,
        startedAt: NOW,
        view: "terminal",
        running: true,
        fgCli: "claude",
        fgSession: CONV,
      },
    ]);

    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(ss.getState().list[0]?.paused).toBe(true));

    // Criterion 1 & 2: original folder, fgBack, and running/paused state stay intact; folder is not marked gone; nothing typed.
    const paused = ss.getState().list[0];
    expect(paused.cwd).toBe(extFolder);
    expect(paused.status).toBe("exited");
    expect(paused.paused).toBe(true);
    expect(paused.error).toContain(extFolder);
    expect(paused.fgBack).toEqual({ cli: "claude", session: CONV });
    expect(isFolderGone(extFolder)).toBe(false);
    expect(write).not.toHaveBeenCalled();

    // Criterion 3: after the drive mounts, Resume continues the shell in its original folder and types `claude --resume <id>`.
    await ss.resume("s1");
    expect(ss.getState().list[0]?.paused).toBeUndefined();
    expect(ss.getState().list[0]?.status).toBe("starting");

    const box = makeFakeElement();
    vi.useFakeTimers();
    const detach = ss.attach("s1", box, "dark");
    try {
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(2));
      expect(start.mock.calls[1][0]).toBe(extFolder);
      await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
      expect(ss.getState().list[0]?.cwd).toBe(extFolder);

      // Shell prints prompt output, then settles -> restore line is typed into the shell in extFolder.
      start.mock.calls[1][3]("prompt$ ");
      await vi.advanceTimersByTimeAsync(3_500);
      await vi.waitFor(() => expect(write).toHaveBeenCalledWith(42, `claude --resume ${CONV}\r`));
    } finally {
      detach();
      ss.close("s1");
      ss.close("s1");
    }
  });

  it("never types a restore line into a shell that fell back to home for a really deleted folder, while keeping the deleted-folder notice", async () => {
    stubTerminalDom();
    const { ss } = makeSessions();
    const shell = getShellHost();
    const deleted = "/Users/alice/deleted";
    const start = vi.spyOn(shell, "start").mockResolvedValueOnce({
      id: 55,
      cwd: "/Users/alice",
      resumeLine: "omher-resume-program",
    });
    const write = vi.spyOn(shell, "write").mockResolvedValue(undefined);
    vi.spyOn(shell, "shellInFront").mockResolvedValue(true);
    vi.spyOn(shell, "close").mockResolvedValue(undefined);

    vi.useFakeTimers();
    ss.restore([
      {
        id: "s2",
        agent: "shell",
        cwd: deleted,
        startedAt: NOW,
        view: "terminal",
        running: true,
        fgCli: "claude",
        fgSession: CONV,
      },
    ]);

    try {
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
      await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));

      // Criterion 4: deleted folder falls back to home and marks the old folder gone.
      expect(ss.getState().list[0]?.cwd).toBe("/Users/alice");
      expect(ss.getState().list[0]?.fgBack).toBeUndefined();
      expect(isFolderGone(deleted)).toBe(true);

      // Criterion 2: neither fgBack nor Program Resume is typed into the home shell.
      start.mock.calls[0][3]("home$ ");
      await vi.advanceTimersByTimeAsync(5_000);
      expect(write).not.toHaveBeenCalled();
    } finally {
      ss.close("s2");
      ss.close("s2");
    }
  });

  it("pauses a terminal agent row on an unmounted drive without forgetting its folder or conversation id", async () => {
    stubTerminalDom();
    const { host, ss } = makeSessions();
    const extApp = "/Volumes/Ext/app";
    const start = vi
      .spyOn(host, "start")
      .mockRejectedValueOnce(new Error("drive not mounted: /Volumes/Ext"))
      .mockResolvedValueOnce(77);
    vi.spyOn(host, "close").mockResolvedValue(undefined);

    ss.restore([
      {
        id: "s3",
        agent: "claude",
        cwd: extApp,
        startedAt: NOW,
        view: "terminal",
        open: "terminal",
        running: true,
        agentSession: CONV,
      },
    ]);

    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(ss.getState().list[0]?.paused).toBe(true));
    expect(ss.getState().list[0]).toMatchObject({
      cwd: extApp,
      paused: true,
      agentSession: CONV,
    });
    expect(isFolderGone(extApp)).toBe(false);

    await ss.resume("s3");
    const detach = ss.attach("s3", makeFakeElement(), "dark");
    try {
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(2));
      expect(start.mock.calls[1][0]).toBe("claude");
      expect(start.mock.calls[1][1]).toBe(extApp);
      expect(start.mock.calls[1][6]).toBe(CONV);
      await vi.waitFor(() => expect(ss.getState().list[0]?.status).toBe("running"));
    } finally {
      detach();
      ss.close("s3");
      ss.close("s3");
    }
  });

  it("keeps the bottom terminal panel's original external-drive folder when unmounted and retries on Enter", async () => {
    const { open, storage } = stubTerminalDom();
    const shell = getShellHost();
    const extPanel = "/Volumes/Ext/panel-proj";
    const start = vi
      .spyOn(shell, "start")
      .mockRejectedValueOnce(new Error("drive not mounted: /Volumes/Ext"))
      .mockResolvedValueOnce({ id: 91, cwd: extPanel });
    vi.spyOn(shell, "close").mockResolvedValue(undefined);

    setTerminalCwd(extPanel);
    addTerminalTab();
    const tab = getTermPanel().tabs[0];
    expect(tab.want).toBe(extPanel);

    const box = makeFakeElement();
    const detach = attachTerm(tab.key, tab.want, box, "dark", true);
    try {
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
      await Promise.resolve();
      await Promise.resolve();

      // Saved tab keeps original external-drive folder instead of overwriting with home.
      const afterFail = getTermPanel().tabs[0];
      expect(afterFail.cwd).toBeNull();
      expect(afterFail.want).toBe(extPanel);
      const saved = JSON.parse(storage.getItem(TABS_KEY) || "{}");
      expect(saved.tabs?.[0]?.cwd).toBe(extPanel);

      // After mount, pressing Enter retries in extPanel and succeeds.
      const term = open.mock.contexts.at(-1) as Terminal;
      expect(term).toBeDefined();
      term.input("\r", true);
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(2));
      expect(start.mock.calls[1][0]).toBe(extPanel);
      await vi.waitFor(() => expect(getTermPanel().tabs[0]?.cwd).toBe(extPanel));
    } finally {
      detach();
      disposeTerm(tab.key);
    }
  });
});
