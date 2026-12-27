// Settings › Connections (src/connections, BOUNDARY rule 122), against the mock bridge: each source of each bot is asked
// by itself, one that hangs holds back its own rows only, nothing that starts a bot is sent, and the page works by
// keyboard and at 320 px.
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
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const asked = async () => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === "connections.status");

const app = (id: string, live: string, more = {}) => ({ id, config: "installed", live, live_why: "", needs_auth: false, disabled: false, ...more });
const SEED = {
  messengers: { ago: 180, rows: [{ id: "slack", status: "connected", reason: "" }, { id: "discord", status: "failed", reason: "discord_token_rejected" }] },
  apps: { ago: 180, rows: [app("notion", "connected"), app("linear", "failed", { needs_auth: true }), app("deepwiki", "failed"), app("old-tool", "", { config: "disabled" })] },
  models: { rows: [{ id: "openrouter", ok: 1, exhausted: 0, dead: 0, unknown: 0, resets_at: null }, { id: "anthropic", ok: 0, exhausted: 1, dead: 0, unknown: 0, resets_at: 1893456000 }] },
  plugins: { rows: [{ id: "weather", enabled: true, saved: 0, missing: ["WEATHER_API_KEY"], missing_n: 1, optional: [], optional_n: 0 }] },
  managers: { rows: [{ id: "onepassword", name: "1Password", enabled: true, unlocked: true }, { id: "bitwarden", name: "Bitwarden", enabled: true, unlocked: false }] },
};
const OFF = { why: "offline" };

const page_ = (page: Page) => page.getByTestId("connections-page");
async function bots(): Promise<string[]> {
  return ((await mock("bots.list")).bots as { name: string }[]).map((b) => b.name).filter((n) => !n.includes(":"));
}
async function open(page: Page, seed?: object) {
  const names = await bots();
  if (seed) await mock("mock.connections", { bots: { [names[0]]: seed, [names[1]]: { plugins: OFF, managers: OFF } } });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-connections").click();
  await expect(page_(page)).toBeVisible();
  return names;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("what needs you comes first, no service twice, and each has its own view", async ({ page }) => {
  await open(page, SEED);
  const needs = page.getByTestId("cn-g-needs");
  await expect(needs.getByTestId("cn-row")).toHaveCount(5); // with GitHub: the mock's gh has no account
  await expect(needs).toContainText("Discord");
  await expect(page.getByTestId("cn-g-apps")).not.toContainText("Linear");
  const keys = await page.locator("[data-service]").evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.service));
  expect(new Set(keys).size).toBe(keys.length);
  await page.locator('[data-service="apps:linear"]').click();
  await expect(page.getByTestId("cn-detail")).toContainText("The service refused the saved sign-in.");
  await expect(page.getByTestId("cn-go")).toHaveText(["Open Apps", "Apps and keys of Kami"]);
  await page.getByTestId("cn-go").first().click();
  await expect(page.getByTestId("connections-page")).toHaveCount(0);
});

test("by keyboard: / finds, arrows move, Enter opens, Escape comes back to the row", async ({ page }) => {
  await open(page, SEED);
  const slack = page.locator('[data-service="messengers:slack"]');
  await expect(slack).toBeVisible();
  await page.keyboard.press("/"); // the focus is still on the page's name in the list
  await expect(page.getByTestId("cn-search")).toBeFocused();
  await page.keyboard.type("slack");
  await expect(page.getByTestId("cn-row")).toHaveCount(1);
  await page.keyboard.press("ArrowDown");
  await expect(slack).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("cn-detail")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(slack).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("cn-search")).toHaveValue("");
});

test("one source that hangs or fails leaves the rest, and nothing that starts a bot is asked", async ({ page }) => {
  await mock("mock.calls");
  const names = await open(page, { ...SEED, apps: { hang: true }, plugins: { why: "timeout" } });
  await expect(page.locator('[data-service="messengers:slack"]')).toBeVisible();
  await expect(page.locator('[data-service="managers:onepassword"]')).toBeVisible();
  await expect(page.locator('[data-service="plugins:"]')).toContainText("Not checked");
  await expect.poll(async () => new Set((await asked()).map((c) => `${c.params.bot}/${c.params.source}`)).size).toBe(names.length * 5);
  const got = await asked();
  expect(got.every((c) => !c.params.fresh)).toBe(true);
});

test("Check again asks again for the picked bot, and an empty one says so", async ({ page }) => {
  const names = await open(page, SEED);
  await expect(page.locator('[data-service="apps:notion"]')).toBeVisible();
  await page.getByTestId("cn-bot").selectOption(names[0]);
  await page.getByTestId("cn-again").click();
  await expect.poll(async () => (await asked()).filter((c) => c.params.fresh).map((c) => c.params.bot)).toEqual(Array(5).fill(names[0]));
});

test("coming back from Accounts shows what changed there, Claude Code and Codex included", async ({ page }) => {
  await page.addInitScript(() => {
    const st = (logged_in: boolean) => ({ logged_in, email: null, plan: null, method: null });
    const w = window as any;
    w.__logins = { "claude:default": st(true), "codex:default": st(false), "codex:work": st(false) };
    w.__omherAccountHost = {
      canSignIn: true,
      clis: async () => ({ claude: true, codex: true, pi: false, omp: false, grok: false, gemini: false }),
      status: async (cli: string, account: string) => {
        if (cli === "codex" && account === "default") w.__asked = (w.__asked ?? 0) + 1;
        return w.__logins[`${cli}:${account}`] ?? null;
      },
      signIn: async () => 1,
      cancel: async () => {},
    };
    w.__omherTasks = { gh: { accounts: [{ host: "github.com", login: "octocat", active: true, state: "error", why: "unreachable", scopes: [] }] } };
  });
  const names = await open(page, { ...SEED, models: { hang: true } });
  const agents = page.locator(".svc-agents");
  await expect(agents).toContainText("Claude Code · Connected");
  await expect(agents).toContainText("Codex · Sign-in needed");
  const github = page.locator('[data-service="code:github:octocat@github.com"]');
  await expect(github).toContainText("Not checked"); // offline is no fault
  await expect(page.getByTestId("cn-g-needs")).not.toContainText("GitHub");
  await expect(page.locator('[data-service="models:openrouter"]')).toHaveCount(0);

  // the person opens Accounts, and signs in in a terminal once Accounts has read the logins
  const askedCodex = () => page.evaluate(() => (window as any).__asked as number);
  const before = await askedCodex();
  await page.getByTestId("cn-accounts").click();
  await page.getByTestId("settings-page-accounts").waitFor();
  await expect.poll(askedCodex).toBeGreaterThan(before);
  await page.evaluate(() => {
    const w = window as any;
    w.__logins["codex:default"] = { logged_in: true, email: null, plan: null, method: null };
    w.__omherTasks.gh.accounts[0] = { ...w.__omherTasks.gh.accounts[0], state: "success", why: "" };
  });
  await mock("mock.connections", { bots: { [names[0]]: SEED } });
  await page.getByTestId("settings-nav-connections").click();
  await expect(github).toContainText("Connected");
  await expect(page.locator('[data-service="models:openrouter"]')).toBeVisible(); // the read that hung before is asked again
  await expect(agents).toContainText("Codex · Connected");
  // Check again asks the coding agents too
  await page.evaluate(() => void ((window as any).__logins["codex:default"] = { logged_in: false, email: null, plan: null, method: null }));
  await page.getByTestId("cn-again").click();
  await expect(agents).toContainText("Codex · Sign-in needed");
  const models = async () => (await asked()).filter((c) => c.params.source === "models" && c.params.bot === names[1]).map((c) => !!c.params.fresh);
  await expect.poll(models).toEqual([false, true, true]); // Hermes may have borrowed that sign-in
});

test("only the open page is selected in the Settings list", async ({ page }) => {
  await open(page, SEED);
  await page.mouse.move(700, 20);
  await expect(page.locator(".st-nav button[aria-current]")).toHaveText(["Connections"]);
  const lit = () => page.locator(".st-nav button").evaluateAll((els) => els.filter((e) => getComputedStyle(e).backgroundColor !== "rgba(0, 0, 0, 0)").map((e) => e.textContent));
  await expect.poll(lit).toEqual(["Connections"]); // the page before fades out over 140 ms
});

test("Settings search finds the page", async ({ page }) => {
  await open(page, SEED);
  await page.getByTestId("settings-search").fill("connections");
  await expect(page.getByTestId("settings-result").first()).toContainText("Connections");
});

for (const lang of ["en", "ko", "ja", "zh"]) {
  test(`320 px holds the list and a service in ${lang}`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
    await open(page, SEED);
    await expect(page.locator('[data-service="apps:linear"]')).toBeVisible();
    // the page itself at 320 px: the desktop window never gets this narrow, its columns can
    await page.addStyleTag({ content: ".svc{width:320px!important}" });
    const fits = () => page_(page).evaluate((el) => [el, ...el.querySelectorAll("*")].every((n) => n.getBoundingClientRect().right <= el.getBoundingClientRect().right + 0.5));
    expect(await fits()).toBe(true);
    await page.locator('[data-service="plugins:weather"]').click();
    expect(await fits()).toBe(true);
  });
}
