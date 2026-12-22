import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Automation, Bot } from "../lib/protocol";
import { initialState, type AppState, type Chat } from "../state/store";
import { setLang, t } from "../i18n";
import type { HomeRow } from "./homeRows";

const mockStore = vi.hoisted(() => ({
  state: null as unknown as AppState,
  planBotCalls: [] as string[][],
}));

vi.mock("../state/store", async (orig) => {
  const real = await orig<typeof import("../state/store")>();
  const get = () => ({
    ...mockStore.state,
    actions: {
      usage: async () => ({ providers: [] }),
      runsList: async () => ({ runs: [] }),
      selectBot: async () => {},
      openThread: async () => {},
      jumpToAsk: async () => {},
      openSession: () => {},
      openRun: () => {},
      openAutomations: () => {},
      openSettings: () => {},
    },
    selectBot: async () => {},
    openThread: async () => {},
    jumpToAsk: async () => {},
    openSession: () => {},
    openRun: () => {},
    openAutomations: () => {},
    openSettings: () => {},
  });
  return {
    ...real,
    useStore: get,
    getStore: () => ({ ...real.getStore(), getSnapshot: get, actions: get().actions }),
  };
});

vi.mock("./homeFacts", async (orig) => {
  const real = await orig<typeof import("./homeFacts")>();
  return {
    ...real,
    useHomePlans: (bots: readonly Bot[]) => {
      mockStore.planBotCalls.push(bots.map((b) => b.name));
      return real.useHomePlans(bots);
    },
  };
});

const { HomePage, lineOf, timeOf } = await import("./HomePage");

const NOW = 1_800_000_000_000;
const MIN = 60_000;
const row = (p: Partial<HomeRow>): HomeRow => ({ key: "k", kind: "chat", mark: "running", name: "n", line: "", at: null, open: { to: "bot", bot: "b" }, ...p });

afterEach(() => setLang("en"));

describe("a row's time", () => {
  it("a running row says how long it has run, never a clock face", () => {
    expect(timeOf(row({ at: NOW - 14 * MIN - 55_000 }), NOW)).toBe("14m");
    expect(timeOf(row({ at: NOW - (104 * MIN + 5000) }), NOW)).toBe("1h 44m");
    expect(timeOf(row({ at: NOW - 2 * 3600_000 }), NOW)).toBe("2h");
    expect(timeOf(row({ at: NOW - 40_000 }), NOW)).toBe("40s");
    for (const ago of [55_000, 14 * MIN, 104 * MIN]) expect(timeOf(row({ at: NOW - ago }), NOW)).not.toMatch(/^\d+:\d\d/);
  });
  it("a failed or finished row says how long ago", () => {
    expect(timeOf(row({ mark: "failed", at: NOW - 75 * MIN }), NOW)).toBe("1h ago");
    expect(timeOf(row({ mark: "done", at: NOW - 3 * MIN }), NOW)).toBe("3m ago");
    expect(timeOf(row({ mark: "failed", at: NOW - 20_000 }), NOW)).toBe("now");
  });
});

describe("a plan row's line", () => {
  it("names steps, not nodes, and counts one step as one", () => {
    const plan = (mark: HomeRow["mark"], nodes: NonNullable<HomeRow["nodes"]>) => lineOf(row({ kind: "plan", mark, nodes, from: "Kami" }), NOW);
    expect(plan("running", { done: 3, total: 6, failed: 0 })).toBe("Kami · Step 3 of 6");
    expect(plan("failed", { done: 2, total: 6, failed: 1 })).toBe("Kami · 1 step failed");
    expect(plan("failed", { done: 2, total: 6, failed: 2 })).toBe("Kami · 2 steps failed");
    expect(plan("done", { done: 6, total: 6, failed: 0 })).toBe("Kami · All 6 steps done");
    expect(plan("running", { done: 3, total: 6, failed: 0 })).not.toMatch(/node/i);
  });
});

describe("home layout invariants and Korean labels", () => {
  it("keeps running and waiting marks distinct and uses concise Korean labels", () => {
    const css = readFileSync(join(__dirname, "home.css"), "utf-8");
    expect(css).toMatch(/\.hm-r1\s*\{[^}]*flex-wrap:\s*nowrap/);
    expect(css).toMatch(/--hm-run:/);
    setLang("ko");
    expect(t("home.sum.waiting")).toBe("대기");
    expect(t("home.sum.failed")).toBe("실패");
    expect(t("home.sum.running")).toBe("진행");
    expect(t("home.sec.waiting")).toBe("확인 필요");
    expect(lineOf(row({ kind: "plan", mark: "done", nodes: { done: 4, total: 4, failed: 0 }, from: "Kami" }), NOW)).toBe("Kami · 4단계 완료");
  });
});

describe("HomePage roster filtering", () => {
  const mkState = (roster: string[] | null): AppState => {
    const base = initialState();
    return {
      ...base,
      conn: "open",
      bots: [
        { name: "bot-1", display_name: "Bot One", is_default: false, description: "", model: "claude-opus-5-5", provider: "anthropic", status: "online", running: false },
        { name: "hermes", display_name: "Hermes", is_default: false, description: "", model: "gpt-6.1", provider: "openai", status: "online", running: true },
      ],
      chats: {
        hermes: {
          loaded: true,
          loading: false,
          items: [],
          messages: [],
          turn: { startedAt: NOW - MIN, status: "Thinking", steps: [] } as unknown as Chat["turn"],
          lastTurn: null,
          pendingAsks: [],
          queued: [],
          held: [],
          model: "",
          provider: "",
        } as unknown as Chat,
      },
      automations: [
        { id: "r-hidden", bot: "hermes", name: "Secret Cron", enabled: true, paused: false, next_run_at: (NOW + MIN) / 1000, last_run_at: null } as unknown as Automation,
      ],
      ui: {
        ...base.ui,
        lang: "ko",
        pinned: [],
        roster,
      },
    };
  };

  it("excludes hidden bots when roster is loaded", () => {
    setLang("ko");
    mockStore.planBotCalls = [];
    mockStore.state = mkState(["bot-1"]);
    const html = renderToStaticMarkup(createElement(HomePage));
    expect(html).toContain('data-bot="bot-1"');
    expect(html).toContain("1 / 1 온라인");
    expect(html).not.toContain('data-bot="hermes"');
    expect(html).not.toContain("Secret Cron");
    expect(mockStore.planBotCalls).toEqual([["bot-1"]]);
  });

  it("shows all bots when roster is null", () => {
    setLang("ko");
    mockStore.planBotCalls = [];
    mockStore.state = mkState(null);
    const html = renderToStaticMarkup(createElement(HomePage));
    expect(html).toContain('data-bot="bot-1"');
    expect(html).toContain('data-bot="hermes"');
    expect(html).toContain("2 / 2 온라인");
    expect(mockStore.planBotCalls).toEqual([["bot-1", "hermes"]]);
  });
});
