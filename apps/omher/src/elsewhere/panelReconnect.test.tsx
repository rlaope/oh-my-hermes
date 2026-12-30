// Reconnect recovery for panel tabs (issue #4224): Terminal, Worktrees, Diff (Desktop & Extended), and Plans.
// Runs the real components against a real createStore(fakeBridge) with a minimal React hook harness so
// connection/connectionId transitions, useEffect cleanups, and Refresh buttons execute without a browser.
import { testBot } from "../state/__fixtures__/bridge";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent, TerminalRun, Worktree, WorktreeDiff } from "../lib/protocol";
import type { AgentRunSummary } from "../lib/runs";
import type { BridgeLike, Store } from "../state/store";

type Cleanup = (() => void) | void;
type Hooks = { slots: unknown[]; deps: (unknown[] | undefined)[]; cleanups: (Cleanup | undefined)[] };

const env = vi.hoisted(() => ({
  hooks: { slots: [], deps: [], cleanups: [] } as Hooks,
  at: 0,
  narrow: false,
  store: null as Store | null,
  pendingEffects: [] as { hooks: Hooks; i: number; fn: () => Cleanup }[],
}));

vi.mock("react", async (load) => {
  const actual = await load<typeof import("react")>();
  const slot = <T,>(init: () => T) => {
    const hooks = env.hooks;
    const i = env.at++;
    if (!(i in hooks.slots)) hooks.slots[i] = init();
    return { hooks, i, value: hooks.slots[i] as T };
  };
  return {
    ...actual,
    useState: (init: unknown) => {
      const s = slot(() => (typeof init === "function" ? (init as () => unknown)() : init));
      const set = (v: unknown) => {
        s.hooks.slots[s.i] = typeof v === "function" ? (v as (p: unknown) => unknown)(s.hooks.slots[s.i]) : v;
      };
      return [s.value, set];
    },
    useMemo: (f: () => unknown, deps: unknown[] = []) => {
      const s = slot(() => ({ v: undefined as unknown, d: undefined as unknown[] | undefined }));
      if (!s.value.d || !deps.every((d, n) => Object.is(d, s.value.d![n]))) {
        s.value.d = deps;
        s.value.v = f();
      }
      return s.value.v;
    },
    useRef: (init: unknown) => slot(() => ({ current: init })).value,
    useCallback: (f: unknown) => f,
    useLayoutEffect: () => {},
    useSyncExternalStore: (_sub: unknown, get: () => unknown) => get(),
    useEffect: (effect: () => Cleanup, deps?: unknown[]) => {
      const { hooks, i } = slot(() => null);
      const last = hooks.deps[i];
      if (deps && last && deps.length === last.length && deps.every((d, n) => Object.is(d, last[n]))) return;
      hooks.deps[i] = deps;
      env.pendingEffects.push({ hooks, i, fn: effect });
    },
  };
});

vi.mock("../state/store", async (load) => {
  const actual = await load<typeof import("../state/store")>();
  return {
    ...actual,
    getStore: () => env.store!,
    useStore: () => env.store!.getSnapshot(),
    useBridgeConnection: () => {
      const st = env.store!.getState();
      return st.conn === "open" ? st.connectionId : null;
    },
  };
});

vi.mock("../app/narrow", async (load) => ({ ...(await load<typeof import("../app/narrow")>()), useNarrow: () => env.narrow }));
vi.mock("../app/remote", async (load) => ({ ...(await load<typeof import("../app/remote")>()), useServerMode: () => ({ mode: "local" }) }));
vi.mock("../lib/longPress", async (load) => ({ ...(await load<typeof import("../lib/longPress")>()), useLongPress: () => {} }));
vi.mock("../sessions/sessions", async (load) => ({
  ...(await load<typeof import("../sessions/sessions")>()),
  useSessions: () => ({ list: [], agents: [] }),
}));
vi.mock("../sessions/host", async (load) => ({
  ...(await load<typeof import("../sessions/host")>()),
  getHost: () => ({ worktreeCreate: vi.fn(), worktreeRemove: vi.fn() }),
}));
vi.mock("./useNow", () => ({ useNow: () => 1_800_000_000 }));

import { createStore } from "../state/store";
import { DiffTab, Refresh, TerminalTab, WorktreesTab } from "./PanelTabs";
import { RunsTab } from "../runs/RunsTab";
import { refreshRuns } from "../runs/live";
import { Spinner } from "../ui";

type Node = ReactElement<Record<string, unknown> & { children?: ReactNode }>;
function find(node: ReactNode, match: (el: Node) => boolean, out: Node[] = []): Node[] {
  if (Array.isArray(node)) node.forEach((n) => find(n, match, out));
  else if (node && typeof node === "object" && "props" in node) {
    const el = node as Node;
    if (match(el)) out.push(el);
    find(el.props.children, match, out);
  }
  return out;
}

function makeHarness(renderFn: () => ReactNode) {
  const pool = new Map<string, Hooks>();
  const getHooks = (id: string): Hooks => {
    let h = pool.get(id);
    if (!h) {
      h = { slots: [], deps: [], cleanups: [] };
      pool.set(id, h);
    }
    return h;
  };
  const renderNode = (node: ReactNode, path: string, used: Set<string>): ReactNode => {
    if (Array.isArray(node)) return node.map((child, idx) => renderNode(child, `${path}[${idx}]`, used));
    if (!node || typeof node !== "object" || !("type" in node)) return node;
    const el = node as Node;
    if (typeof el.type === "function" && el.type !== Refresh && el.type !== Spinner) {
      const id = `${path}:${el.type.name || "anon"}:${String(el.key ?? "")}`;
      used.add(id);
      env.hooks = getHooks(id);
      env.at = 0;
      const out = (el.type as (props: unknown) => ReactNode)(el.props);
      return renderNode(out, id, used);
    }
    if (el.props && el.props.children !== undefined) {
      return { ...el, props: { ...el.props, children: renderNode(el.props.children, `${path}.c`, used) } };
    }
    return el;
  };
  const render = (): Node => {
    const used = new Set<string>(["root"]);
    env.hooks = getHooks("root");
    env.at = 0;
    env.pendingEffects = [];
    const rootOut = renderFn();
    const tree = renderNode(rootOut, "root", used) as Node;
    // Unmount removed child component hook slots
    for (const [id, h] of pool) {
      if (used.has(id)) continue;
      for (const c of h.cleanups) if (typeof c === "function") c();
      pool.delete(id);
    }
    const effects = env.pendingEffects.splice(0);
    for (const e of effects) {
      const prev = e.hooks.cleanups[e.i];
      if (typeof prev === "function") prev();
      e.hooks.cleanups[e.i] = e.fn();
    }
    return tree;
  };
  const settle = async (rounds = 6): Promise<Node> => {
    let tree = render();
    for (let i = 0; i < rounds; i++) {
      await new Promise((r) => setTimeout(r, 0));
      tree = render();
    }
    return tree;
  };
  const unmount = () => {
    for (const h of pool.values()) {
      for (let i = 0; i < h.cleanups.length; i++) {
        const c = h.cleanups[i];
        if (typeof c === "function") c();
        h.cleanups[i] = undefined;
      }
    }
    pool.clear();
  };
  return { render, settle, unmount };
}

function makeFixture(botName = "kami") {
  let statusCb!: (s: BridgeStatus) => void;
  let eventCb!: (ev: BridgeEvent) => void;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  let online = true;
  let custom: ((op: string, params: Record<string, unknown>) => unknown) | null = null;
  const bot: Bot = testBot({ name: botName, display_name: botName, is_default: true });
  const bridge: BridgeLike = {
    connect: async () => {
      statusCb?.("open");
    },
    onStatus: (h) => {
      statusCb = h;
      return () => {};
    },
    onAny: (h) => {
      eventCb = h;
      return () => {};
    },
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      calls.push({ op, params });
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      if (op === "bots.list") return { bots: [bot] };
      if (op === "chat.open") return { session_id: `s-${botName}`, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      if (op === "thread.list") return { threads: [] };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
      if (custom) return custom(op, params);
      if (!online) throw { code: "disconnected", message: "bridge is not connected" };
      if (op === "panel.terminal") return { runs: [] as TerminalRun[] };
      if (op === "panel.worktrees") return { worktrees: [] as Worktree[] };
      if (op === "panel.diff" || op === "panel.diff_ext") return { path: "/repo", branch: "main", repo: "app", scope: "uncommitted", files: [], patch: "", truncated: false } as WorktreeDiff;
      if (op === "runs.list") return { runs: [] as AgentRunSummary[] };
      if (op === "runs.cli") return { runs: [] as AgentRunSummary[] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge, { now: () => 1_800_000_000_000 });
  env.store = store;
  return {
    bot,
    store,
    calls,
    count: (op: string) => calls.filter((c) => c.op === op).length,
    setOnline: (v: boolean) => {
      online = v;
    },
    setHandler: (fn: typeof custom) => {
      custom = fn;
    },
    status: (s: BridgeStatus) => statusCb(s),
    emit: (ev: BridgeEvent) => eventCb(ev),
  };
}

const textOf = (node: ReactNode): string => {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (typeof node === "object" && "props" in node) return textOf((node as Node).props.children);
  return "";
};

const refreshButtons = (tree: Node) => find(tree, (el) => el.type === Refresh);

const sampleRun = (id = "r1", command = "npm test"): TerminalRun => ({
  id,
  command,
  output: "ok",
  exit_code: 0,
  cwd: "/Users/demo/app",
  source: "tui",
  session_id: "s1",
  ts: 1_800_000_000,
});

const sampleTree = (path = "/Users/demo/app"): Worktree => ({
  path,
  repo: "app",
  branch: "main",
  head: "3f2c1a9e0",
  dirty: 0,
  last: 1_800_000_000,
});

const sampleDiff = (path = "/Users/demo/app"): WorktreeDiff => ({
  path,
  branch: "main",
  repo: "app",
  scope: "uncommitted",
  files: [{ path: "src/a.ts", add: 1, del: 0 }],
  patch: "diff --git a/src/a.ts b/src/a.ts\n--- a/src/a.ts\n+++ b/src/a.ts\n@@ -1 +1,2 @@\n a\n+b",
  truncated: false,
});

describe("PanelTabs and Plans reconnect recovery (#4224)", () => {
  beforeEach(() => {
    env.narrow = false;
    vi.stubGlobal("document", {
      visibilityState: "visible",
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    vi.stubGlobal("window", {
      matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
      addEventListener: () => {},
      removeEventListener: () => {},
    });
  });

  afterEach(() => {
    env.store?.dispose();
    env.store = null;
    vi.unstubAllGlobals();
  });

  it("TerminalTab: link drop while a turn runs ends turn and reconnect auto-reloads runs without a click", async () => {
    const f = makeFixture("term-live");
    await f.store.actions.init();
    let reads = 0;
    f.setHandler((op) => {
      if (op !== "panel.terminal") throw new Error(`unexpected ${op}`);
      reads += 1;
      if (reads === 2) throw { code: "disconnected", message: "bridge is not connected" };
      return { runs: [sampleRun(`r${reads}`, reads === 1 ? "ls" : "git status")] };
    });
    f.emit({ event: "turn.start", bot: f.bot.name } as BridgeEvent);

    const h = makeHarness(() => TerminalTab({ bot: f.bot }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("ls");

      // Link drops while the turn runs (ends turn -> running flips true -> false)
      f.status("closed");
      tree = await h.settle();
      expect(f.store.getState().chats[f.bot.name]?.turn).toBeNull();
      // Should not fire a doomed read while disconnected
      expect(reads).toBe(1);

      // Reconnect: auto-reloads with the post-reconnect output
      reads = 2;
      f.status("open");
      tree = await h.settle();
      expect(reads).toBe(3);
      expect(textOf(tree)).toContain("git status");
      expect(find(tree, (el) => el.props["data-testid"] === "panel-terminal")).toHaveLength(1);
    } finally {
      h.unmount();
    }
  });

  it("TerminalTab: read failed while disconnected shows Refresh button and auto-reloads on reconnect", async () => {
    const f = makeFixture("term-fail");
    await f.store.actions.init();
    f.status("closed");
    f.setOnline(false);

    const h = makeHarness(() => TerminalTab({ bot: f.bot }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("bridge is not connected");
      const btns = refreshButtons(tree);
      expect(btns).toHaveLength(1);
      expect(renderToStaticMarkup(btns[0]!)).toContain('aria-label="Refresh"');

      // Reconnect without clicking Refresh
      f.setOnline(true);
      f.setHandler((op) => (op === "panel.terminal" ? { runs: [sampleRun("r9", "pwd")] } : {}));
      f.status("open");
      tree = await h.settle();
      expect(textOf(tree)).toContain("pwd");
      expect(textOf(tree)).not.toContain("bridge is not connected");
    } finally {
      h.unmount();
    }
  });

  it("TerminalTab: persistent non-link error while connected does not loop and retries on Refresh click", async () => {
    const f = makeFixture("term-persist");
    await f.store.actions.init();
    let fail = true;
    f.setHandler((op) => {
      if (op !== "panel.terminal") return {};
      if (fail) throw { code: "gateway_error", message: "db unreadable" };
      return { runs: [sampleRun("r-ok", "echo recovered")] };
    });

    const h = makeHarness(() => TerminalTab({ bot: f.bot }));
    try {
      let tree = await h.settle(8);
      expect(f.count("panel.terminal")).toBe(1);
      expect(textOf(tree)).toContain("db unreadable");
      const btns = refreshButtons(tree);
      expect(btns).toHaveLength(1);

      fail = false;
      (btns[0]!.props.onClick as () => void)();
      tree = await h.settle();
      expect(f.count("panel.terminal")).toBe(2);
      expect(textOf(tree)).toContain("echo recovered");
    } finally {
      h.unmount();
    }
  });

  it("WorktreesTab: disconnect failure shows Refresh and auto-reloads on reconnect; Refresh retries with fresh data", async () => {
    const f = makeFixture("wt-rec");
    await f.store.actions.init();
    f.status("closed");
    f.setOnline(false);

    const h = makeHarness(() => WorktreesTab({ bot: f.bot, onOpenDiff: () => {} }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("bridge is not connected");
      expect(refreshButtons(tree)).toHaveLength(1);

      f.setOnline(true);
      let fail = false;
      let calls = 0;
      f.setHandler((op) => {
        if (op !== "panel.worktrees") return {};
        calls += 1;
        if (fail) throw { code: "gateway_error", message: "git failed" };
        return { worktrees: [sampleTree(`/Users/demo/repo-${calls}`)] };
      });
      f.status("open");
      tree = await h.settle();
      expect(textOf(tree)).toContain("repo-1");
      expect(calls).toBe(1);

      // Persistent error after manual refresh + retry bypasses TTL cache
      fail = true;
      (refreshButtons(tree)[0]!.props.onClick as () => void)();
      tree = await h.settle();
      expect(textOf(tree)).toContain("git failed");
      expect(refreshButtons(tree)).toHaveLength(1);

      fail = false;
      (refreshButtons(tree)[0]!.props.onClick as () => void)();
      tree = await h.settle();
      expect(textOf(tree)).toContain("repo-3");
    } finally {
      h.unmount();
    }
  });

  it.each([
    { label: "DesktopDiffTab", narrow: false },
    { label: "ExtendedDiffTab", narrow: true },
  ])("$label: trees and diff failures during disconnect show Refresh and recover on reconnect", async ({ narrow }) => {
    env.narrow = narrow;
    const f = makeFixture(narrow ? "diff-ext-rec" : "diff-desk-rec");
    await f.store.actions.init();
    f.status("closed");
    f.setOnline(false);

    const h = makeHarness(() => DiffTab({ bot: f.bot, path: null, onPick: () => {} }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("bridge is not connected");
      expect(refreshButtons(tree)).toHaveLength(1);

      let diffFail = true;
      f.setOnline(true);
      f.setHandler((op) => {
        if (op === "panel.worktrees") return { worktrees: [sampleTree("/Users/demo/diff-app")] };
        if (op === "panel.diff" || op === "panel.diff_ext") {
          if (diffFail) throw { code: "disconnected", message: "bridge is not connected" };
          return sampleDiff("/Users/demo/diff-app");
        }
        return {};
      });
      f.status("open");
      tree = await h.settle();
      expect(textOf(tree)).toContain("bridge is not connected");
      expect(refreshButtons(tree)).toHaveLength(1);

      // Second drop + reconnect recovers diff automatically
      diffFail = false;
      f.status("closed");
      f.status("open");
      tree = await h.settle();
      expect(textOf(tree)).toContain("src/a.ts");
      expect(textOf(tree)).not.toContain("bridge is not connected");
    } finally {
      h.unmount();
    }
  });

  it("RunsTab (Plans): read failure while disconnected shows Refresh and auto-reloads on reconnect", async () => {
    const f = makeFixture("plans-rec");
    await f.store.actions.init();
    f.status("closed");
    f.setOnline(false);
    // Mirrors PanelButton's useRunsPoll failing while the bridge is down
    await refreshRuns(f.bot.name);

    const h = makeHarness(() => RunsTab({ bot: f.bot }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("bridge is not connected");
      const btns = refreshButtons(tree);
      expect(btns).toHaveLength(1);
      expect(renderToStaticMarkup(btns[0]!)).toContain('aria-label="Refresh"');

      f.setOnline(true);
      f.setHandler((op) => {
        if (op === "runs.list") return { runs: [] };
        if (op === "runs.cli") return { runs: [] };
        return {};
      });
      f.status("open");
      tree = await h.settle();
      expect(textOf(tree)).not.toContain("bridge is not connected");
      expect(find(tree, (el) => el.props["data-testid"] === "plans-empty")).toHaveLength(1);
    } finally {
      h.unmount();
    }
  });

  it("RunsTab (Plans): mounting after reconnect clears a cached disconnect error from earlier poll", async () => {
    const f = makeFixture("plans-mount-after-rec");
    await f.store.actions.init();
    f.status("closed");
    f.setOnline(false);
    // Poll fails while panel is closed
    await refreshRuns(f.bot.name);

    // Bridge reconnects before the user opens Plans
    f.setOnline(true);
    f.setHandler((op) => {
      if (op === "runs.list") return { runs: [] };
      if (op === "runs.cli") return { runs: [] };
      return {};
    });
    f.status("open");

    const h = makeHarness(() => RunsTab({ bot: f.bot }));
    try {
      const tree = await h.settle();
      expect(textOf(tree)).not.toContain("bridge is not connected");
      expect(find(tree, (el) => el.props["data-testid"] === "plans-empty")).toHaveLength(1);
    } finally {
      h.unmount();
    }
  });

  describe("RunsTab (Plans): the run a chat link names", () => {
    const setup = async (name: string) => {
      const f = makeFixture(name);
      await f.store.actions.init();
      const run = (session: string, over: Partial<AgentRunSummary> = {}): AgentRunSummary => ({
        id: `dag:${session}/build`, kind: "dag", owner: { type: "bot", id: name }, title: "Build", state: "done",
        started: 1_800_000_000, updated: 2, counts: { nodes: 1, done: 1, running: 0, failed: 0 }, origin: { session, kind: "thread", title: "Site" }, ...over,
      });
      let runs: AgentRunSummary[] = [];
      f.setHandler((op) => (op === "runs.list" ? { runs } : op === "runs.cli" ? { runs: [run("x", { id: "claude:x", agent: "claude", origin: undefined })] } : new Promise(() => {})));
      const h = makeHarness(() => RunsTab({ bot: f.bot }));
      const see = async () => {
        const tree = await h.settle();
        const ids = (id: string) => find(tree, (el) => el.props["data-testid"] === id);
        return { shown: ids("run-graph-box")[0]?.props["data-run"] ?? null, offered: ids("run-match"), when: ids("run-row-started").map(textOf), missing: ids("run-missing").length };
      };
      return {
        f, h, run, see,
        list: (...r: AgentRunSummary[]) => ((runs = r), refreshRuns(name)),
        on: (thread: string | null) => f.store.dispatch({ type: "ui.thread", bot: name, thread }),
        open: (id: string | null, thread?: string | null) => f.store.actions.openRun(id, thread === undefined ? undefined : { bot: name, thread }),
      };
    };

    it("offers another thread's run of the name until this thread's own is listed, then opens that", async () => {
      const { h, run, see, list, on, open } = await setup("link-late");
      try {
        await list(run("s2"));
        on("s1");
        open("build", "s1");
        const early = await see();
        expect([early.shown, early.offered.length, early.missing]).toEqual([null, 1, 0]);
        await list(run("s2"), run("s1"));
        expect(await see()).toMatchObject({ shown: "dag:s1/build", offered: [] });
        // a name nothing has says so, and never opens the first plan instead
        open("deploy", "s1");
        expect(await see()).toMatchObject({ shown: null, offered: [], missing: 1 });
      } finally {
        h.unmount();
      }
    });

    it("offers another thread's only run of the name on a bridge that names no origins, and opens it for the main chat", async () => {
      const { h, run, see, list, on, open } = await setup("link-older");
      try {
        await list(run("s2", { origin: undefined }));
        on("s1");
        open("build", "s1");
        const asked = await see();
        expect([asked.shown, asked.offered.length, asked.missing]).toEqual([null, 1, 0]);
        (asked.offered[0].props.onClick as () => void)();
        expect(await see()).toMatchObject({ shown: "dag:s2/build", offered: [] });
        on(null);
        open("build", null);
        expect(await see()).toMatchObject({ shown: "dag:s2/build", offered: [] });
      } finally {
        h.unmount();
      }
    });

    it("keeps a selection to the conversation it was made in, across All, a CLI run and an auto-open", async () => {
      const { f, h, run, see, list, on, open } = await setup("link-switch");
      try {
        await list(run("s2"), run("s1"), run("m", { origin: { session: "m", kind: "main" } }));
        on("s1");
        open("build", "s1");
        expect((await see()).shown).toBe("dag:s1/build");
        // another conversation opens on its own plan; coming back finds the selection again
        on("s2");
        expect((await see()).shown).toBe("dag:s2/build");
        on(null);
        expect((await see()).shown).toBe("dag:m/build");
        on("s1");
        expect((await see()).shown).toBe("dag:s1/build");
        // rows picked under All, and the main chat's fan-out that opens the panel over a thread: explicit, so they show
        for (const [id, from, shown] of [["dag:s2/build", undefined, "dag:s2/build"], ["claude:x", undefined, "claude:x"], ["build", null, "dag:m/build"]] as const) {
          open(id, from);
          expect((await see()).shown).toBe(shown);
          on("s2");
          expect((await see()).shown).toBe("dag:s2/build");
          on("s1");
        }
        // a pinned lead chat's link to another bot's run is not this bot's run of the name
        f.store.actions.openRun("build", { bot: "someone", thread: null });
        expect(await see()).toMatchObject({ shown: null, missing: 1 });
        open(null);
        expect((await see()).shown).toBe("dag:s1/build");
      } finally {
        h.unmount();
      }
    });

    it("keeps the selection when the open thread's id moves along its compression", async () => {
      const { h, run, see, list, on, open } = await setup("link-lineage");
      try {
        const origin = { session: "s0", kind: "thread" as const, title: "Site", lineage: ["s0", "s1"] };
        await list(run("s2"), run("s0", { origin }), run("s1", { id: "dag:s1/test", origin: { ...origin, session: "s1" } }));
        on("s0");
        open("test", "s0");
        expect((await see()).shown).toBe("dag:s1/test");
        on("s1");
        expect((await see()).shown).toBe("dag:s1/test");
      } finally {
        h.unmount();
      }
    });

    it("tells apart two runs with one name, title and chat by when each started, and opens the one picked", async () => {
      const { h, run, see, list, on, open } = await setup("link-twins");
      try {
        const origin = { session: "s0", kind: "thread" as const, title: "Site", lineage: ["s0", "s1"] };
        await list(run("s0", { origin }), run("s1", { origin, started: 1_800_000_007 }));
        on("s1");
        open("build", "s1");
        const { shown, offered, when } = await see();
        expect(shown).toBeNull();
        expect(offered).toHaveLength(2);
        expect(new Set(when).size).toBe(2);
        expect(offered.map((el) => String(el.props.title).split(" · ").pop())).toEqual(["dag:s0/build", "dag:s1/build"]);
        (offered[1].props.onClick as () => void)();
        expect(await see()).toMatchObject({ shown: "dag:s1/build", offered: [] });
      } finally {
        h.unmount();
      }
    });
  });

  it("WorktreesTab: reconnect bypasses the 10 s TTL cache and fetches fresh worktrees", async () => {
    const f = makeFixture("wt-ttl-rec");
    await f.store.actions.init();
    let calls = 0;
    f.setHandler((op) => {
      if (op !== "panel.worktrees") return {};
      calls += 1;
      return { worktrees: [sampleTree(`/Users/demo/ttl-repo-${calls}`)] };
    });

    const h = makeHarness(() => WorktreesTab({ bot: f.bot, onOpenDiff: () => {} }));
    try {
      let tree = await h.settle();
      expect(textOf(tree)).toContain("ttl-repo-1");
      expect(calls).toBe(1);

      f.status("closed");
      f.status("open");
      tree = await h.settle();
      expect(calls).toBe(2);
      expect(textOf(tree)).toContain("ttl-repo-2");
    } finally {
      h.unmount();
    }
  });
});
