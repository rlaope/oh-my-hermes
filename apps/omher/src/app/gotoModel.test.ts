import { describe, expect, it } from "vitest";
import { buildGotoItems, filterGotoItems, groupGotoItems, type GotoActionLabels, type GotoBuildInput } from "./gotoModel";

const LABELS: GotoActionLabels = {
  autoSplit: "Auto-split pane",
  equalize: "Equalize panes",
  toggleSidebar: "Toggle sidebar",
  toggleRail: "Toggle space rail",
  modeSpaces: "Sidebar: Spaces",
  modeAgents: "Sidebar: Agents",
  modeClassic: "Sidebar: Classic",
};

const sampleInput = (overrides: Partial<GotoBuildInput> = {}): GotoBuildInput => ({
  asks: [
    { bot: "kami", id: "a2", title: "Approve deploy", subtitle: "kami", ts: 200 },
    { bot: "atlas", id: "a1", title: "Allow bash", subtitle: "atlas", ts: 100 },
  ],
  mru: [
    { kind: "session", session: "s1", cwd: "/work/oh-my-hermes", at: 300 },
    { kind: "bot", bot: "kami", thread: "release", at: 250 },
    { kind: "session", session: "gone-session", cwd: "/work/gone", at: 150 },
  ],
  spaces: [
    { cwd: "/work/oh-my-hermes", displayCwd: "~/work/oh-my-hermes", count: 2, index: 0, busy: true },
    { cwd: "/work/프로젝트", displayCwd: "~/work/프로젝트".normalize("NFD"), count: 1, index: 1 },
  ],
  bots: [
    { name: "kami", displayName: "Kami", online: true, working: true },
    { name: "atlas", displayName: "Atlas", online: false },
  ],
  threads: [],
  sessions: [
    { id: "s1", title: "Claude Code", cwd: "/work/oh-my-hermes", displayCwd: "~/work/oh-my-hermes", agent: "claude", status: "running", busy: true },
    { id: "s2", title: "Shell", cwd: "/work/프로젝트".normalize("NFD"), agent: "shell", status: "running", needs: true },
  ],
  actionLabels: LABELS,
  mac: true,
  ...overrides,
});

describe("buildGotoItems", () => {
  it("ranks sections strictly in order: needs -> recent -> spaces -> agents -> actions", () => {
    const items = buildGotoItems(sampleInput());
    const grouped = groupGotoItems(items);
    expect(grouped.map((g) => g.section)).toEqual(["needs", "recent", "spaces", "agents", "actions"]);

    // Asks sorted oldest first, followed by blocked terminal not already in asks
    expect(grouped[0].items.map((i) => i.id)).toEqual([
      "needs:ask:atlas:a1",
      "needs:ask:kami:a2",
      "needs:session:s2",
    ]);

    // Recent skips closed/stale sessions
    expect(grouped[1].items.map((i) => i.id)).toEqual(["recent:session:s1", "recent:bot:kami:release"]);

    // Spaces carry badges and macOS ⌘⌥1..9 shortcuts
    expect(grouped[2].items[0].shortcut).toBe("⌘⌥1");
    expect(grouped[2].items[0].badge?.initials).toBe("OH");
    expect(grouped[2].items[1].shortcut).toBe("⌘⌥2");

    // Agents section lists bots + AI agent sessions only (bare shells stay in Spaces / Recent / Needs)
    expect(grouped[3].items.map((i) => i.id)).toEqual([
      "agent:bot:kami",
      "agent:bot:atlas",
      "agent:session:s1",
    ]);

    // Actions carry all 7 expected actions
    expect(grouped[4].items.map((i) => i.target)).toEqual([
      { kind: "action", action: "auto-split" },
      { kind: "action", action: "equalize" },
      { kind: "action", action: "toggle-sidebar" },
      { kind: "action", action: "toggle-rail" },
      { kind: "action", action: "mode-spaces" },
      { kind: "action", action: "mode-agents" },
      { kind: "action", action: "mode-classic" },
    ]);
  });

  it("formats non-macOS shortcuts with Ctrl+Alt / Ctrl+Shift", () => {
    const items = buildGotoItems(sampleInput({ mac: false }));
    const space0 = items.find((i) => i.section === "spaces");
    const toggleSide = items.find((i) => i.id === "action:toggle-sidebar");
    const autoSplit = items.find((i) => i.id === "action:auto-split");
    expect(space0?.shortcut).toBe("Ctrl+Alt+1");
    expect(toggleSide?.shortcut).toBe("Ctrl+Shift+B");
    expect(autoSplit?.shortcut).toBe("Ctrl+Shift+\\");
  });
});

describe("filterGotoItems", () => {
  it("matches Korean NFD paths against composed NFC queries", () => {
    const items = buildGotoItems(sampleInput());
    const hits = filterGotoItems(items, "프로젝트");
    expect(hits.some((i) => i.section === "spaces" && i.target.kind === "space" && i.target.index === 1)).toBe(true);
    expect(hits.some((i) => i.section === "needs" && i.id === "needs:session:s2")).toBe(true);
    // Bare shell session stays out of the Agents section
    expect(hits.some((i) => i.section === "agents" && i.id === "agent:session:s2")).toBe(false);
  });

  it("includes shell sessions running a foreground AI agent (isAgent: true) under Agents", () => {
    const items = buildGotoItems(
      sampleInput({
        sessions: [
          { id: "s1", title: "Claude Code", cwd: "/work/oh-my-hermes", agent: "shell", isAgent: true, status: "running" },
          { id: "s2", title: "Terminal", cwd: "/work/oh-my-hermes", agent: "shell", isAgent: false, status: "running" },
        ],
      }),
    );
    const agentIds = items.filter((i) => i.section === "agents").map((i) => i.id);
    expect(agentIds).toContain("agent:session:s1");
    expect(agentIds).not.toContain("agent:session:s2");
  });

  it("supports case-insensitive multi-token queries across title, subtitle and keywords", () => {
    const items = buildGotoItems(sampleInput());
    const hits = filterGotoItems(items, "claude hermes");
    expect(hits.length).toBeGreaterThan(0);
    expect(hits.every((i) => i.target.kind === "session" && i.target.session === "s1")).toBe(true);
  });

  it("finds a recent thread by its title, folder, bot or id once its row is loaded", () => {
    const thread = { bot: "kami", thread: "release", title: "결제 모듈 점검".normalize("NFD"), cwd: "/home/me/pay", displayCwd: "~/pay" };
    const recent = (query: string, threads: GotoBuildInput["threads"]) =>
      filterGotoItems(buildGotoItems(sampleInput({ threads })), query).filter((i) => i.id === "recent:bot:kami:release");
    for (const query of ["결제 모듈 점검", "~/pay", "/home/me/pay", "kami 결제", "release"]) {
      expect(recent(query, [thread]), query).toMatchObject([
        { title: thread.title, subtitle: "Kami · ~/pay", target: { kind: "bot", bot: "kami", thread: "release" } },
      ]);
    }
    // another bot's thread with the same id lends it nothing, and a row not loaded yet is still found by id
    for (const threads of [[], [{ ...thread, bot: "atlas" }]]) {
      expect(recent("결제", threads)).toEqual([]);
      expect(recent("release", threads)).toMatchObject([{ title: "Kami", subtitle: "release" }]);
    }
    expect(recent("release", [{ ...thread, cwd: "", displayCwd: "" }])).toMatchObject([{ subtitle: "Kami" }]);
  });

  it("finds a thread's approval, like its recent row, by its full and its shortened folder", () => {
    const thread = { bot: "kami", thread: "release", title: "결제 모듈 점검", cwd: "/home/me/pay", displayCwd: "~/pay" };
    const ask = { bot: "fold:kami:release", id: "a1", title: thread.title, subtitle: "Kami · ~/pay", ts: 1 };
    const ids = (query: string, cwd?: string) =>
      filterGotoItems(buildGotoItems(sampleInput({ asks: [{ ...ask, cwd }], threads: [thread] })), query).map((i) => i.id);
    for (const query of ["/home/me/pay", "~/pay", "결제 모듈 점검", "kami 결제", "release"]) {
      expect(ids(query, thread.cwd), query).toEqual(["needs:ask:fold:kami:release:a1", "recent:bot:kami:release"]);
    }
    // an approval whose thread is not loaded has no folder to match, and is still found by id
    expect(ids("/home/me/pay")).toEqual(["recent:bot:kami:release"]);
    expect(ids("release")).toContain("needs:ask:fold:kami:release:a1");
  });

  it("names a recent thread with an empty or blank title by its bot", () => {
    for (const title of ["", " \t "]) {
      const items = buildGotoItems(sampleInput({ threads: [{ bot: "kami", thread: "release", title, cwd: "/home/me/pay", displayCwd: "~/pay" }] }));
      expect(items.find((i) => i.id === "recent:bot:kami:release")).toMatchObject({ title: "Kami", subtitle: "Kami · ~/pay" });
    }
  });

  it("returns all items when query is empty or whitespace", () => {
    const items = buildGotoItems(sampleInput());
    expect(filterGotoItems(items, "   ")).toHaveLength(items.length);
  });
});
