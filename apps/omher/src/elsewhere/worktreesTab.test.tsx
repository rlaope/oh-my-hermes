// The Worktrees tab's create and remove (rule 116): which repository folder they hand to the shell, and whose rows they
// touch. The panel and the tab are called as functions over kept hook state, a new `key` starting the tab afresh as React
// does, so the buttons' own handlers run without a webview.
import type { ReactElement, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Bot, Worktree } from "../lib/protocol";

type Hooks = { slots: unknown[]; deps: unknown[][] };
const env = vi.hoisted(() => ({
  hooks: { slots: [], deps: [] } as Hooks,
  at: 0,
  effects: false,
  rows: {} as Record<string, unknown[]>,
  create: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("react", async (load) => {
  const slot = <T,>(init: () => T) => {
    const { hooks } = env; // a late answer writes to the instance that asked, not to the one on screen
    const i = env.at++;
    if (!(i in hooks.slots)) hooks.slots[i] = init();
    return { hooks, i, value: hooks.slots[i] as T };
  };
  return {
    ...(await load<typeof import("react")>()),
    useState: (init: unknown) => {
      const { hooks, i, value } = slot(() => (typeof init === "function" ? init() : init));
      return [value, (next: unknown) => void (hooks.slots[i] = typeof next === "function" ? next(hooks.slots[i]) : next)];
    },
    useRef: (init: unknown) => slot(() => ({ current: init })).value,
    useCallback: (f: unknown) => f,
    useLayoutEffect: () => {},
    useSyncExternalStore: (_: unknown, get: () => unknown) => get(),
    useEffect: (effect: () => void, deps: unknown[] = []) => {
      const { hooks, i } = slot(() => null);
      const last = hooks.deps[i];
      if (!env.effects || (last && deps.every((d, n) => Object.is(d, last[n])))) return;
      hooks.deps[i] = deps;
      effect();
    },
  };
});
vi.mock("./trees", async (load) => ({
  ...(await load<typeof import("./trees")>()),
  loadTrees: async (bot: string) => ({ worktrees: env.rows[bot] ?? [] }),
}));
vi.mock("../state/store", async (load) => ({
  ...(await load<typeof import("../state/store")>()),
  useStore: () => ({ ui: { panelTab: "worktrees", panelMax: false }, setPanelTab: () => {} }),
}));
vi.mock("../app/useLinger", () => ({ useLinger: () => true }));
vi.mock("../needs/NeedsTab", async (load) => ({ ...(await load<typeof import("../needs/NeedsTab")>()), useNeedsCount: () => 0 }));
vi.mock("../app/narrow", async (load) => ({ ...(await load<typeof import("../app/narrow")>()), useNarrow: () => true }));
vi.mock("../app/remote", async (load) => ({ ...(await load<typeof import("../app/remote")>()), useServerMode: () => ({ mode: "local" }) }));
vi.mock("../lib/longPress", async (load) => ({ ...(await load<typeof import("../lib/longPress")>()), useLongPress: () => {} }));
vi.mock("../sessions/sessions", async (load) => ({ ...(await load<typeof import("../sessions/sessions")>()), useSessions: () => ({ list: [], agents: [] }) }));
vi.mock("../sessions/host", async (load) => ({
  ...(await load<typeof import("../sessions/host")>()),
  getHost: () => ({ worktreeCreate: env.create, worktreeRemove: env.remove }),
}));

import { t } from "../i18n";
import DetailsPanel from "./Details.slot";
import { WorktreesTab } from "./PanelTabs";

const row = (path: string, o: Partial<Worktree> = {}): Worktree => ({ path, repo: "app", branch: path.split("/").pop()!, head: "3f2c1a9e0", dirty: 0, last: 1, ...o });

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

let shown = "kami"; // the bot whose panel is open
let panel: Hooks, tab: Hooks;
let key: string | null;
function render(): Node {
  Object.assign(env, { hooks: panel, at: 0, effects: false });
  const [el] = find(DetailsPanel({ bot: { name: shown, display_name: shown } as Bot, open: true, onClose: () => {} }), (x) => x.type === WorktreesTab);
  if (el!.key !== key) tab = { slots: [], deps: [] };
  key = el!.key;
  Object.assign(env, { hooks: tab, at: 0, effects: true });
  return WorktreesTab(el!.props as Parameters<typeof WorktreesTab>[0]) as Node;
}
const all = (id: string, node: ReactNode = render()) => find(node, (el) => el.props["data-testid"] === id);
const settle = async () => {
  for (let i = 0; i < 5; i++) {
    render();
    await new Promise((r) => setTimeout(r));
  }
};
async function open(...rows: Worktree[]) {
  env.rows[shown] = rows;
  await settle();
}
const press = (el: Node | undefined) => (el!.props.onClick as () => void)();
async function removeRow(path: string) {
  for (const button of ["worktree-remove-btn", "worktree-remove-confirm"]) {
    const buttons = all("worktree-actions").find((n) => n.props["data-path"] === path);
    press(all(button, buttons)[0]);
  }
  await settle();
}
async function createRow(branch: string) {
  press(all("worktree-new-toggle")[0]);
  (all("worktree-branch-input")[0]!.props.onChange as (e: unknown) => void)({ target: { value: branch } });
  (all("worktree-create-form")[0]!.props.onSubmit as (e: unknown) => void)({ preventDefault: () => {} });
  await settle();
}
const said = () => all("worktree-feedback")[0]?.props.children;
const paths = () => all("panel-tree").map((n) => n.props["data-path"]);

beforeEach(() => {
  env.rows = {};
  shown = "kami";
  key = null;
  [panel, tab] = [{ slots: [], deps: [] }, { slots: [], deps: [] }];
  env.create.mockReset().mockImplementation(async (_root: string, branch: string, folder: string) => ({ path: `/w/${folder}`, branch, head: "1".repeat(40) }));
  env.remove.mockReset().mockResolvedValue(undefined);
});

describe("the repository folder a worktree action names", () => {
  it("removes a clean linked worktree the bot used last (first in the list)", async () => {
    await open(row("/w/app-fix", { repoRoot: "/w/app" }), row("/w/app", { repoRoot: "/w/app" }));
    await removeRow("/w/app-fix");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/app", "/w/app-fix", true, "app-fix", "3f2c1a9e0");
    expect(said()).toBe(t("wt.removed", { name: "app-fix" }));
  });

  it("names the second repository's own main tree for its worktree", async () => {
    await open(row("/w/app", { repoRoot: "/w/app" }), row("/w/site-fix", { repo: "site", repoRoot: "/w/site" }));
    await removeRow("/w/site-fix");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/site", "/w/site-fix", true, "site-fix", "3f2c1a9e0");
  });

  it("refuses the main tree wherever it is in the list, without asking the shell", async () => {
    await open(row("/w/app-fix", { repoRoot: "/w/app" }), row("/w/app", { repoRoot: "/w/app" }));
    await removeRow("/w/app");
    expect(env.remove).not.toHaveBeenCalled();
    expect(said()).toBe(t("wt.errRoot"));
  });

  it("creates from the tree used last, and the new row keeps the main tree for its removal", async () => {
    await open(row("/w/app-fix", { repoRoot: "/w/app" }));
    await createRow("feat/new");
    // the shell goes from any tree of a repository to its main one (worktrees.rs resolve_main_repo_root)
    expect(env.create).toHaveBeenCalledExactlyOnceWith("/w/app-fix", "feat/new", "feat-new");
    // the bot has not worked in it: the bridge still does not list it, only the tab's own row does
    await removeRow("/w/feat-new");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/app", "/w/feat-new", true, "feat/new", "1".repeat(40));
  });
});

describe("a bare repository, where another linked tree stands in for the main one", () => {
  it("creates from the tree used last, not from the stand-in its removal names", async () => {
    await open(row("/w/a", { repoRoot: "/w/b" }), row("/w/b", { repoRoot: "/w/a" }));
    await createRow("new");
    expect(env.create).toHaveBeenCalledExactlyOnceWith("/w/a", "new", "new"); // the shell branches from this tree's HEAD
    await removeRow("/w/a");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/b", "/w/a", true, "a", "3f2c1a9e0");
    env.remove.mockClear();
    await removeRow("/w/new");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/b", "/w/new", true, "new", "1".repeat(40));
  });
});

describe("a tree created here that the bridge does not list", () => {
  it("keeps its actions when the last listed tree is removed", async () => {
    await open(row("/w/app-fix", { repoRoot: "/w/app" }));
    await createRow("new");
    env.rows.kami = [];
    await removeRow("/w/app-fix");
    env.remove.mockClear();
    env.create.mockClear();
    expect(paths()).toEqual(["/w/new"]);
    expect(all("worktree-open-agent")).toHaveLength(1);
    await createRow("next");
    expect(env.create).toHaveBeenCalledExactlyOnceWith("/w/new", "next", "next");
    await removeRow("/w/new");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/app", "/w/new", true, "new", "1".repeat(40));
  });

  it("stays with its bot: another bot's list shows neither it nor its message, nor an unfinished form", async () => {
    env.rows.mika = [row("/w/site", { repo: "site", repoRoot: "/w/site" })];
    await open(row("/w/app", { repoRoot: "/w/app" }));
    await createRow("new");
    expect(paths()).toEqual(["/w/new", "/w/app"]);
    press(all("worktree-new-toggle")[0]);
    shown = "mika";
    await settle();
    expect(paths()).toEqual(["/w/site"]);
    expect(said()).toBeUndefined();
    expect(all("worktree-create-form")).toHaveLength(0);
  });

  it("stays with its bot when the shell answers after the switch", async () => {
    let answer = (_: { path: string; branch: string; head: string }) => {};
    env.create.mockImplementation(() => new Promise((r) => (answer = r)));
    env.rows.mika = [row("/w/site", { repo: "site", repoRoot: "/w/site" })];
    await open(row("/w/app", { repoRoot: "/w/app" }));
    await createRow("new");
    shown = "mika";
    await settle();
    answer({ path: "/w/new", branch: "new", head: "1".repeat(40) });
    await settle();
    expect(paths()).toEqual(["/w/site"]);
    expect(said()).toBeUndefined();
  });
});

describe("a bridge that names no repository folder", () => {
  it("names another tree of the same repository, which the shell resolves to its main tree", async () => {
    await open(row("/w/app-fix"), row("/w/site", { repo: "site" }), row("/w/app"));
    await removeRow("/w/app-fix");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/app", "/w/app-fix", true, "app-fix", "3f2c1a9e0");
    env.remove.mockClear();
    await removeRow("/w/site");
    expect(env.remove).not.toHaveBeenCalled(); // the only tree known of that repository may be its main one
    expect(said()).toBe(t("wt.errRoot"));
  });

  it("creates from the listed tree, and a new row outlives the removal of that tree", async () => {
    await open(row("/w/app-fix"), row("/w/app"));
    await createRow("new");
    expect(env.create).toHaveBeenCalledExactlyOnceWith("/w/app-fix", "new", "new");
    env.rows.kami = [row("/w/app")];
    await removeRow("/w/app-fix");
    env.remove.mockClear();
    await removeRow("/w/new");
    expect(env.remove).toHaveBeenCalledExactlyOnceWith("/w/app", "/w/new", true, "new", "1".repeat(40));
  });
});
