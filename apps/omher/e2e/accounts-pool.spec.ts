// Settings › Accounts › Subscriptions your bots use (BOUNDARY rule 73) against the mock bridge: each bot's Hermes pool
// in rows with the in-use mark and statuses in words, the Claude summary and route line, Add opening Hermes' own
// `auth add` (the argv shown), Remove behind a confirm, an env row with no Remove, the Hermes < 0.23.5 note, and on a
// server no Add, Reset or Remove. A plain browser has no desktop shell: `window.__omherPoolHost` records the calls.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "p1") res(msg);
    };
    ws.send(JSON.stringify({ id: "p1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

function installHost() {
  const w = window as any;
  w.__pool = { calls: [] as unknown[][] };
  w.__omherAccountHost = {
    canSignIn: true,
    clis: async () => ({ claude: true, codex: true, pi: false, omp: false, grok: false, gemini: false }),
    status: async (cli: string) => (cli === "claude" ? { logged_in: true, email: "owner@example.com", plan: "max_20x", method: "claude.ai" } : null),
    version: async () => null,
    signIn: async () => 1,
    cancel: async () => {},
  };
  w.__omherPoolHost = {
    add: async (bot: string, provider: string, oauth: boolean) => void w.__pool.calls.push(["add", bot, provider, oauth]),
    // `__poolShim`: the shell found a Windows hermes.cmd and opened the command in the system terminal (null)
    reset: async (bot: string, provider: string) => (w.__pool.calls.push(["reset", bot, provider]), w.__poolShim ? null : true),
    remove: async (bot: string, provider: string, entry: string) => (w.__pool.calls.push(["remove", bot, provider, entry]), w.__poolShim ? null : true),
  };
}

const calls = (page: Page) => page.evaluate(() => (window as any).__pool.calls as unknown[][]);

async function openAccounts(page: Page) {
  await page.addInitScript(installHost);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("me").click();
  await expect(page.getByTestId("accounts-pools")).toBeVisible();
}

const rowOf = (page: Page, bot: string, provider: string, label: string) =>
  page.getByTestId(`pool-${bot}`).locator(`[data-testid=pool-row][data-provider="${provider}"]`).filter({ hasText: label });

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("each bot's pool: rows, in-use mark, priority and source in words; the route says which path Claude takes", async ({ page }) => {
  await openAccounts(page);
  const kami = page.getByTestId("pool-kami");
  await expect(kami.getByTestId("pool-route")).toHaveText("Kami → claude-proxy (CLIProxyAPI, 5 logins, it rotates them) · Hermes pool not used");
  await expect(kami.getByTestId("pool-row")).toHaveCount(4);
  const codex = rowOf(page, "kami", "openai-codex", "device_code");
  await expect(codex).toHaveAttribute("data-current", "true");
  await expect(codex.getByTestId("pool-in-use")).toHaveText("in use");
  await expect(codex.getByTestId("pool-sub")).toHaveText("priority 1 · device sign-in");
  await expect(rowOf(page, "kami", "openrouter", "openrouter-stealth").getByTestId("pool-sub")).toHaveText("priority 1 · added by hand");
  // the Claude summary: Claude Code's login, CLIProxyAPI's five, and no Hermes anthropic rows for Kami
  await expect(kami.getByTestId("pool-claude-sub")).toHaveText("Claude Code 1 · CLIProxyAPI 5 · Hermes pool: 0");
  // the default bot runs on Hermes' own anthropic pool, one of its two rows a Claude Code login Hermes borrows
  const hermes = page.getByTestId("pool-default");
  await expect(hermes.getByTestId("pool-route")).toHaveText("Hermes → anthropic · Hermes pool: 2 (1 from Claude Code)");
  await expect(hermes.getByTestId("pool-claude-sub")).toHaveText("Claude Code 1 · CLIProxyAPI 5 · Hermes pool: 2");
  await expect(hermes.getByTestId("pool-free")).toContainText("Nous · free tier");
  // nothing token-shaped or Hermes' raw status text on the page
  const text = await page.getByTestId("accounts-pools").innerText();
  for (const gone of ["sk-", "eyJ", "five_hour", "invalid_grant", "(429)", "re-auth may be required"]) expect(text).not.toContain(gone);
});

test("statuses in words: the 5-hour limit with its time back, and Sign in again", async ({ page }) => {
  await openAccounts(page);
  const spent = rowOf(page, "default", "anthropic", "claude-max-a");
  await expect(spent).toHaveAttribute("data-status", "exhausted");
  await expect(spent.getByTestId("pool-status")).toHaveText(/^5-hour limit · back at (\S+ )?\d\d:\d\d$/);
  const dead = rowOf(page, "default", "anthropic", "claude-max-b");
  await expect(dead.getByTestId("pool-status")).toHaveText("Sign in again");
  await expect(dead.getByTestId("pool-sub")).toContainText("Claude Code login");
  // Reset runs Hermes' own `auth reset <provider>` through the shell, no terminal
  await spent.getByTestId("pool-menu").click();
  await page.getByTestId("pool-reset").click();
  await expect(page.getByTestId("pool-default").getByTestId("pool-note")).toHaveText("Hermes cleared the cooldown.");
  expect(await calls(page)).toEqual([["reset", "default", "anthropic"]]);
});

test("the limit window comes from Hermes' reason: a weekly limit with 2 h left stays weekly, no reason names none", async ({ page }) => {
  const at = Math.floor(Date.now() / 1000) + 2 * 3600;
  const spent = (label: string, entry_id: string, reason?: string) => ({
    n: 1, label, auth_type: "oauth", entry_id, priority: 0, source: "hermes_pkce", status: "exhausted", retry_at_text: "2h", retry_at: at, current: false, ...(reason ? { reason } : {}),
  });
  await mock("mock.pool", {
    bot: "default",
    read: { provider: "anthropic", via_cpa: false, version: "0.23.5", free: [], providers: [{ id: "anthropic", credentials: [
      spent("week-login", "a1a1a1", "rate-limited seven_day (429)"),
      spent("five-login", "b2b2b2", "rate-limited five_hour (429)"),
      spent("bare-login", "c3c3c3"),
    ] }] },
  });
  await openAccounts(page);
  await expect(rowOf(page, "default", "anthropic", "week-login").getByTestId("pool-status")).toHaveText(/^weekly limit · back at (\S+ )?\d\d:\d\d$/);
  await expect(rowOf(page, "default", "anthropic", "five-login").getByTestId("pool-status")).toHaveText(/^5-hour limit · back at (\S+ )?\d\d:\d\d$/);
  await expect(rowOf(page, "default", "anthropic", "bare-login").getByTestId("pool-status")).toHaveText(/^limit reached · back at (\S+ )?\d\d:\d\d$/);
});

test("a Claude Code login Hermes borrows is named in the route; a mixed pool counts it", async ({ page }) => {
  const cc = { n: 1, label: "work-login", auth_type: "oauth", entry_id: "abc123", priority: 0, source: "claude_code", status: "ok", current: true };
  const own = { n: 2, label: "max-login", auth_type: "oauth", entry_id: "def456", priority: 1, source: "hermes_pkce", status: "ok", current: false };
  await mock("mock.pool", { bot: "default", read: { provider: "anthropic", via_cpa: false, version: "0.23.5", free: [], providers: [{ id: "anthropic", credentials: [cc] }] } });
  await mock("mock.pool", { bot: "friren", read: { provider: "anthropic", via_cpa: false, version: "0.23.5", free: [], providers: [{ id: "anthropic", credentials: [{ ...cc, current: false }, { ...own, current: true }] }] } });
  await openAccounts(page);
  await expect(page.getByTestId("pool-default").getByTestId("pool-route")).toHaveText("Hermes → anthropic · Claude Code login (borrowed by Hermes)");
  await expect(page.getByTestId("pool-friren").getByTestId("pool-route")).toHaveText("Friren → anthropic · Hermes pool: 2 (1 from Claude Code)");
  // CLIProxyAPI's line stays
  await expect(page.getByTestId("pool-kami").getByTestId("pool-route")).toHaveText("Kami → claude-proxy (CLIProxyAPI, 5 logins, it rotates them) · Hermes pool not used");
});

test("a Windows hermes.cmd: Reset and Remove open in the system terminal and the page says so", async ({ page }) => {
  await page.addInitScript(() => ((window as any).__poolShim = true));
  await openAccounts(page);
  const spent = rowOf(page, "default", "anthropic", "claude-max-a");
  await spent.getByTestId("pool-menu").click();
  await page.getByTestId("pool-reset").click();
  const note = page.getByTestId("pool-default").getByTestId("pool-note");
  await expect(note).toHaveAttribute("data-kind", "opened");
  await expect(note.getByTestId("pool-cmd")).toHaveText("hermes -p default auth reset anthropic");
  await expect(note).toContainText("Terminal opened with");
  const manual = rowOf(page, "kami", "openrouter", "openrouter-stealth");
  await manual.getByTestId("pool-menu").click();
  await page.getByTestId("pool-remove").click();
  await page.getByTestId("pool-kami").getByTestId("pool-remove-yes").click();
  await expect(page.getByTestId("pool-kami").getByTestId("pool-note").getByTestId("pool-cmd")).toHaveText("hermes -p kami auth remove openrouter c386fc");
  expect(await calls(page)).toEqual([["reset", "default", "anthropic"], ["remove", "kami", "openrouter", "c386fc"]]);
});

test("an env row says set in environment and has no Remove; a manual row's Remove asks first", async ({ page }) => {
  await openAccounts(page);
  const env = rowOf(page, "kami", "openrouter", "OPENROUTER_API_KEY");
  await expect(env).toHaveAttribute("data-source", "env:OPENROUTER_API_KEY");
  await expect(env.getByTestId("pool-sub")).toHaveText("priority 0 · set in environment");
  // a working env row: nothing to reset, nothing Hermes can remove, so no menu at all
  await expect(env.getByTestId("pool-menu")).toHaveCount(0);
  const manual = rowOf(page, "kami", "openrouter", "openrouter-stealth");
  await manual.getByTestId("pool-menu").click();
  await expect(page.getByTestId("pool-reset")).toHaveCount(0); // a working row has no cooldown to reset
  await page.getByTestId("pool-remove").click();
  const confirm = page.getByTestId("pool-kami").getByTestId("pool-remove-confirm");
  await expect(confirm).toContainText("Remove openrouter-stealth from Kami's Hermes?");
  expect(await calls(page)).toEqual([]); // nothing runs before the confirm
  await confirm.getByTestId("pool-remove-no").click();
  await expect(confirm).toHaveCount(0);
  expect(await calls(page)).toEqual([]);
  await manual.getByTestId("pool-menu").click();
  await page.getByTestId("pool-remove").click();
  await page.getByTestId("pool-kami").getByTestId("pool-remove-yes").click();
  await expect(page.getByTestId("pool-kami").getByTestId("pool-note")).toHaveText("Hermes removed it.");
  expect(await calls(page)).toEqual([["remove", "kami", "openrouter", "c386fc"]]);
});

test("Add opens Hermes' own auth add: OAuth for a sign-in provider (with the Claude Max note), a key otherwise", async ({ page }) => {
  await openAccounts(page);
  await page.getByTestId("pool-add-kami").click();
  await expect(page.getByTestId("pool-add-kami-anthropic")).toHaveAttribute("title", "hermes -p kami auth add anthropic --type oauth");
  await page.getByTestId("pool-add-kami-anthropic").click();
  const note = page.getByTestId("pool-kami").getByTestId("pool-note");
  await expect(note).toHaveAttribute("data-kind", "opened");
  await expect(note).toContainText("Hermes' own Claude sign-in works only on a Claude Max plan with extra usage.");
  await expect(note.getByTestId("pool-cmd")).toHaveText("hermes -p kami auth add anthropic --type oauth");
  await page.getByTestId("pool-add-kami").click();
  await page.getByTestId("pool-add-kami-openrouter").click();
  await expect(note.getByTestId("pool-cmd")).toHaveText("hermes -p kami auth add openrouter --type api-key");
  await expect(note).not.toContainText("Claude Max");
  expect(await calls(page)).toEqual([["add", "kami", "anthropic", true], ["add", "kami", "openrouter", false]]);
});

test("Hermes older than 0.23.5 gets the one-line note; 0.23.5 does not", async ({ page }) => {
  await openAccounts(page);
  await expect(page.getByTestId("pool-version-note")).toHaveText(
    "This Hermes is 0.23.3. After updating to 0.23.5, a Claude account whose 5-hour or 7-day limit is spent rests until its reset, and the next account takes over at the first 429.",
  );
  for (const bot of ["kami", "friren", "default", "omh-tui"])
    await mock("mock.pool", { bot, read: { provider: "anthropic", via_cpa: false, version: "0.23.5", providers: [], free: [] } });
  await page.reload();
  await page.getByTestId("me").click();
  await expect(page.getByTestId("accounts-pools")).toBeVisible();
  await expect(page.getByTestId("pool-kami").getByTestId("pool-empty")).toBeVisible();
  await expect(page.getByTestId("pool-version-note")).toHaveCount(0);
});

test("on a server: the server's list, no Add, Reset or Remove", async ({ page }) => {
  await page.addInitScript(() => {
    (window as any).__OMHER_GATE__ = {
      status: async () => ({ state: "ready", mode: "remote", host: "demo@vps" }),
      retry: async () => {},
      remoteStatus: async () => ({ mode: "remote", host: "demo@vps", label: "vps", state: "connected" }),
    };
  });
  await openAccounts(page);
  await expect(page.getByTestId("pool-kami").getByTestId("pool-row")).toHaveCount(4);
  await expect(page.getByTestId("pool-default").getByTestId("pool-status").first()).toBeVisible();
  await expect(page.locator("[data-testid=pool-menu]")).toHaveCount(0);
  await expect(page.locator("[data-testid^=pool-add-]")).toHaveCount(0);
  await expect(page.getByTestId("accounts-pools")).toContainText("Add, Reset and Remove run on the server");
  expect(await calls(page)).toEqual([]);
});
