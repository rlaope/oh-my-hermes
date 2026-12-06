import { describe, expect, it } from "vitest";
import type { ApiUsageProvider, UsageProvider } from "../lib/protocol";
import {
  PROVIDER_NAME,
  accountRow,
  activityRows,
  apiProviderRows,
  apiSummary,
  duration,
  formatTokens,
  formatUsd,
  limitName,
  meterDot,
  meterLabel,
  ringLevel,
  stateText,
  topPercent,
  windowRow,
} from "./usageFormat";

const NOW = 1_794_200_000;
const codex: UsageProvider = {
  id: "codex", plan: "pro", state: "near", source_mtime: NOW - 60,
  windows: [
    { label: "5 hours", used_percent: 73, resets_at: NOW + 107 * 60 },
    { label: "Weekly", used_percent: 60, resets_at: NOW + (4 * 24 + 23) * 3600 },
  ],
};
const claude: UsageProvider = { id: "claude", state: "limited", source_mtime: NOW, windows: [{ label: "Weekly", resets_at: NOW + 3600 }] };

describe("usage format", () => {
  it("rings fill to the largest window and change colour at 70 and 90", () => {
    expect(topPercent(codex)).toBe(73);
    expect([ringLevel(0), ringLevel(69.9), ringLevel(70), ringLevel(90), ringLevel(90.5)]).toEqual(["gray", "gray", "amber", "amber", "red"]);
  });

  it("card rows read like the brief: label, %, resets in", () => {
    expect(windowRow(codex, codex.windows[0], NOW)).toEqual(["5-hour limit", "73% used", "Resets in 1h 47m"]);
    expect(windowRow(codex, codex.windows[1], NOW)).toEqual(["Weekly limit", "60% used", "Resets in 4d 23h"]);
    expect([duration(59), duration(600), duration(7200), duration(86400)]).toEqual(["<1m", "10m", "2h", "1d"]);
    expect(["5 hours", "Weekly", "2h", "1 day", "2d"].map(limitName)).toEqual(["5-hour limit", "Weekly limit", "2h", "1-day limit", "2d"]);
    expect(limitName("Weekly (Opus)")).toBe("Weekly Opus limit");
  });

  it("never shows a % the source did not give", () => {
    expect(topPercent(claude)).toBeNull();
    const [, pct, note] = windowRow(claude, claude.windows[0], NOW);
    expect(pct).toBe("");
    expect(note).toMatch(/^Limited until /);
    expect(meterLabel(claude)).toBe("Claude Code usage: Limited");
    const connected: UsageProvider = { id: "grok", state: "connected", source_mtime: null, windows: [] };
    expect(topPercent(connected)).toBeNull();
    expect(meterLabel(connected)).toBe("Grok usage: No usage yet");
    // a dot only for a state worth a glance: none for "no usage yet" or a plain ring
    expect([meterDot(connected), meterDot(claude), meterDot(codex)]).toEqual([null, "limited", null]);
  });

  it("a stale window says it has no recent record, with no number even if one leaked through", () => {
    const stale: UsageProvider = { id: "codex", state: "stale", source_mtime: 1, windows: [{ label: "Weekly", used_percent: 40, resets_at: NOW - 5, stale: true }] };
    expect(topPercent(stale)).toBeNull();
    expect(windowRow(stale, stale.windows[0], NOW)).toEqual(["Weekly limit", "", "No recent record"]);
    expect(meterDot(stale)).toBe("stale");
  });
});

describe("Claude Code's % from omher's own record of what it reported", () => {
  const recorded: UsageProvider = {
    id: "claude", state: "ok", source_mtime: NOW - 30,
    windows: [
      { label: "5 hours", used_percent: 12.4, resets_at: NOW + 107 * 60 },
      { label: "Weekly", used_percent: 6, resets_at: NOW + (4 * 24 + 23) * 3600 },
    ],
  };
  it("rings, card rows and the meter's name read like Codex's", () => {
    expect(topPercent(recorded)).toBe(12.4);
    expect(windowRow(recorded, recorded.windows[0], NOW)).toEqual(["5-hour limit", "12% used", "Resets in 1h 47m"]);
    expect(windowRow(recorded, recorded.windows[1], NOW)).toEqual(["Weekly limit", "6% used", "Resets in 4d 23h"]);
    expect(meterLabel(recorded)).toBe("Claude Code usage: 12%");
    expect(meterDot(recorded)).toBeNull();
  });
  it("before any record, Claude says the reading comes after its next turn in omher; other CLIs keep theirs", () => {
    const empty: UsageProvider = { id: "claude", state: "connected", source_mtime: null, windows: [] };
    expect(stateText(empty)).toBe("Shows after your next Claude turn in omher");
    expect(meterLabel(empty)).toBe("Claude Code usage: Shows after your next Claude turn in omher");
    expect(stateText({ ...empty, id: "codex" })).toBe("No usage yet");
  });
});

describe("one line per Claude login", () => {
  const now = new Date(2026, 10, 9, 12, 0, 0).getTime() / 1000;
  const at17 = new Date(2026, 10, 9, 17, 0, 0).getTime() / 1000;
  it("says what that login's own record says, and nothing for a login with no record here", () => {
    expect(accountRow({ email: "o@example.com", label: "", source: "cli", in_cpa: true, state: "limited", resets_at: at17 }, now)).toEqual([
      "o@example.com",
      "Limited until 17:00",
    ]);
    expect(accountRow({ email: "a@example.com", label: "", source: "cpa", in_cpa: false, state: "no_record" }, now)).toEqual([
      "a@example.com",
      "No record",
    ]);
    // a login omher runs: no record yet, until its next turn in omher
    expect(accountRow({ email: "w@example.com", label: "", source: "omher", in_cpa: false, state: "no_record" }, now)).toEqual([
      "w@example.com",
      "Shows after your next Claude turn in omher",
    ]);
    // a login whose own record gave a %: the fullest window's %, and when it resets
    expect(accountRow({ email: "o@example.com", label: "", source: "cli", in_cpa: false, state: "near", used_percent: 81.4, resets_at: at17 }, now)).toEqual([
      "o@example.com",
      "81% used · Resets in 5h",
    ]);
    expect(accountRow({ email: "o@example.com", label: "", source: "cli", in_cpa: false, state: "ok", used_percent: 6 }, now)).toEqual(["o@example.com", "6% used"]);
    expect(accountRow({ email: "w@example.com", label: "Work", source: "omher", in_cpa: false, state: "ok" }, now)).toEqual(["Work", "OK"]);
    expect(accountRow({ email: "", label: "", source: "cpa", in_cpa: false, state: "limited", resets_at: now - 5 }, now)).toEqual([
      "CLIProxyAPI login",
      "Limited",
    ]);
  });
});

describe("Antigravity local activity and API-key usage formatting", () => {
  it("formats Antigravity local 24h/7d tokens and turns with no fabricated percentage ring", () => {
    expect(PROVIDER_NAME.agy).toBe("Antigravity");
    const agy: UsageProvider = {
      id: "agy",
      state: "ok",
      source_mtime: NOW - 30,
      windows: [],
      activity: {
        day: { tokens: 1_200_000, input_tokens: 400_000, output_tokens: 100_000, cache_read_tokens: 700_000, calls: 18 },
        week: { tokens: 8_400_000, input_tokens: 2_400_000, output_tokens: 600_000, cache_read_tokens: 5_400_000, calls: 94 },
        model: "gemini-4-neon-high",
      },
    };
    expect(topPercent(agy)).toBeNull();
    expect(meterDot(agy)).toBeNull();
    expect(meterLabel(agy)).toBe("Antigravity usage: 1.2M tok");
    expect(activityRows(agy.activity!)).toEqual([
      ["Last 24 hours", "1.2M tokens · 18 turns"],
      ["Last 7 days", "8.4M tokens · 94 turns"],
    ]);
    expect([formatTokens(420), formatTokens(1500), formatTokens(12_000_000), formatTokens(6_600_000_000)]).toEqual([
      "420",
      "1.5K",
      "12M",
      "6.6B",
    ]);
  });

  it("formats API-key usage rows honestly: USD spend when recorded, tokens only when unpriced", () => {
    expect([formatUsd(null), formatUsd(0), formatUsd(0.002), formatUsd(12.4)]).toEqual(["", "", "<$0.01", "$12.40"]);
    const api: ApiUsageProvider[] = [
      {
        provider: "og",
        day: { calls: 12, input_tokens: 100_000, output_tokens: 40_000, cache_read_tokens: 0, cost_usd: 1.2 },
        month: { calls: 120, input_tokens: 1_000_000, output_tokens: 400_000, cache_read_tokens: 0, cost_usd: 12.4 },
        models: ["deepseek-v4"],
      },
      {
        provider: "custom",
        day: { calls: 0, input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cost_usd: null },
        month: { calls: 40, input_tokens: 300_000, output_tokens: 50_000, cache_read_tokens: 350_000, cost_usd: null },
        models: ["qwen-max"],
      },
    ];
    expect(apiSummary(api)).toEqual({
      totalUsd: 12.4,
      totalTokens30d: 2_100_000,
      headerTotal: "$12.40 · 30d",
      meterLabel: "API usage: $12.40",
    });
    expect(apiProviderRows(api)).toEqual([
      { provider: "og", name: "OpenGateway", primary: "$12.40 · 1.4M tok", note: "24h: $1.20 · 140K tok", barPct: 100 },
      { provider: "custom", name: "Custom", primary: "700K tok", note: "24h: none", barPct: 50 },
    ]);
    // When no provider recorded USD cost, summary falls back to 30d tokens (never "$0.00")
    expect(apiSummary([api[1]])).toEqual({
      totalUsd: null,
      totalTokens30d: 700_000,
      headerTotal: "700K tok · 30d",
      meterLabel: "API usage: 700K tok",
    });
  });
});
