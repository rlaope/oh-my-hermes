// Settings › Accounts › Subscriptions your bots use (BOUNDARY rule 73): what one bot's Hermes rotates (its credential
// pool, `hermes -p <bot> auth list` read by the bridge), in words, plus a Claude summary that joins what omher already
// knows (Claude Code's own logins and CLIProxyAPI's, rule 18) with the bot's Hermes `anthropic` rows, and the route the
// bot's Claude really takes. Pure functions only; the page and the desktop shell's fixed forms live elsewhere.
import type { AccountGroup } from "../../lib/protocol";
import { t } from "../../i18n";
import { clock } from "../../sidebar/usageFormat";

export type PoolStatus = "ok" | "exhausted" | "dead" | "unknown";

export interface PoolCredential {
  n: number;
  label: string;
  auth_type: string;
  /** Hermes' own entry id (`id=b770dd`), "" when it was not one: such a row has no Remove. */
  entry_id: string;
  priority: number;
  source: string;
  status: PoolStatus;
  reason?: string;
  /** The wait Hermes printed ("2h 14m"), and when that is (seconds). */
  retry_at_text?: string;
  retry_at?: number;
  /** Hermes' in-use mark (←). */
  current: boolean;
}

export interface PoolProvider {
  id: string;
  credentials: PoolCredential[];
}

/** `accounts.pool`: one bot's pool as the bridge read it. */
export interface PoolRead {
  bot: string;
  /** The bot's own provider (config.yaml `model.provider`). */
  provider: string;
  /** That provider is a local CLIProxyAPI (its base_url is a loopback address on CLIProxyAPI's port). */
  via_cpa: boolean;
  /** Hermes' version (digits only), "" when unknown. */
  version: string;
  providers: PoolProvider[];
  free: { id: string; label: string }[];
  /** Hermes' own words when `auth list` failed. */
  error?: string;
}

/** Providers whose Add opens Hermes' own sign-in (`--type oauth`): the shell's `POOL_OAUTH` (hermes_auth.rs). */
export const POOL_OAUTH = ["anthropic", "openai-codex", "nous", "xai-oauth"] as const;
/** Offered in Add even when the bot's pool has none yet. */
export const POOL_ADD = ["anthropic", "openai-codex", "nous", "xai-oauth", "openrouter"] as const;
/** The first Hermes whose pool rests a Claude account until its limit resets (the next one takes over at the first 429). */
export const POOL_REST_VERSION = "0.23.5";
const PROVIDER_ID = /^[a-z0-9][a-z0-9_-]{0,40}$/;
const ENTRY_ID = /^[A-Za-z0-9]{6,31}$/;
const PROFILE_ID = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export const isOauthProvider = (id: string): boolean => (POOL_OAUTH as readonly string[]).includes(id);
/** A row whose credential lives in an environment variable: Hermes cannot remove it. */
export const isEnvRow = (c: PoolCredential): boolean => c.source.startsWith("env:") || c.source === "env";
/** Remove is offered only for a row Hermes can remove by its own id. */
export const canRemove = (c: PoolCredential): boolean => !isEnvRow(c) && ENTRY_ID.test(c.entry_id);

/** The command a press runs, as the person would type it (shown in the note under the section). */
export function addCommand(bot: string, provider: string): string {
  return `hermes -p ${bot} auth add ${provider} --type ${isOauthProvider(provider) ? "oauth" : "api-key"}`;
}

/** Reset's and Remove's commands as typed, for the note when they open in the system terminal (a Windows shim). */
export const resetCommand = (bot: string, provider: string): string => `hermes -p ${bot} auth reset ${provider}`;
export const removeCommand = (bot: string, provider: string, entry: string): string => `hermes -p ${bot} auth remove ${provider} ${entry}`;

/** Whether the page may hand these ids to the shell (it checks them again). */
export const validIds = (bot: string, provider: string): boolean => PROFILE_ID.test(bot) && PROVIDER_ID.test(provider);

/** The plan window Hermes' reason names: Claude's 429 names the refusing window (`five_hour`, `seven_day`, a family
 *  one such as `seven_day_opus`) and Hermes keeps it as the row's `last_error_reason`, which `auth list` prints in the
 *  status text the bridge keeps as `reason`. Null when the reason names none: the time left cannot tell the window. */
export function limitWindow(reason: string | undefined): "5h" | "week" | null {
  const r = (reason ?? "").toLowerCase();
  if (/(?<![a-z0-9_])five_hour(?![a-z0-9_])/.test(r)) return "5h";
  if (/(?<![a-z0-9_])seven_day(?:_[a-z0-9]+)?(?![a-z0-9_])/.test(r)) return "week";
  return null;
}

/** "5-hour limit · back at 18:00", "Sign in again", or the reason Hermes gave; "" for a row that works. The window is
 *  named only from Hermes' reason (`limitWindow`), else "limit reached". */
export function statusWords(c: PoolCredential, provider: string, now: number): string {
  if (c.status === "ok") return "";
  if (c.status === "dead") return c.auth_type === "oauth" ? t("pool.signInAgain") : t("pool.keyRefused");
  if (c.status === "exhausted") {
    const wait = c.retry_at !== undefined ? c.retry_at - now : null;
    if (wait !== null && wait <= 0) return t("pool.readyToRetry");
    const sub = provider === "anthropic" || provider === "openai-codex";
    const window = sub ? limitWindow(c.reason) : null;
    const what = window === "5h" ? t("pool.limit5h") : window === "week" ? t("pool.limitWeek") : t("pool.limited");
    return c.retry_at !== undefined ? t("pool.backAt", { what, at: clock(c.retry_at, now) }) : what;
  }
  return c.reason || t("pool.unknown");
}

/** Tasks › Items' line for a running item (rule 74 reading rule 73's pool): "waiting on usage limit · back at 18:00"
 *  when every credential of the bot's own provider is spent (Hermes rotates while one still works) and at least one
 *  says when it is back; the soonest one is named. Null for a bot through CLIProxyAPI (Hermes' pool is not used). */
export function poolWaitWords(read: PoolRead | null | undefined, now: number): string | null {
  if (!read || read.via_cpa || read.error) return null;
  const creds = read.providers.find((p) => p.id === read.provider)?.credentials ?? [];
  if (creds.length === 0 || creds.some((c) => c.status === "ok")) return null;
  const spent = creds.filter((c) => c.status === "exhausted" && (c.retry_at !== undefined || c.retry_at_text));
  if (spent.length === 0) return null;
  const timed = spent.filter((c) => c.retry_at !== undefined).sort((a, b) => a.retry_at! - b.retry_at!);
  if (timed.length > 0) return timed[0].retry_at! <= now ? t("items.poolReady") : t("items.poolBackAt", { at: clock(timed[0].retry_at!, now) });
  return t("items.poolLeft", { left: spent[0].retry_at_text! });
}

/** Where the credential came from, in words. */
export function sourceWords(source: string): string {
  if (source === "env" || source.startsWith("env:")) return t("pool.src.env");
  if (source === "manual" || source.startsWith("manual:")) return t("pool.src.manual");
  if (source === "claude_code") return t("pool.src.claudeCode");
  if (source === "device_code") return t("pool.src.deviceCode");
  if (source === "hermes_pkce") return t("pool.src.hermes");
  return source;
}

/** True when Hermes is older than the version that rests a spent Claude account; unknown says nothing. */
export function needsUpdate(version: string): boolean {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(version || "");
  if (!m) return false;
  const want = POOL_REST_VERSION.split(".").map(Number);
  const have = [Number(m[1]), Number(m[2]), Number(m[3])];
  for (let i = 0; i < 3; i++) if (have[i] !== want[i]) return have[i] < want[i];
  return false;
}

/** What omher knows of Claude for one bot, joined by email where there is one. */
export interface ClaudeSummary {
  /** Claude Code's own logins on this computer (and omher's added ones), by email. */
  cli: string[];
  /** CLIProxyAPI's Claude logins, by email (as its file names give them); `cpaCount` when some have none. */
  cpa: string[];
  cpaCount: number;
  /** Emails that are both a Claude Code login and a CLIProxyAPI one. */
  both: string[];
  /** The bot's Hermes `anthropic` rows, by label (Hermes gives no email). */
  pool: string[];
}

export function claudeSummary(groups: AccountGroup[] | null, pool: PoolRead | null): ClaudeSummary {
  const claude = groups?.find((g) => g.cli === "claude");
  const rows = claude?.accounts ?? [];
  const low = (s: string) => s.trim().toLowerCase();
  const cli = rows.filter((a) => a.source !== "cpa" && a.email).map((a) => low(a.email));
  const cpa = [...rows.filter((a) => a.source === "cpa" && a.email).map((a) => low(a.email)), ...rows.filter((a) => a.source !== "cpa" && a.in_cpa && a.email).map((a) => low(a.email))];
  const cpaRows = rows.filter((a) => a.source === "cpa" || a.in_cpa).length;
  const cpaCount = Math.max(cpaRows, claude?.also?.name === "CLIProxyAPI" ? claude.also.accounts : 0);
  const both = [...new Set(cli.filter((e) => cpa.includes(e)))];
  const anth = pool?.providers.find((p) => p.id === "anthropic");
  return { cli: [...new Set(cli)], cpa: [...new Set(cpa)], cpaCount, both, pool: (anth?.credentials ?? []).map((c) => c.label || `#${c.n}`) };
}

/** The line that says which path the bot's Claude takes: CLIProxyAPI (Hermes' pool not used), Hermes' own anthropic
 *  pool (a Claude Code login Hermes borrows said so: when the in-use row, or every row, is one, the route names it;
 *  in a mixed pool the count says how many came from Claude Code), or the bot's provider with its pool count. */
export function routeLine(name: string, pool: PoolRead, cpaCount: number): string {
  const count = (id: string) => pool.providers.find((p) => p.id === id)?.credentials.length ?? 0;
  if (pool.via_cpa) return t("pool.routeCpa", { bot: name, provider: pool.provider, n: cpaCount });
  if (pool.provider === "anthropic") {
    const rows = pool.providers.find((p) => p.id === "anthropic")?.credentials ?? [];
    const borrowed = rows.filter((c) => c.source === "claude_code").length;
    const inUse = rows.find((c) => c.current);
    if (borrowed > 0 && (inUse?.source === "claude_code" || borrowed === rows.length)) return t("pool.routeClaudeCode", { bot: name, provider: pool.provider });
    if (borrowed > 0) return t("pool.routePoolMixed", { bot: name, provider: pool.provider, n: rows.length, m: borrowed });
    return t("pool.routePool", { bot: name, provider: pool.provider, n: count("anthropic") });
  }
  return t("pool.routeOther", { bot: name, provider: pool.provider || "?", n: count(pool.provider) });
}

/** The providers Add offers: the bot's own pool providers first, then the usual ones, each once. */
export function addProviders(pool: PoolRead | null): string[] {
  return [...new Set([...(pool?.providers.map((p) => p.id) ?? []), ...POOL_ADD])].filter((p) => PROVIDER_ID.test(p));
}
