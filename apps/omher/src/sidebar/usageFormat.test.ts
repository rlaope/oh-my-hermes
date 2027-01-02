import { describe, expect, it } from "vitest";
import {
  ALL_USAGE_METER_IDS,
  moveMeterOrder,
  readUsagePrefs,
  resetUsagePrefs,
  setMeterVisible,
  writeUsagePrefs,
} from "./usagePrefs";
import type { ApiUsageProvider, UsageProvider } from "../lib/protocol";
import {
  API_METER_ID,
  MAX_INLINE_SLOTS,
  PROVIDER_NAME,
  accountRow,
  activityRows,
  apiProviderRows,
  apiSummary,
  applyUsagePrefs,
  availableUsageSlots,
  duration,
  formatTokens,
  formatUsd,
  limitName,
  meterDot,
  meterLabel,
  overflowDot,
  overflowRow,
  partitionUsageMeters,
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
    expect([formatUsd(null), formatUsd(0), formatUsd(0.002), formatUsd(12.4)]).toEqual(["", "$0.00", "<$0.01", "$12.40"]);
    expect([formatUsd(null, true), formatUsd(0, true), formatUsd(1.25, true)]).toEqual(["", "~$0.00", "~$1.25"]);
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

  it("keeps a recorded zero, an estimate and an unrecorded cost apart in every total and row", () => {
    const provider = (name: string, cost: { cost_usd: number | null; cost_estimated?: boolean }): ApiUsageProvider => {
      const window = { calls: 1, input_tokens: 900, output_tokens: 100, cache_read_tokens: 0, ...cost };
      return { provider: name, day: window, month: window, models: [] };
    };
    const zero = provider("zero", { cost_usd: 0 });
    const estimate = provider("estimate", { cost_usd: 1.25, cost_estimated: true });
    const unrecorded = provider("unrecorded", { cost_usd: null });
    expect(apiProviderRows([unrecorded, zero, estimate]).map((r) => [r.provider, r.primary, r.note])).toEqual([
      ["estimate", "~$1.25 · 1K tok", "24h: ~$1.25 · 1K tok"],
      ["unrecorded", "1K tok", "24h: 1K tok"],
      ["zero", "$0.00 · 1K tok", "24h: $0.00 · 1K tok"],
    ]);
    expect(apiSummary([zero])).toMatchObject({ totalUsd: 0, headerTotal: "$0.00 · 30d", meterLabel: "API usage: $0.00" });
    expect(apiSummary([zero, estimate])).toMatchObject({ totalUsd: 1.25, headerTotal: "~$1.25 · 30d" });
    // unrecorded usage beside a zero is not free, so the total stays in tokens
    expect(apiSummary([zero, unrecorded])).toMatchObject({ totalUsd: null, headerTotal: "2K tok · 30d" });
    expect(apiSummary([])).toMatchObject({ totalUsd: null });
    // bars compare cost when there is some, else tokens
    expect(apiProviderRows([zero, estimate]).map((r) => r.barPct)).toEqual([100, 0]);
    expect(apiProviderRows([zero]).map((r) => r.barPct)).toEqual([100]);
  });
});

describe("multi-provider overflow budgeting and +N prioritization", () => {
  const grok: UsageProvider = { id: "grok", state: "connected", source_mtime: null, windows: [] };
  const agy: UsageProvider = {
    id: "agy",
    state: "ok",
    source_mtime: NOW - 10,
    windows: [],
    activity: {
      day: { tokens: 286_000_000, input_tokens: 100_000_000, output_tokens: 6_000_000, cache_read_tokens: 180_000_000, calls: 120 },
      week: { tokens: 750_000_000, input_tokens: 250_000_000, output_tokens: 20_000_000, cache_read_tokens: 480_000_000, calls: 410 },
      model: "gemini-4-neon-high",
    },
  };
  const api: ApiUsageProvider[] = [
    {
      provider: "og",
      day: { calls: 12, input_tokens: 100_000, output_tokens: 40_000, cache_read_tokens: 0, cost_usd: 1.2 },
      month: { calls: 120, input_tokens: 1_000_000, output_tokens: 400_000, cache_read_tokens: 0, cost_usd: 12.4 },
      models: ["deepseek-v4"],
    },
  ];

  it("computes footer slot budget from available row width and caps at MAX_INLINE_SLOTS", () => {
    expect(availableUsageSlots(232, 130, 4)).toBe(3); // default 248px sidebar
    expect(availableUsageSlots(204, 130, 4)).toBe(2); // narrow 220px sidebar
    expect(availableUsageSlots(160, 130, 4)).toBe(1); // ultra-narrow sidebar
    expect(availableUsageSlots(380, 130, 4)).toBe(MAX_INLINE_SLOTS); // wide sidebar stays calm
    expect(availableUsageSlots(0, 0, 0)).toBe(MAX_INLINE_SLOTS); // jsdom / unmeasured fallback
    expect(availableUsageSlots(232, Number.NaN, Number.NaN)).toBe(MAX_INLINE_SLOTS); // non-finite guard
  });

  it("keeps up to 3 meters inline in original order without an overflow pill", () => {
    const { inline, overflow } = partitionUsageMeters([codex, claude, grok], [], 3);
    expect(inline.map((m) => m.id)).toEqual(["codex", "claude", "grok"]);
    expect(overflow).toEqual([]);
  });

  it("collapses 5+ meters to top 2 highest-signal inline marks (stable order) plus sorted overflow", () => {
    const { inline, overflow } = partitionUsageMeters([codex, claude, grok, agy], api, 3);
    // codex (near 73%) and claude (limited) stay inline in their original left-to-right order
    expect(inline.map((m) => m.id)).toEqual(["codex", "claude"]);
    // overflow puts active local/API meters ahead of idle connected CLIs
    expect(overflow.map((m) => m.id)).toEqual(["agy", API_METER_ID, "grok"]);
    expect(overflowDot(overflow)).toBeNull();
  });

  it("surfaces urgent status on the +N pill when a limited or near-limit provider overflows", () => {
    const geminiLimited: UsageProvider = { id: "gemini", state: "limited", source_mtime: NOW, windows: [] };
    const { inline, overflow } = partitionUsageMeters([codex, claude, geminiLimited, grok], api, 3);
    expect(inline.map((m) => m.id)).toEqual(["claude", "gemini"]);
    expect(overflow[0].id).toBe("codex");
    expect(overflowDot(overflow)).toBe("near");

    const codexLimited: UsageProvider = { ...codex, state: "limited" };
    const res2 = partitionUsageMeters([codexLimited, claude, geminiLimited, grok], [], 3);
    expect(overflowDot(res2.overflow)).toBe("limited");
  });

  it("shrinks cleanly to 1 inline + overflow on narrow sidebars", () => {
    const { inline, overflow } = partitionUsageMeters([codex, claude, grok], [], 2);
    expect(inline.map((m) => m.id)).toEqual(["claude"]);
    expect(overflow.map((m) => m.id)).toEqual(["codex", "grok"]);
    expect(overflowDot(overflow)).toBe("near");
  });

  it("formats compact summary rows for every meter kind inside the +N card", () => {
    const { overflow } = partitionUsageMeters([codex, claude, grok, agy], api, 3);
    expect(overflow.map(overflowRow)).toEqual([
      { id: "agy", name: "Antigravity", value: "286M tok", sub: "gemini-4-neon-high", tone: "normal", pct: null, level: null },
      { id: API_METER_ID, name: "API usage", value: "$12.40 · 30d", sub: "1 provider", tone: "normal", pct: null, level: null },
      { id: "grok", name: "Grok", value: "No usage yet", sub: "", tone: "muted", pct: null, level: null },
    ]);
    expect(overflowRow({ kind: "provider", id: "codex", provider: codex })).toEqual({
      id: "codex",
      name: "Codex",
      value: "73%",
      sub: "Pro",
      tone: "near",
      pct: 73,
      level: "amber",
    });
    const claudeIdle: UsageProvider = { id: "claude", state: "connected", source_mtime: null, windows: [] };
    expect(overflowRow({ kind: "provider", id: "claude", provider: claudeIdle })).toEqual({
      id: "claude",
      name: "Claude Code",
      value: "No usage yet",
      sub: "Shows after your next Claude turn in omher",
      tone: "muted",
      pct: null,
      level: null,
    });
  });

  it("formats grouped agy windows, ocx account pool states, and hides/reorders meters via prefs", () => {
    expect(limitName("Gemini Models · 5 hours")).toBe("Gemini Models · 5-hour limit");
    expect(limitName("Gemini Models · Weekly")).toBe("Gemini Models · Weekly limit");
    expect(
      accountRow(
        { email: "alice@example.com", label: "alice@example.com", source: "ocx", in_cpa: false, state: "ok", active: true, used_percent: 42, resets_at: NOW + 3600 },
        NOW,
      ),
    ).toEqual(["● alice@example.com", "42% used · Resets in 1h"]);
    expect(
      accountRow({ email: "bob@example.com", label: "bob", source: "ocx", in_cpa: false, state: "paused", paused: true }, NOW),
    ).toEqual(["bob", "Paused"]);
    expect(
      accountRow({ email: "c@example.com", label: "c", source: "ocx", in_cpa: false, state: "reauth", needs_reauth: true }, NOW),
    ).toEqual(["c", "Re-auth needed"]);

    const gemini: UsageProvider = { id: "gemini", state: "connected", source_mtime: null, windows: [] };
    const filtered = applyUsagePrefs([codex, claude, gemini, agy], api, {
      hidden: ["gemini", API_METER_ID],
      order: ["agy", "claude", "codex"],
    });
    expect(filtered.providers.map((p) => p.id)).toEqual(["agy", "claude", "codex"]);
    expect(filtered.apiProviders).toEqual([]);

    // Custom order includes API_METER_ID and is honored across inline + overflow partitioning.
    const custom = partitionUsageMeters([codex, claude, gemini, agy], api, 3, [API_METER_ID, "agy", "codex", "claude", "gemini"]);
    expect(custom.inline.map((m) => m.id)).toEqual([API_METER_ID, "agy"]);
    expect(custom.overflow.map((m) => m.id)).toEqual(["codex", "claude", "gemini"]);

    // `other` is a first-class meter in usagePrefs so Settings can hide and reorder it.
    expect(ALL_USAGE_METER_IDS).toContain("other");
    const other: UsageProvider = {
      id: "other",
      state: "ok",
      source_mtime: NOW,
      windows: [],
      activity: {
        day: { calls: 2, tokens: 12000, input_tokens: 10000, output_tokens: 2000, cache_read_tokens: 0 },
        week: { calls: 2, tokens: 12000, input_tokens: 10000, output_tokens: 2000, cache_read_tokens: 0 },
        model: "grok-4",
      },
    };
    resetUsagePrefs();
    setMeterVisible("other", false);
    expect(readUsagePrefs().hidden).toContain("other");
    setMeterVisible("other", true);
    expect(readUsagePrefs().hidden).not.toContain("other");
    moveMeterOrder("other", -1);
    const moved = readUsagePrefs().order;
    expect(moved).toContain("other");
    expect(moved.indexOf("other")).toBeLessThan(moved.indexOf("grok"));
    writeUsagePrefs({ hidden: ["other"], order: ["other", "codex"], sources: {} });
    expect(readUsagePrefs()).toEqual({ hidden: ["other"], order: ["other", "codex"], sources: {} });
    resetUsagePrefs();

    const hiddenOther = applyUsagePrefs([codex, other], [], { hidden: ["other"], order: [] });
    expect(hiddenOther.providers.map((p) => p.id)).toEqual(["codex"]);
    const orderedOther = applyUsagePrefs([codex, other], [], { hidden: [], order: ["other", "codex"] });
    expect(orderedOther.providers.map((p) => p.id)).toEqual(["other", "codex"]);
  });
});
