import { afterEach, describe, expect, it } from "vitest";
import {
  DEFAULT_LAYOUT,
  MAX_QUICK_LINKS,
  SIDEBAR_MAX,
  SIDEBAR_MIN,
  defaultLayoutConfig,
  ensureLayoutStarted,
  getLayoutSnapshot,
  isValidAccent,
  isValidQuickLinkUrl,
  normalizeLayoutConfig,
  resetLayout,
  resetLayoutStoreForTest,
  writeLayout,
  writeLayoutGuide,
  type LayoutState,
} from "./layoutConfig";

describe("layoutConfig validator & normalizer", () => {
  afterEach(() => resetLayoutStoreForTest());

  it("accepts only bounded lead preferences and rejects paths", () => {
    const check = (lead: unknown) => normalizeLayoutConfig({ view: "lead", lead });
    expect(check({ pinnedBot: "desk:coder" }).error).toBeNull();
    expect(check({}).config.lead).toMatchObject({ openTarget: "peek", peekWidth: 400, quietThreadToasts: true });
    for (const lead of [{ pinnedBot: "../hidden" }, { peekWidth: 641 }, { peekWidth: 320.5 }, { openTarget: "new" },
      { untrackedSpaces: ["/repo"] }, { untrackedBots: Array(65).fill("bot") }, { quietThreadToasts: 1 }, { extra: 1 }]) {
      expect(check(lead).error).not.toBeNull();
    }
  });

  it("normalizes empty object to clean defaults", () => {
    const res = normalizeLayoutConfig({});
    expect(res.error).toBeNull();
    expect(res.config).toEqual(DEFAULT_LAYOUT);
    expect(res.config.version).toBe(1);
    expect(res.config.view).toBe("default");
    expect(res.config.topBar.enabled).toBe(false);
    expect(res.config.topBar.showWorkingCount).toBe(true);
    expect(res.config.topBar.showCpu).toBe(true);
    expect(res.config.topBar.showDisk).toBe(true);
    expect(res.config.kanban.columns).toEqual(["working", "needs_you", "done"]);
  });

  it("accepts full kanban + topBar + sidebar + accent config", () => {
    const res = normalizeLayoutConfig({
      version: 1,
      view: "kanban",
      topBar: {
        enabled: true,
        showWorkingCount: true,
        showCpu: false,
        showDisk: true,
        title: "  Live   Ops \n",
        quickLinks: [
          { label: "GitHub", url: "https://github.com/rlaope/oh-my-hermes" },
          { label: "Local", url: "http://127.0.0.1:5173" },
          { label: "Settings", url: "omher://settings" },
        ],
      },
      sidebar: { hidden: false, compact: true, width: 260 },
      kanban: { columns: ["needs_you", "working", "needs_you"] },
      accent: "#3a7fe0",
    });
    expect(res.error).toBeNull();
    expect(res.config.view).toBe("kanban");
    expect(res.config.topBar.title).toBe("Live Ops");
    expect(res.config.topBar.showCpu).toBe(false);
    expect(res.config.topBar.quickLinks).toHaveLength(3);
    expect(res.config.sidebar).toEqual({ hidden: false, compact: true, width: 260, mode: "classic", rail: false });
    expect(res.config.kanban.columns).toEqual(["needs_you", "working"]);
    expect(res.config.accent).toBe("#3a7fe0");
  });

  it("clamps sidebar width to 180..480", () => {
    expect(normalizeLayoutConfig({ version: 1, sidebar: { width: 80 } }).config.sidebar.width).toBe(SIDEBAR_MIN);
    expect(normalizeLayoutConfig({ version: 1, sidebar: { width: 999 } }).config.sidebar.width).toBe(SIDEBAR_MAX);
    expect(normalizeLayoutConfig({ version: 1, sidebar: { width: 248.4 } }).config.sidebar.width).toBe(248);
  });

  it("clamps zoom to 0.75..1.25 and rejects non-numeric values", () => {
    expect(normalizeLayoutConfig({ version: 1, zoom: 0.2 }).config.zoom).toBe(0.75);
    expect(normalizeLayoutConfig({ version: 1, zoom: 2.4 }).config.zoom).toBe(1.25);
    expect(normalizeLayoutConfig({ version: 1, zoom: 0.854 }).config.zoom).toBe(0.85);
    expect(normalizeLayoutConfig({ version: 1 }).config.zoom).toBeUndefined();
    const bad = normalizeLayoutConfig({ version: 1, zoom: "85%" });
    expect(bad.error).toContain("zoom");
  });

  it("validates sidebar.mode and sidebar.rail with backward-compatible defaults", () => {
    // Existing payloads omitting mode/rail default cleanly to classic + rail: false
    const legacy = normalizeLayoutConfig({ version: 1, sidebar: { hidden: false, compact: false } });
    expect(legacy.error).toBeNull();
    expect(legacy.config.sidebar.mode).toBe("classic");
    expect(legacy.config.sidebar.rail).toBe(false);

    // Explicit spaces-agents + rail: true
    const spaces = normalizeLayoutConfig({ version: 1, sidebar: { mode: "spaces-agents", rail: true } });
    expect(spaces.error).toBeNull();
    expect(spaces.config.sidebar.mode).toBe("spaces-agents");
    expect(spaces.config.sidebar.rail).toBe(true);

    // Explicit classic
    const classic = normalizeLayoutConfig({ version: 1, sidebar: { mode: "classic", rail: false } });
    expect(classic.error).toBeNull();
    expect(classic.config.sidebar.mode).toBe("classic");
    expect(classic.config.sidebar.rail).toBe(false);

    // Invalid sidebar.mode rejected cleanly with safe fallback
    for (const bad of ["unknown", "", "spaces_agents", 123, null]) {
      const res = normalizeLayoutConfig({ version: 1, sidebar: { mode: bad } });
      expect(res.error, String(bad)).toContain("invalid sidebar.mode");
      expect(res.config).toEqual(DEFAULT_LAYOUT);
    }
  });

  it("rejects invalid quickLink URLs and allows http/https/omher only", () => {
    for (const bad of [
      "javascript:alert(1)",
      "file:///etc/passwd",
      "ftp://example.com/a",
      "data:text/html,hi",
      "https://user:pass@evil.example/",
      "https://example.com/a b",
      "https://",
      "omher://",
      "omher://../secret",
    ]) {
      expect(isValidQuickLinkUrl(bad), bad).toBe(false);
      const res = normalizeLayoutConfig({
        version: 1,
        topBar: { enabled: true, quickLinks: [{ label: "Bad", url: bad }] },
      });
      expect(res.error, bad).toContain("invalid quickLink url");
      expect(res.config).toEqual(DEFAULT_LAYOUT);
    }

    for (const good of ["http://localhost:3000", "https://github.com/org/repo", "omher://terminal/abcdefgh23", "omher://settings"]) {
      expect(isValidQuickLinkUrl(good), good).toBe(true);
    }
  });

  it("enforces max quickLinks cap", () => {
    const tooMany = Array.from({ length: MAX_QUICK_LINKS + 1 }, (_, i) => ({
      label: `Link ${i}`,
      url: "https://example.com",
    }));
    const res = normalizeLayoutConfig({ version: 1, topBar: { enabled: true, quickLinks: tooMany } });
    expect(res.error).toContain("too many quickLinks");
  });

  it("validates 6-digit hex accents and falls back safely on bad values", () => {
    expect(isValidAccent("#aAbB09")).toBe(true);
    for (const bad of ["#fff", "ff00aa", "#12345g", "red", "#1234567"]) {
      expect(isValidAccent(bad), bad).toBe(false);
      const res = normalizeLayoutConfig({ version: 1, accent: bad });
      expect(res.error, bad).toContain("invalid accent");
      expect(res.config).toEqual(DEFAULT_LAYOUT);
    }
    expect(normalizeLayoutConfig({ version: 1, accent: "  " }).config.accent).toBeUndefined();
  });

  it("falls back safely on unsupported version, bad view, or non-object input", () => {
    expect(normalizeLayoutConfig(null).error).toBeTruthy();
    expect(normalizeLayoutConfig("oops").error).toBeTruthy();
    expect(normalizeLayoutConfig({ version: 2 }).error).toContain("unsupported layout version");
    expect(normalizeLayoutConfig({ version: 1, view: "unknown" }).error).toContain("invalid view");
    expect(normalizeLayoutConfig({ version: 1, kanban: { columns: ["nope"] } }).error).toContain("invalid kanban column");
  });

  it("keeps fallback settings read-only until an explicit reset", async () => {
    ensureLayoutStarted({
      read: async () => ({ config: defaultLayoutConfig(), custom: true, path: "layout.json", error: "invalid accent" }),
      listen: async () => {},
    });
    await Promise.resolve();
    const fallback = getLayoutSnapshot();
    expect(fallback.error).toBe("invalid accent");
    expect(await writeLayout({ ...fallback.config, view: "kanban" })).toBe(fallback);
    expect(getLayoutSnapshot()).toBe(fallback);
    await resetLayout();
    expect((await writeLayout({ ...fallback.config, view: "kanban" })).config.view).toBe("kanban");
  });

  it("gracefully writes, resets, and writes guide in plain browser mode", async () => {
    const custom = defaultLayoutConfig();
    custom.view = "kanban";
    custom.topBar.enabled = true;
    const saved = await writeLayout(custom);
    expect(saved.custom).toBe(true);
    expect(saved.config.view).toBe("kanban");
    expect(saved.config.topBar.enabled).toBe(true);

    const guidePath = await writeLayoutGuide();
    expect(guidePath).toContain("LAYOUT_AGENTS.md");

    const reset = await resetLayout();
    expect(reset.custom).toBe(false);
    expect(reset.config).toEqual(DEFAULT_LAYOUT);
  });

  it("ignores a stale initial layout_read that resolves after a newer omher-layout-changed event", async () => {
    let resolveRead!: (v: LayoutState) => void;
    let onEvent: ((payload: LayoutState) => void) | null = null;

    ensureLayoutStarted({
      read: () =>
        new Promise<LayoutState>((res) => {
          resolveRead = res;
        }),
      listen: async (cb) => {
        onEvent = cb;
      },
    });
    expect(onEvent).not.toBeNull();

    const newer = defaultLayoutConfig();
    newer.view = "focus-terminals";
    newer.accent = "#222222";
    onEvent!({ config: newer, custom: true, path: "~/.omher/layout.json", error: null });
    expect(getLayoutSnapshot().config.view).toBe("focus-terminals");
    expect(getLayoutSnapshot().config.accent).toBe("#222222");

    // Now the slower initial layout_read resolves with stale data — must be ignored!
    const stale = defaultLayoutConfig();
    stale.view = "kanban";
    stale.accent = "#111111";
    resolveRead({ config: stale, custom: true, path: "~/.omher/layout.json", error: null });
    await Promise.resolve();
    await Promise.resolve();

    expect(getLayoutSnapshot().config.view).toBe("focus-terminals");
    expect(getLayoutSnapshot().config.accent).toBe("#222222");
  });
});
