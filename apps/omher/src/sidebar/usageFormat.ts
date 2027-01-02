// Text and colour rules for the sidebar usage meters. Pure, so vitest pins them: a % appears only when the
// source gave one (Codex's session files; for Claude Code, omher's own record of what the CLI reported in a chat or a
// TERMINALS status line), and a window whose reset time has passed says "stale" instead of a number.
import type { ApiUsageProvider, ApiUsageWindow, UsageAccount, UsageActivity, UsageProvider, UsageWindow } from "../lib/protocol";
import { locale, t } from "../i18n";

export const PROVIDER_NAME: Record<string, string> = {
  codex: "Codex",
  claude: "Claude Code",
  grok: "Grok",
  gemini: "Gemini CLI",
  agy: "Antigravity",
  other: "Other",
};

const API_PROVIDER_BRAND: Record<string, string> = {
  og: "OpenGateway",
  openai: "OpenAI",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
  deepseek: "DeepSeek",
  gemini: "Google",
  google: "Google",
  xai: "xAI",
  grok: "xAI",
  "claude-proxy": "Claude Proxy",
  "openai-codex": "OpenAI Codex",
};

/** The largest percentage the source gave over the provider's live windows, or null when it gave none. */
export function topPercent(p: UsageProvider): number | null {
  const xs = p.windows.filter((w) => !w.stale && typeof w.used_percent === "number").map((w) => w.used_percent!);
  return xs.length ? Math.max(...xs) : null;
}

/** Ring colour: gray under 70 %, amber 70–90 %, red over 90 %. */
export function ringLevel(percent: number): "gray" | "amber" | "red" {
  return percent > 90 ? "red" : percent >= 70 ? "amber" : "gray";
}

/** Semantic gauge level for horizontal usage bars: ok (< 70%), warn (70-89%), high (>= 90%). */
export function barLevel(percent: number): "ok" | "warn" | "high" {
  return percent >= 90 ? "high" : percent >= 70 ? "warn" : "ok";
}

/** Relative timestamp for the last usage check (`checked_at`). */
export function checkedAtText(checkedAt: number | null | undefined, now: number): string {
  if (typeof checkedAt !== "number" || !Number.isFinite(checkedAt) || checkedAt <= 0) return "";
  const age = Math.max(0, Math.floor(now - checkedAt));
  if (age < 60) return t("use.updatedNow");
  return t("use.updatedAgo", { t: duration(age) });
}

/** "1h 47m", "4d 23h", "12m", "<1m". */
export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return h ? t("unit.dh", { d, h }) : t("unit.d", { n: d });
  if (h > 0) return m ? t("unit.hm", { h, m }) : t("unit.h", { n: h });
  return m > 0 ? t("unit.m", { n: m }) : t("unit.lt1m");
}

/** "14:00" today, "Tue 14:00" within a week, else "Nov 18 14:00" (local time). */
export function clock(ts: number, now: number): string {
  const d = new Date(ts * 1000);
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const today = new Date(now * 1000);
  if (d.toDateString() === today.toDateString()) return hm;
  if (ts - now < 6 * 86400) return `${d.toLocaleDateString(locale(), { weekday: "short" })} ${hm}`;
  return `${d.toLocaleDateString(locale(), { month: "short", day: "numeric" })} ${hm}`;
}

/** What a window past its reset time says (no number: the record is old). */
export const stale = () => t("use.stale");
/** What a CLI that is here but has written no usage record says. Claude Code's reading is omher's own record, made
 *  on its next turn in omher (a chat, or a TERMINALS Claude Code's status line), so that is what it says. */
export const noUsage = (id?: string) => (id === "claude" ? t("use.claudeNext") : t("use.none"));

/** A window's name as a limit: "5 hours" -> "5-hour limit", "Weekly" -> "Weekly limit" (Settings › Accounts says the same). */
export function limitName(label: string): string {
  const grouped = /^(.+?)\s*·\s*(.+)$/.exec(label);
  if (grouped) {
    const [, group, sub] = grouped;
    return `${group} · ${limitName(sub!)}`;
  }
  if (label === "Weekly") return t("acc.limitWeekly");
  if (label === "5h") return t("acc.limit5h");
  if (label === "Other 5h") return t("use.other5h");
  if (label === "Other Weekly") return t("use.otherWeekly");
  // a model's own weekly window, as the bridge labels it ("Weekly (Opus)")
  const model = /^Weekly \((.+)\)$/.exec(label);
  if (model) return t("acc.limitWeeklyOf", { model: model[1] });
  const m = /^(\d+) (hour|day)s?$/.exec(label);
  return m ? t(m[2] === "hour" ? "acc.limitHours" : "acc.limitDays", { n: m[1] }) : label;
}

/** One card row: [limit name, "73% used" ("" when the source gave none), note]. */
export function windowRow(p: UsageProvider, w: UsageWindow, now: number): [string, string, string] {
  const name = limitName(w.label);
  const pct = !w.stale && typeof w.used_percent === "number" ? t("acc.pctUsed", { n: Math.round(w.used_percent) }) : "";
  if (w.stale) return [name, pct, stale()];
  if ((w.model ? w.limited === true : p.state === "limited") && pct === "" && typeof w.resets_at === "number") return [name, pct, t("acc.limitedUntil", { when: clock(w.resets_at, now) })];
  if (typeof w.resets_at === "number") return [name, pct, t("use.resetsIn", { t: duration(w.resets_at - now) })];
  return [name, pct, ""];
}

/** Why a read shows its last good windows, or "" when nothing went wrong. */
export function problemText(problem?: string): string {
  if (!problem) return "";
  switch (problem) {
    case "token_expired":
      return t("use.problem.tokenExpired");
    case "auth_failed":
      return t("use.problem.authFailed");
    case "rate_limited":
      return t("use.problem.rateLimited");
    case "missing_token":
      return t("use.problem.missingToken");
    case "bad_token":
      return t("use.problem.badToken");
    case "bad_answer":
      return t("use.problem.badAnswer");
    case "fetch_failed":
      return t("use.problem.fetchFailed");
    default:
      return t("use.problem.generic");
  }
}

/** The card's one-line state when there is no window to show (or for the header). */
export function stateText(p: UsageProvider): string {
  switch (p.state) {
    case "limited":
      return t("acc.limited");
    case "near":
      return t("use.near");
    case "stale":
      return stale();
    case "connected":
      return noUsage(p.id);
    default:
      return t("use.ok");
  }
}

export function planText(plan?: string): string {
  return plan ? plan.charAt(0).toUpperCase() + plan.slice(1) : "";
}

/** The small dot on a meter: only for a state worth a glance (limited, near, stale). A ring carries the rest. */
export function meterDot(p: UsageProvider): "limited" | "near" | "stale" | null {
  if (p.state === "limited") return "limited";
  if (topPercent(p) !== null) return null;
  return p.state === "near" || p.state === "stale" ? p.state : null;
}

/** Accessible name for a meter button: provider, then the % or the state (or local token activity). */
export function meterLabel(p: UsageProvider): string {
  const pct = topPercent(p);
  if (pct !== null) return t("use.meter", { name: PROVIDER_NAME[p.id] ?? p.id, value: `${Math.round(pct)}%` });
  if (p.activity && p.activity.week.tokens > 0) {
    const tok = p.activity.day.tokens > 0 ? p.activity.day.tokens : p.activity.week.tokens;
    return t("use.meter", { name: PROVIDER_NAME[p.id] ?? p.id, value: t("use.tokShort", { tokens: formatTokens(tok) }) });
  }
  return t("use.meter", { name: PROVIDER_NAME[p.id] ?? p.id, value: stateText(p) });
}

/** Compact token count: 420 -> "420", 1_500 -> "1.5K", 1_200_000 -> "1.2M", 6_600_000_000 -> "6.6B". */
export function formatTokens(n: number): string {
  const v = Number.isFinite(n) ? Math.max(0, n) : 0;
  const trim = (x: number, unit: string) => `${x.toFixed(x >= 10 ? 0 : 1).replace(/\.0$/, "")}${unit}`;
  if (v >= 1_000_000_000) return trim(v / 1_000_000_000, "B");
  if (v >= 1_000_000) return trim(v / 1_000_000, "M");
  if (v >= 1_000) return trim(v / 1_000, "K");
  return String(Math.round(v));
}

/** Recorded USD spend: "$0.00" for a recorded zero, "~$1.25" when an estimate is part of it, "" when none was recorded. */
export function formatUsd(usd: number | null | undefined, estimated = false): string {
  if (typeof usd !== "number" || !Number.isFinite(usd) || usd < 0) return "";
  const text = usd > 0 && usd < 0.01 ? "<$0.01" : `$${usd.toFixed(2)}`;
  return estimated ? `~${text}` : text;
}

/** Local activity rows for a CLI without percentage quota (Antigravity): 24h and 7d tokens + turns. */
export function activityRows(a: UsageActivity): [string, string][] {
  return [
    [t("use.last24h"), t("use.tokensTurns", { tokens: formatTokens(a.day.tokens), calls: a.day.calls })],
    [t("use.last7d"), t("use.tokensTurns", { tokens: formatTokens(a.week.tokens), calls: a.week.calls })],
  ];
}

export function apiWindowTokens(w: ApiUsageWindow): number {
  return Math.max(0, w.input_tokens || 0) + Math.max(0, w.output_tokens || 0) + Math.max(0, w.cache_read_tokens || 0);
}

export function apiProviderName(slug: string): string {
  const key = slug.trim().toLowerCase();
  if (key === "custom") return t("use.apiCustom");
  return API_PROVIDER_BRAND[key] ?? slug;
}

/** Header and button summary across all API-key providers over the last 30 days. */
export function apiSummary(providers: readonly ApiUsageProvider[]): {
  totalUsd: number | null;
  totalTokens30d: number;
  headerTotal: string;
  meterLabel: string;
} {
  const usd = providers.reduce((sum, p) => sum + (p.month.cost_usd ?? 0), 0);
  const tokens = providers.reduce((sum, p) => sum + apiWindowTokens(p.month), 0);
  // A zero total needs every provider's cost on record: one with none is not free.
  const hasUsd = usd > 0 || (providers.length > 0 && providers.every((p) => p.month.cost_usd != null));
  const value = hasUsd
    ? formatUsd(usd, providers.some((p) => p.month.cost_estimated))
    : t("use.tokShort", { tokens: formatTokens(tokens) });
  return {
    totalUsd: hasUsd ? usd : null,
    totalTokens30d: tokens,
    headerTotal: t("use.api30dTotal", { value }),
    meterLabel: t("use.apiMeter", { value }),
  };
}

/** Per-provider rows for the API usage card, sorted by 30d cost then 30d tokens descending, with a proportional bar. */
export function apiProviderRows(providers: readonly ApiUsageProvider[]): {
  provider: string;
  name: string;
  primary: string;
  note: string;
  barPct: number;
}[] {
  const sorted = [...providers].sort((a, b) => {
    const ca = a.month.cost_usd ?? 0;
    const cb = b.month.cost_usd ?? 0;
    if (cb !== ca) return cb - ca;
    const ta = apiWindowTokens(a.month);
    const tb = apiWindowTokens(b.month);
    if (tb !== ta) return tb - ta;
    return a.provider.localeCompare(b.provider);
  });
  // sorted by cost, so the first row is the dearest: with every cost zero the bars compare tokens
  const allPriced = (sorted[0]?.month.cost_usd ?? 0) > 0 && sorted.every((p) => p.month.cost_usd != null);
  const weightOf = (p: ApiUsageProvider) => (allPriced ? p.month.cost_usd! : apiWindowTokens(p.month));
  const maxW = sorted.reduce((m, p) => Math.max(m, weightOf(p)), 0);
  return sorted.map((p) => {
    const monthTok = apiWindowTokens(p.month);
    const dayTok = apiWindowTokens(p.day);
    const monthUsd = formatUsd(p.month.cost_usd, p.month.cost_estimated);
    const dayUsd = formatUsd(p.day.cost_usd, p.day.cost_estimated);
    const monthTokText = t("use.tokShort", { tokens: formatTokens(monthTok) });
    const primary = monthUsd ? `${monthUsd} · ${monthTokText}` : monthTokText;
    const dayVal =
      dayTok > 0 || dayUsd
        ? dayUsd
          ? `${dayUsd} · ${t("use.tokShort", { tokens: formatTokens(dayTok) })}`
          : t("use.tokShort", { tokens: formatTokens(dayTok) })
        : t("use.apiNone24h");
    const w = weightOf(p);
    const barPct = maxW > 0 && w > 0 ? Math.max(4, Math.min(100, Math.round((w / maxW) * 100))) : 0;
    return {
      provider: p.provider,
      name: apiProviderName(p.provider),
      primary,
      note: t("use.apiDayNote", { value: dayVal }),
      barPct,
    };
  });
}

/** One login under the Claude card: [who, what its own record says]. The email (or the person's name for it), then
 *  "Limited until 17:00" / "6% used · Resets in 4d 23h" / "OK" / "No recent record" from that login's own record,
 *  "Shows after your next Claude turn in omher" before it has one, or "No record" when nothing on this computer can
 *  record it (a CLIProxyAPI login). Never a number the record did not give. */
export function accountRow(a: UsageAccount, now: number): [string, string] {
  const baseWho = a.label || a.email || (a.source === "cpa" ? t("use.cpaLogin") : a.source === "ocx" ? t("use.ocxAccount") : t("acc.thisComputer"));
  const who = a.active ? `● ${baseWho}` : baseWho;
  if (a.state === "reauth" || a.needs_reauth) return [who, t("use.reauth")];
  if (a.state === "paused" || a.paused) return [who, t("use.paused")];
  if (a.state === "no_record") return [who, a.source === "cpa" || a.source === "ocx" ? t("use.noRecord") : noUsage("claude")];
  if (a.state === "limited") return [who, typeof a.resets_at === "number" && a.resets_at > now ? t("acc.limitedUntil", { when: clock(a.resets_at, now) }) : t("acc.limited")];
  if (a.state === "connected") return [who, noUsage("claude")];
  if (typeof a.used_percent === "number" && a.state !== "stale") {
    const pct = t("acc.pctUsed", { n: Math.round(a.used_percent) });
    return [who, typeof a.resets_at === "number" && a.resets_at > now ? `${pct} · ${t("use.resetsIn", { t: duration(a.resets_at - now) })}` : pct];
  }
  return [who, stateText({ id: "claude", windows: [], state: a.state, source_mtime: null })];
}

export const API_METER_ID = "__api__";
export const MORE_METER_ID = "__more__";
/** Keep the footer bar calm: at most three marks total (inline meters plus optional +N overflow pill). */
export const MAX_INLINE_SLOTS = 3;

const MARK_WIDTH = 26;
const MARK_GAP = 4;
const NAV_BREATHING_GAP = 8;

export type UsageMeter =
  | { kind: "provider"; id: string; provider: UsageProvider }
  | { kind: "api"; id: typeof API_METER_ID; providers: ApiUsageProvider[] };

export interface OverflowRowData {
  id: string;
  name: string;
  value: string;
  sub: string;
  tone: "normal" | "muted" | "near" | "limited";
  pct: number | null;
  level: "gray" | "amber" | "red" | null;
}

/** How many 26px usage marks fit cleanly in `.foot-row` without crowding the nav icons or overflowing the sidebar. */
export function availableUsageSlots(rowClientWidth: number, navRightEdge: number, padRight: number): number {
  if (!Number.isFinite(rowClientWidth) || rowClientWidth <= 0) return MAX_INLINE_SLOTS;
  const safeNav = Number.isFinite(navRightEdge) ? Math.max(0, navRightEdge) : 0;
  const safePad = Number.isFinite(padRight) ? Math.max(0, padRight) : 0;
  const available = rowClientWidth - safePad - safeNav - NAV_BREATHING_GAP;
  const raw = Math.floor((available + MARK_GAP) / (MARK_WIDTH + MARK_GAP));
  return Math.max(1, Math.min(MAX_INLINE_SLOTS, raw));
}

function meterPriority(m: UsageMeter): [number, number] {
  if (m.kind === "api") return [4, apiSummary(m.providers).totalTokens30d];
  const p = m.provider;
  const pct = topPercent(p);
  if (p.state === "limited") return [0, pct ?? -1];
  if (p.state === "near" || (pct !== null && pct >= 70)) return [1, pct ?? -1];
  if (pct !== null) return [2, pct];
  if (p.activity && (p.activity.day.tokens > 0 || p.activity.week.tokens > 0)) {
    return [3, p.activity.day.tokens > 0 ? p.activity.day.tokens : p.activity.week.tokens];
  }
  if (p.state === "ok" || p.state === "stale") return [5, 0];
  return [6, 0];
}

/** Filter hidden meters and apply optional custom user order across providers and API usage. */
export function applyUsagePrefs(
  providers: readonly UsageProvider[],
  apiProviders: readonly ApiUsageProvider[],
  prefs: { hidden: readonly string[]; order: readonly string[] },
): { providers: UsageProvider[]; apiProviders: ApiUsageProvider[]; orderedMeters: UsageMeter[] } {
  const hiddenSet = new Set(prefs.hidden);
  const filteredProviders = providers.filter((p) => !hiddenSet.has(p.id));
  const filteredApi = hiddenSet.has(API_METER_ID) ? [] : [...apiProviders];
  const all: UsageMeter[] = filteredProviders.map((provider) => ({ kind: "provider", id: provider.id, provider }));
  if (filteredApi.length > 0) all.push({ kind: "api", id: API_METER_ID, providers: filteredApi });
  if (prefs.order.length === 0) {
    return { providers: filteredProviders, apiProviders: filteredApi, orderedMeters: all };
  }
  const rank = new Map(prefs.order.map((id, i) => [id, i]));
  const orderedMeters = [...all].sort((a, b) => {
    const ra = rank.get(a.id) ?? Number.MAX_SAFE_INTEGER;
    const rb = rank.get(b.id) ?? Number.MAX_SAFE_INTEGER;
    return ra - rb;
  });
  const orderedProviders = orderedMeters
    .filter((m): m is Extract<UsageMeter, { kind: "provider" }> => m.kind === "provider")
    .map((m) => m.provider);
  return { providers: orderedProviders, apiProviders: filteredApi, orderedMeters };
}

/** Split meters into inline marks and overflow items so `.foot-row` never overflows.
 *  When `customOrder` is provided (user reordered meters in Settings › Usage), respects the user's exact order
 *  for both inline slots and `+N` overflow; otherwise (`Auto`) keeps highest-signal meters inline. */
export function partitionUsageMeters(
  providers: readonly UsageProvider[],
  apiProviders: readonly ApiUsageProvider[],
  maxSlots: number = MAX_INLINE_SLOTS,
  customOrder?: readonly string[],
): { inline: UsageMeter[]; overflow: UsageMeter[] } {
  const all: UsageMeter[] = providers.map((provider) => ({ kind: "provider", id: provider.id, provider }));
  if (apiProviders.length > 0) all.push({ kind: "api", id: API_METER_ID, providers: [...apiProviders] });
  const hasCustom = Boolean(customOrder && customOrder.length > 0);
  if (hasCustom) {
    const rank = new Map(customOrder!.map((id, i) => [id, i]));
    all.sort((a, b) => (rank.get(a.id) ?? Number.MAX_SAFE_INTEGER) - (rank.get(b.id) ?? Number.MAX_SAFE_INTEGER));
  }
  const slots = Math.max(1, Math.min(MAX_INLINE_SLOTS, Number.isFinite(maxSlots) ? Math.floor(maxSlots) : MAX_INLINE_SLOTS));
  if (all.length <= slots) return { inline: all, overflow: [] };

  const inlineCap = Math.max(0, slots - 1);
  if (hasCustom) {
    return {
      inline: all.slice(0, inlineCap),
      overflow: all.slice(inlineCap),
    };
  }
  const ranked = all
    .map((m, i) => ({ m, i, prio: meterPriority(m) }))
    .sort((a, b) => a.prio[0] - b.prio[0] || b.prio[1] - a.prio[1] || a.i - b.i);
  const inlineIdx = new Set(ranked.slice(0, inlineCap).map((x) => x.i));
  return {
    inline: all.filter((_, i) => inlineIdx.has(i)),
    overflow: ranked.filter((x) => !inlineIdx.has(x.i)).map((x) => x.m),
  };
}

/** Highest-severity status bar to show beneath the `+N` pill so urgent states in overflow stay visible at a glance.
 *  Unlike an inline mark (where a ring carries amber/red %), overflow hides the ring so high % also surfaces here. */
export function overflowDot(overflow: readonly UsageMeter[]): "limited" | "near" | "stale" | null {
  let worst: "limited" | "near" | "stale" | null = null;
  for (const m of overflow) {
    if (m.kind !== "provider") continue;
    const p = m.provider;
    const pct = topPercent(p);
    if (p.state === "limited" || (pct !== null && pct > 90)) return "limited";
    if (p.state === "near" || (pct !== null && pct >= 70)) worst = "near";
    else if (p.state === "stale" && worst === null) worst = "stale";
  }
  return worst;
}

/** One compact scannable row inside the `+N` overflow card. */
export function overflowRow(m: UsageMeter): OverflowRowData {
  if (m.kind === "api") {
    const summary = apiSummary(m.providers);
    return {
      id: m.id,
      name: t("use.apiTitle"),
      value: summary.headerTotal,
      sub: m.providers.length === 1 ? t("use.apiProviderOne") : t("use.apiProviders", { n: m.providers.length }),
      tone: "normal",
      pct: null,
      level: null,
    };
  }
  const p = m.provider;
  const name = PROVIDER_NAME[p.id] ?? p.id;
  const pct = topPercent(p);
  if (pct !== null) {
    const clamped = Math.max(0, Math.min(100, pct));
    const level = ringLevel(pct);
    return {
      id: p.id,
      name,
      value: `${Math.round(pct)}%`,
      sub: planText(p.plan),
      tone: p.state === "limited" || level === "red" ? "limited" : level === "amber" ? "near" : "normal",
      pct: clamped,
      level,
    };
  }
  if (p.activity && (p.activity.day.tokens > 0 || p.activity.week.tokens > 0)) {
    const tok = p.activity.day.tokens > 0 ? p.activity.day.tokens : p.activity.week.tokens;
    return {
      id: p.id,
      name,
      value: t("use.tokShort", { tokens: formatTokens(tok) }),
      sub: p.activity.model || (p.activity.day.tokens > 0 ? t("use.last24h") : t("use.last7d")),
      tone: "normal",
      pct: null,
      level: null,
    };
  }
  if (p.id === "claude" && p.state === "connected") {
    return {
      id: p.id,
      name,
      value: t("use.none"),
      sub: noUsage("claude"),
      tone: "muted",
      pct: null,
      level: null,
    };
  }
  return {
    id: p.id,
    name,
    value: stateText(p),
    sub: planText(p.plan),
    tone: p.state === "limited" ? "limited" : p.state === "near" ? "near" : "muted",
    pct: null,
    level: null,
  };
}
