// The Subagents tab's reads (list, tail, stop, pause) against replies that land late, out of order, across a
// reconnect or after the chat changed. A small hook runtime runs the real component without a browser; the bridge
// actions are deferred, so each test picks the order the replies arrive in.
import type { ReactElement, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Effect = { deps?: unknown[]; cleanup?: (() => void) | void };
const env = vi.hoisted(() => ({
  slots: [] as unknown[],
  at: 0,
  dirty: false,
  dead: false,
  lateWrites: 0,
  effects: [] as (() => void)[],
  cleanups: [] as (() => void)[],
  state: {} as { ui: { thread: string | null }; chats: Record<string, { sessionId?: string; resetSeq?: number }> },
  connection: 1 as number | null,
  actions: {} as Record<string, (...args: unknown[]) => Promise<unknown>>,
}));

vi.mock("react", async (load) => {
  const slot = <T,>(init: () => T) => {
    const i = env.at++;
    if (!(i in env.slots)) env.slots[i] = init();
    return { i, value: env.slots[i] as T };
  };
  const same = (a?: unknown[], b?: unknown[]) => !!a && !!b && a.length === b.length && a.every((v, n) => Object.is(v, b[n]));
  const useReducer = (reduce: (state: unknown, action: unknown) => unknown, init: unknown) => {
    const { i, value } = slot(() => init);
    const dispatch = (action?: unknown) => {
      if (env.dead) env.lateWrites += 1;
      const next = reduce(env.slots[i], action);
      if (Object.is(next, env.slots[i])) return;
      env.slots[i] = next;
      env.dirty = true;
    };
    return [value, dispatch];
  };
  return {
    ...(await load<typeof import("react")>()),
    useReducer,
    useState: (init: unknown) =>
      useReducer((prev, v) => (typeof v === "function" ? v(prev) : v), typeof init === "function" ? init() : init),
    useRef: (init: unknown) => slot(() => ({ current: init })).value,
    useCallback: (fn: unknown, deps: unknown[]) => {
      const { value } = slot(() => ({ fn, deps }));
      if (!same(value.deps, deps)) Object.assign(value, { fn, deps });
      return value.fn;
    },
    // as in React: every changed effect's cleanup runs before any new effect body
    useEffect: (run: () => (() => void) | void, deps?: unknown[]) => {
      const { value } = slot((): Effect => ({}));
      if (same(value.deps, deps)) return;
      value.deps = deps;
      env.cleanups.push(() => value.cleanup?.());
      env.effects.push(() => (value.cleanup = run()));
    },
  };
});

vi.mock("../state/store", async (load) => ({
  ...(await load<typeof import("../state/store")>()),
  getStore: () => ({ actions: env.actions }),
  useStore: () => env.state,
  useBridgeConnection: () => env.connection,
}));

import type { Bot } from "../lib/protocol";
import { testBot } from "../state/__fixtures__/bridge";
import { folderKey } from "../state/store";
import { Spinner } from "../ui";
import { SubagentsTab } from "./SubagentsTab";

type El = ReactElement<Record<string, unknown> & { children?: ReactNode }>;
type Call = { op: string; args: unknown[]; resolve: (v: unknown) => void; reject: (e: unknown) => void };

const LOST = { code: "disconnected", message: "bridge connection lost" };
const row = (id: string, status = "running") => ({
  subagent_id: id, goal: `goal ${id}`, status, model: "", last_tool: "", tool_count: 0, accepting_steer: true,
});
const list = (...ids: string[]) => ({ subagents: ids.map((id) => row(id)) });
const status = (paused = false) => ({ supported: true, paused, max_spawn_depth: 2, max_concurrent_children: 3, active: [] });

let bot: Bot;
let tree: ReactNode;
let calls: Call[];

/** Renders until no state change is left, running effects as React does after each commit. */
function render() {
  let turns = 0;
  do {
    if (++turns > 50) throw new Error("render loop");
    env.dirty = false;
    env.at = 0;
    tree = SubagentsTab({ bot });
    env.cleanups.splice(0).forEach((fn) => fn());
    env.effects.splice(0).forEach((fn) => fn());
  } while (env.dirty);
}

async function flush() {
  await vi.advanceTimersByTimeAsync(0);
  render();
}

async function tick(ms: number) {
  await vi.advanceTimersByTimeAsync(ms);
  render();
}

function unmount() {
  for (const slot of env.slots) (slot as Effect | null)?.cleanup?.();
  env.dead = true;
}

function within(node: ReactNode, match: (el: El) => boolean): El[] {
  if (Array.isArray(node)) return node.flatMap((n) => within(n, match));
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const el = node as El;
  return [...(match(el) ? [el] : []), ...within(el.props.children, match)];
}
const find = (match: (el: El) => boolean) => within(tree, match);
const words = (node: ReactNode): string =>
  Array.isArray(node) ? node.map(words).join("")
    : node && typeof node === "object" && "props" in node ? words((node as El).props.children)
      : typeof node === "string" || typeof node === "number" ? String(node) : "";
const byId = (id: string) => find((el) => el.props["data-testid"] === id)[0];
const press = (el: El | undefined) => {
  (el!.props.onClick as () => void)();
  render();
};
const tailButton = (id: string) => within(byId(`subagent-${id}`), (el) => el.type === "button")[0];
const refresh = () => find((el) => el.props.testId === "subagents-refresh")[0]!;
const spinning = () => find((el) => el.type === Spinner).length > 0;
const shown = () => find((el) => el.type === "li").map((el) => String(el.props["data-testid"]));
const tailText = () => words(byId("subagent-tail-view"));
const alertText = () => words(find((el) => el.props.role === "alert")[0]);
const of = (op: string) => calls.filter((c) => c.op === op);

/** Mounted with `ids` listed and every read settled. */
async function mounted(...ids: string[]) {
  render();
  of("subagentsList")[0]!.resolve(list(...ids));
  await flush();
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("window", {
    setInterval: (fn: () => void, ms: number) => setInterval(fn, ms),
    clearInterval: (timer: ReturnType<typeof setInterval>) => clearInterval(timer),
  });
  Object.assign(env, { slots: [], at: 0, dirty: false, dead: false, lateWrites: 0, effects: [], cleanups: [], connection: 1 });
  env.state = { ui: { thread: null }, chats: { kami: { sessionId: "s-kami", resetSeq: 0 } } };
  calls = [];
  const deferred = (op: string) => (...args: unknown[]) =>
    new Promise<unknown>((resolve, reject) => calls.push({ op, args, resolve, reject }));
  env.actions = {
    subagentsList: deferred("subagentsList"),
    subagentsTail: deferred("subagentsTail"),
    subagentsInterrupt: deferred("subagentsInterrupt"),
    delegationPause: deferred("delegationPause"),
    delegationStatus: async () => status(),
  };
  bot = testBot({ name: "kami", display_name: "kami", is_default: true });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("tail", () => {
  it("shows the tail that is open, whatever order the replies land in", async () => {
    await mounted("a", "b");
    press(tailButton("a"));
    press(tailButton("b"));
    const [a, b] = of("subagentsTail");
    b!.resolve({ available: true, text: "log of b" });
    await flush();
    a!.resolve({ available: true, text: "log of a" });
    await flush();
    expect(tailText()).toBe("log of b");
  });

  it("a late error of another tail neither replaces the text nor ends the wait for the open one", async () => {
    await mounted("a", "b");
    press(tailButton("a"));
    press(tailButton("b"));
    const [a, b] = of("subagentsTail");
    a!.reject({ code: "gateway_error", message: "a is gone" });
    await flush();
    expect(tailText()).toBe("…");
    b!.resolve({ available: true, text: "log of b" });
    await flush();
    expect(tailText()).toBe("log of b");
  });

  it("a tail closed and opened again waits for its own read", async () => {
    await mounted("a");
    press(tailButton("a"));
    press(tailButton("a"));
    press(tailButton("a"));
    const [first, second] = of("subagentsTail");
    first!.resolve({ available: true, text: "old" });
    await flush();
    expect(tailText()).toBe("…");
    second!.resolve({ available: true, text: "new" });
    await flush();
    expect(tailText()).toBe("new");
  });
});

describe("refresh and the 3 s poll", () => {
  it("a manual refresh that outlasts the poll interval still ends its spinner with its own answer", async () => {
    await mounted("a");
    press(refresh());
    expect(spinning()).toBe(true);
    await tick(3000);
    of("subagentsList").slice(1).forEach((c, n) => c.resolve(n ? list("a") : list("a", "b")));
    await flush();
    expect(spinning()).toBe(false);
    expect(refresh().props.disabled).toBe(false);
    expect(of("subagentsList")).toHaveLength(2);
    expect(shown()).toEqual(["subagent-a", "subagent-b"]);
  });

  it("polls slower than the interval still land, one at a time", async () => {
    await mounted("a");
    await tick(3000);
    await tick(3000);
    await tick(3000);
    expect(of("subagentsList")).toHaveLength(2);
    of("subagentsList")[1]!.resolve(list("a", "b"));
    await flush();
    expect(shown()).toEqual(["subagent-a", "subagent-b"]);
    await tick(3000);
    expect(of("subagentsList")).toHaveLength(3);
  });

  it("a refresh replaces a poll in flight, and the poll's late failure is dropped", async () => {
    await mounted("a");
    await tick(3000);
    press(refresh());
    const [, poll, manual] = of("subagentsList");
    poll!.reject({ code: "gateway_error", message: "poll failed" });
    await flush();
    expect(spinning()).toBe(true);
    expect(alertText()).toBe("");
    manual!.resolve(list("b"));
    await flush();
    expect(spinning()).toBe(false);
    expect(shown()).toEqual(["subagent-b"]);
  });
});

describe("stop", () => {
  it("the read after a stop replaces a refresh in flight and ends its spinner", async () => {
    await mounted("a", "b");
    press(byId("subagent-stop-a"));
    press(refresh());
    of("subagentsInterrupt")[0]!.resolve({ found: true });
    await flush();
    const [, manual, afterStop] = of("subagentsList");
    afterStop!.resolve(list("b"));
    await flush();
    expect(spinning()).toBe(false);
    manual!.resolve(list("a", "b"));
    await flush();
    expect(shown()).toEqual(["subagent-b"]);
  });

  it("a stop answered after the chat changed shows nothing there and reads nothing for the old chat", async () => {
    await mounted("a");
    press(byId("subagent-stop-a"));
    env.state = { ...env.state, ui: { thread: "t1" } };
    render();
    of("subagentsInterrupt")[0]!.resolve({ found: true });
    await flush();
    expect(byId("subagents-notice")).toBeUndefined();
    expect(of("subagentsList").map((c) => c.args)).toEqual([["kami", undefined], ["kami", "t1"]]);
  });
});

describe("reconnect", () => {
  it("a drop during a refresh ends the spinner, and the next connection reads the list again by itself", async () => {
    await mounted("a");
    press(refresh());
    env.connection = null;
    render();
    of("subagentsList")[1]!.reject(LOST);
    await flush();
    expect(spinning()).toBe(false);
    expect(alertText()).toContain("bridge connection lost");
    env.connection = 2;
    render();
    expect(of("subagentsList")).toHaveLength(3);
    of("subagentsList")[2]!.resolve(list("a"));
    await flush();
    expect(alertText()).toBe("");
    expect(shown()).toEqual(["subagent-a"]);
  });

  it("the new connection's read ends a refresh left over from the old one, whose late reply is dropped", async () => {
    await mounted("a");
    press(refresh());
    env.connection = 2;
    render();
    expect(spinning()).toBe(true);
    const [, old, fresh] = of("subagentsList");
    fresh!.resolve(list("b"));
    await flush();
    expect(spinning()).toBe(false);
    old!.resolve(list("a"));
    await flush();
    expect(shown()).toEqual(["subagent-b"]);
  });

  it("does not poll while the link is down, then reads the list and the open tail again", async () => {
    await mounted("a");
    press(tailButton("a"));
    env.connection = null;
    render();
    of("subagentsTail")[0]!.reject(LOST);
    await tick(9000);
    expect(of("subagentsList")).toHaveLength(1);
    expect(shown()).toEqual(["subagent-a"]);
    expect(tailText()).toContain("bridge connection lost");
    env.connection = 2;
    render();
    of("subagentsList")[1]!.resolve(list("a"));
    of("subagentsTail")[1]!.resolve({ available: true, text: "log of a" });
    await flush();
    expect(tailText()).toBe("log of a");
    await tick(3000);
    expect(of("subagentsList")).toHaveLength(3);
  });
});

describe("chat changes", () => {
  const changes: [string, () => void][] = [
    ["another bot", () => (bot = testBot({ name: "friren", display_name: "friren", is_default: false }))],
    ["a thread", () => (env.state = { ...env.state, ui: { thread: "t1" } })],
    ["a reset", () => (env.state = { ...env.state, chats: { kami: { sessionId: "s-kami", resetSeq: 1 } } })],
    ["a new session under the same chat", () => (env.state = { ...env.state, chats: { kami: { sessionId: "s-2", resetSeq: 0 } } })],
  ];

  it.each(changes)("%s drops the list and tail replies of the chat before it", async (_label, change) => {
    await mounted("a");
    press(tailButton("a"));
    press(refresh());
    change();
    render();
    const [, before, after] = of("subagentsList");
    before!.resolve(list("a"));
    of("subagentsTail")[0]!.resolve({ available: true, text: "log of a" });
    await flush();
    expect(spinning()).toBe(true);
    after!.resolve(list("a"));
    await flush();
    expect(spinning()).toBe(false);
    expect(byId("subagent-tail-view")).toBeUndefined();
  });

  it("a reset of the open thread counts, a reset of another chat does not", async () => {
    env.state = { ui: { thread: "t1" }, chats: { [folderKey("kami", "t1")]: { sessionId: "r1", resetSeq: 0 } } };
    await mounted("a");
    env.state = { ...env.state, chats: { ...env.state.chats, kami: { sessionId: "s-kami", resetSeq: 5 } } };
    render();
    expect(of("subagentsList")).toHaveLength(1);
    env.state = { ...env.state, chats: { ...env.state.chats, [folderKey("kami", "t1")]: { sessionId: "r1", resetSeq: 1 } } };
    render();
    expect(of("subagentsList")).toHaveLength(2);
  });

  it("a reconnect that also changes the chat keeps only the new chat's read", async () => {
    await mounted("a");
    press(tailButton("a"));
    env.connection = 2;
    env.state = { ...env.state, ui: { thread: "t1" } };
    render();
    of("subagentsTail").forEach((c) => c.resolve({ available: true, text: "log of a" }));
    of("subagentsList").at(-1)!.resolve(list("b"));
    await flush();
    expect(spinning()).toBe(false);
    expect(shown()).toEqual(["subagent-b"]);
    press(tailButton("b"));
    expect(tailText()).toBe("…");
  });
});

it("after unmount nothing polls and late replies write nothing", async () => {
  await mounted("a");
  press(tailButton("a"));
  press(byId("subagent-stop-a"));
  press(refresh());
  unmount();
  const sent = calls.length;
  of("subagentsList")[1]!.resolve(list("b"));
  of("subagentsTail")[0]!.resolve({ available: true, text: "log of a" });
  of("subagentsInterrupt")[0]!.resolve({ found: true });
  await vi.advanceTimersByTimeAsync(9000);
  expect(calls).toHaveLength(sent);
  expect(env.lateWrites).toBe(0);
});

it("a poll that overlaps a pause click does not undo the pause", async () => {
  await mounted("a");
  await tick(2900);
  press(byId("delegation-pause-btn"));
  await tick(100);
  expect(of("subagentsList")).toHaveLength(2);
  of("delegationPause")[0]!.resolve({ supported: true, paused: true });
  await flush();
  expect(words(byId("delegation-bar"))).toContain("paused");
  of("subagentsList")[1]!.resolve(list("a"));
  await flush();
  expect(words(byId("delegation-bar"))).toContain("paused");
});
