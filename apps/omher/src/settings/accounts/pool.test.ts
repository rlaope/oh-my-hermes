// Subscriptions your bots use (BOUNDARY rule 73): the words a row shows, which rows get Remove, the Hermes version note
// and the Claude summary + route line that join Claude Code's logins, CLIProxyAPI's and the bot's Hermes pool.
import { describe, expect, it } from "vitest";
import type { AccountGroup } from "../../lib/protocol";
import {
  addCommand,
  addProviders,
  canRemove,
  claudeSummary,
  isEnvRow,
  limitWindow,
  needsUpdate,
  routeLine,
  sourceWords,
  statusWords,
  type PoolCredential,
  type PoolRead,
} from "./pool";

const NOW = 1_800_000_000;
const row = (over: Partial<PoolCredential> = {}): PoolCredential => ({
  n: 1, label: "work", auth_type: "oauth", entry_id: "a1b2c3", priority: 0, source: "hermes_pkce", status: "ok", current: false, ...over,
});
const read = (over: Partial<PoolRead> = {}): PoolRead => ({
  bot: "kami", provider: "claude-proxy", via_cpa: true, version: "0.23.3", providers: [], free: [], ...over,
});
const claudeGroup = (accounts: AccountGroup["accounts"], also?: AccountGroup["also"]): AccountGroup[] => [
  { cli: "claude", installed: true, active: "default", accounts, ...(also ? { also } : {}) },
];
const acct = (id: string, email: string, extra: Partial<AccountGroup["accounts"][number]> = {}) => ({ id, label: "", email, state: "ready" as const, ...extra });

describe("statusWords", () => {
  it("says nothing for a row that works", () => expect(statusWords(row(), "anthropic", NOW)).toBe(""));
  it("names the 5-hour limit from Hermes' five_hour reason, and when it is back", () => {
    const text = statusWords(row({ status: "exhausted", reason: "rate-limited five_hour (429)", retry_at_text: "2h 14m", retry_at: NOW + 2 * 3600 + 14 * 60 }), "anthropic", NOW);
    expect(text).toMatch(/^5-hour limit · back at \d\d:\d\d$/);
  });
  it("a weekly reason with 2 h left stays the weekly limit: the window comes from the reason, not the time left", () => {
    for (const reason of ["rate-limited seven_day (429)", "rate-limited seven_day_opus (429)", "seven_day"]) {
      expect(statusWords(row({ status: "exhausted", reason, retry_at_text: "2h", retry_at: NOW + 2 * 3600 }), "anthropic", NOW), reason).toMatch(/^weekly limit · back at /);
    }
    expect(statusWords(row({ status: "exhausted", reason: "rate-limited seven_day (429)", retry_at: NOW + 3 * 86400 }), "openai-codex", NOW)).toMatch(/^weekly limit · back at /);
  });
  it("no window in the reason says only that the limit is reached, whatever the time left", () => {
    for (const reason of [undefined, "", "rate-limited usage_limit (429)", "rate-limited (429)", "five_hours_x", "not_seven_day"]) {
      expect(statusWords(row({ status: "exhausted", reason, retry_at: NOW + 2 * 3600 }), "anthropic", NOW), String(reason)).toMatch(/^limit reached · back at \d\d:\d\d$/);
      expect(statusWords(row({ status: "exhausted", reason, retry_at: NOW + 3 * 86400 }), "anthropic", NOW), String(reason)).toMatch(/^limit reached · back at /);
    }
    expect(limitWindow("rate-limited five_hour (429)")).toBe("5h");
    expect(limitWindow("SEVEN_DAY_OPUS")).toBe("week");
    expect(limitWindow("usage_limit")).toBeNull();
  });
  it("a provider without subscription windows just says the limit", () => {
    expect(statusWords(row({ status: "exhausted", retry_at: NOW + 600 }), "openrouter", NOW)).toMatch(/^limit reached · back at /);
    expect(statusWords(row({ status: "exhausted" }), "anthropic", NOW)).toBe("limit reached");
  });
  it("a passed reset is ready again", () => expect(statusWords(row({ status: "exhausted", retry_at: NOW }), "anthropic", NOW)).toBe("ready again"));
  it("a dead login asks to sign in again; a dead key to add a new one", () => {
    expect(statusWords(row({ status: "dead" }), "anthropic", NOW)).toBe("Sign in again");
    expect(statusWords(row({ status: "dead", auth_type: "api_key" }), "openrouter", NOW)).toBe("Key refused: add a new one");
  });
  it("an unknown status shows Hermes' own reason", () => {
    expect(statusWords(row({ status: "unknown", reason: "weird thing" }), "x", NOW)).toBe("weird thing");
    expect(statusWords(row({ status: "unknown" }), "x", NOW)).toBe("status unknown");
  });
});

describe("rows", () => {
  it("an env row has no Remove, and says it is set in the environment", () => {
    const env = row({ source: "env:OPENROUTER_API_KEY", auth_type: "api_key" });
    expect(isEnvRow(env)).toBe(true);
    expect(canRemove(env)).toBe(false);
    expect(sourceWords(env.source)).toBe("environment");
  });
  it("Remove needs Hermes' own entry id", () => {
    expect(canRemove(row())).toBe(true);
    for (const entry_id of ["", "1", "12345", "--all", "abc def", "a".repeat(32)]) expect(canRemove(row({ entry_id })), entry_id).toBe(false);
  });
  it("sources in words", () => {
    expect(sourceWords("manual")).toBe("added by hand");
    expect(sourceWords("manual:openrouter_pkce")).toBe("added by hand");
    expect(sourceWords("claude_code")).toBe("Claude Code login");
    expect(sourceWords("device_code")).toBe("device sign-in");
    expect(sourceWords("something_new")).toBe("something_new");
  });
  it("the add command is Hermes' own, oauth only where Hermes signs in", () => {
    expect(addCommand("kami", "anthropic")).toBe("hermes -p kami auth add anthropic --type oauth");
    expect(addCommand("kami", "openai-codex")).toBe("hermes -p kami auth add openai-codex --type oauth");
    expect(addCommand("default", "openrouter")).toBe("hermes -p default auth add openrouter --type api-key");
  });
  it("Add offers the bot's own providers first, then the usual ones, each once", () => {
    const pool = read({ providers: [{ id: "og", credentials: [] }, { id: "openrouter", credentials: [] }] });
    expect(addProviders(pool)).toEqual(["og", "openrouter", "anthropic", "openai-codex", "nous", "xai-oauth"]);
  });
});

describe("needsUpdate", () => {
  it("0.23.3 needs the update; 0.23.5 and later do not; unknown says nothing", () => {
    expect(needsUpdate("0.23.3")).toBe(true);
    expect(needsUpdate("0.22.9")).toBe(true);
    expect(needsUpdate("0.23.5")).toBe(false);
    expect(needsUpdate("0.24.0")).toBe(false);
    expect(needsUpdate("1.0.0")).toBe(false);
    expect(needsUpdate("")).toBe(false);
    expect(needsUpdate("mock")).toBe(false);
  });
});

describe("Claude summary and route", () => {
  const anth = (n: number) => ({ id: "anthropic", credentials: Array.from({ length: n }, (_, i) => row({ n: i + 1, label: `max-${i + 1}` })) });

  it("CPA only: Claude Code's login also in CLIProxyAPI, four more there; the bot goes through CLIProxyAPI", () => {
    const groups = claudeGroup(
      [acct("default", "owner@example.com", { in_cpa: true }), ...["a", "b", "c", "d"].map((x, i) => acct(`cpa:${i + 2}`, `${x}@example.com`, { source: "cpa" }))],
      { name: "CLIProxyAPI", accounts: 5 },
    );
    const s = claudeSummary(groups, read());
    expect(s.cli).toEqual(["owner@example.com"]);
    expect(s.cpaCount).toBe(5);
    expect(s.both).toEqual(["owner@example.com"]);
    expect(s.pool).toEqual([]);
    expect(routeLine("Kami", read(), s.cpaCount)).toBe("Kami → claude-proxy (CLIProxyAPI, 5 logins, it rotates them) · Hermes pool not used");
  });

  it("pool only: no Claude Code, no CLIProxyAPI; the bot uses Hermes' anthropic pool", () => {
    const pool = read({ provider: "anthropic", via_cpa: false, providers: [anth(2)] });
    const s = claudeSummary([], pool);
    expect(s).toMatchObject({ cli: [], cpa: [], cpaCount: 0, pool: ["max-1", "max-2"] });
    expect(routeLine("Hermes", pool, s.cpaCount)).toBe("Hermes → anthropic · Hermes pool: 2");
  });

  it("both: CLIProxyAPI logins listed and Hermes anthropic rows, the route follows the bot's provider", () => {
    const groups = claudeGroup([acct("default", "Owner@Example.com"), acct("cpa:1", "owner@example.com", { source: "cpa" })]);
    const pool = read({ provider: "anthropic", via_cpa: false, providers: [anth(1)] });
    const s = claudeSummary(groups, pool);
    expect(s.both).toEqual(["owner@example.com"]);
    expect(s.cpaCount).toBe(1);
    expect(s.pool).toEqual(["max-1"]);
    expect(routeLine("Hermes", pool, s.cpaCount)).toBe("Hermes → anthropic · Hermes pool: 1");
    // the same bot through CLIProxyAPI: the pool rows are there, but not used
    expect(routeLine("Kami", read({ providers: [anth(1)] }), s.cpaCount)).toBe("Kami → claude-proxy (CLIProxyAPI, 1 logins, it rotates them) · Hermes pool not used");
  });

  it("a Claude Code login Hermes borrows: the route names it when it is in use or the only kind", () => {
    const cc = (n: number, current = false) => row({ n, label: `cc-${n}`, source: "claude_code", current });
    const own = (n: number, current = false) => row({ n, label: `max-${n}`, source: "manual:hermes_pkce", current });
    const pool = (credentials: PoolCredential[]) => read({ provider: "anthropic", via_cpa: false, providers: [{ id: "anthropic", credentials }] });
    // the in-use row is the borrowed login
    expect(routeLine("Kami", pool([cc(1, true)]), 0)).toBe("Kami → anthropic · Claude Code login (borrowed by Hermes)");
    expect(routeLine("Kami", pool([own(1), cc(2, true)]), 0)).toBe("Kami → anthropic · Claude Code login (borrowed by Hermes)");
    // every row is one (no in-use mark)
    expect(routeLine("Kami", pool([cc(1), cc(2)]), 0)).toBe("Kami → anthropic · Claude Code login (borrowed by Hermes)");
    // mixed, a Hermes-owned row in use: the count says how many came from Claude Code
    expect(routeLine("Kami", pool([own(1, true), cc(2)]), 0)).toBe("Kami → anthropic · Hermes pool: 2 (1 from Claude Code)");
    expect(routeLine("Kami", pool([own(1), own(2), cc(3)]), 0)).toBe("Kami → anthropic · Hermes pool: 3 (1 from Claude Code)");
    // Hermes' own OAuth only, and CLIProxyAPI, keep their lines
    expect(routeLine("Kami", pool([own(1, true)]), 0)).toBe("Kami → anthropic · Hermes pool: 1");
    expect(routeLine("Kami", read({ providers: [{ id: "anthropic", credentials: [cc(1, true)] }] }), 5)).toBe("Kami → claude-proxy (CLIProxyAPI, 5 logins, it rotates them) · Hermes pool not used");
  });

  it("another provider: its own pool count", () => {
    const pool = read({ provider: "openrouter", via_cpa: false, providers: [{ id: "openrouter", credentials: [row(), row({ n: 2 })] }] });
    expect(routeLine("Friren", pool, 0)).toBe("Friren → openrouter · Hermes pool: 2");
  });
});
