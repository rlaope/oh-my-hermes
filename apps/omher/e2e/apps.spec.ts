// Apps (src/apps, BOUNDARY rule 41), against the mock bridge: one bot's view of Hermes' MCP catalog and its
// integration skills, grouped by tier, each with its state; Connect, Sign in and Remove send `apps.install`,
// `apps.login` and `apps.remove` with the bot and the catalog name only; Hermes' own words when a run did not work; the
// terminal command up front for an app whose install only a terminal can answer; a run's end never paints another bot.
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

type Call = { op: string; params: Record<string, unknown> };
const calls = async (prefix: string): Promise<Call[]> =>
  ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op.startsWith(prefix));

async function openApps(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("apps-sec-work")).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("lists the catalog and the skills by tier, each with the bot's state", async ({ page }) => {
  await openApps(page);
  await expect(page.getByTestId("nav-apps")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("apps-scope")).toContainText("Kami's apps");
  for (const tier of ["work", "ops", "more"]) await expect(page.getByTestId(`apps-sec-${tier}`)).toBeVisible();
  const state = (name: string) => page.getByTestId(`app-state-${name}`);
  await expect(state("linear")).toHaveText("Added, not checked");
  await expect(state("figma")).toHaveText("Needs sign-in");
  await expect(state("datadog")).toHaveText("Turned off");
  await expect(state("notion")).toHaveText("Not connected");
  await expect(state("google-workspace")).toHaveText("Installed");
  await expect(state("obsidian")).toHaveText("Turned off");
  await expect(state("himalaya")).toHaveText("Ships with Hermes");
  // the tiers: Jira and Confluence among the work apps, Datadog under ops and data, Wolfram under the rest
  await expect(page.getByTestId("apps-sec-work").getByTestId("app-card-atlassian")).toContainText("Jira and Confluence");
  await expect(page.getByTestId("apps-sec-ops").getByTestId("app-card-datadog")).toBeVisible();
  await expect(page.getByTestId("apps-sec-more").getByTestId("app-card-wolfram")).toBeVisible();
  // a skill shows its state and offers no button; an app offers only what its state allows
  await expect(page.getByTestId("app-card-google-workspace").getByRole("button")).toHaveCount(0);
  await expect(page.getByTestId("app-card-linear").getByRole("button")).toHaveText(["Sign in again", "Remove"]);
  await expect(page.getByTestId("app-card-datadog").getByRole("button")).toHaveText(["Remove"]);
  await expect(page.getByTestId("app-card-deepwiki").getByRole("button")).toHaveText(["Connect"]);
  // search keeps the cards whose name, title or text has it
  await page.getByTestId("apps-search").fill("jira");
  await expect(page.getByTestId("app-card-atlassian")).toBeVisible();
  await expect(page.getByTestId("app-card-notion")).toHaveCount(0);
  expect((await calls("apps.")).map((c) => [c.op, c.params])).toEqual([["apps.list", { bot: "kami" }]]);
});

test("Connect then Sign in run the bot's own install and login with the catalog name, and say what changed", async ({ page }) => {
  await openApps(page);
  await page.getByTestId("app-install-notion").click();
  await expect(page.getByTestId("app-install-notion")).toHaveText("Connecting…");
  await expect(page.getByTestId("app-install-notion")).toBeDisabled();
  await expect(page.getByTestId("app-install-deepwiki")).toBeDisabled(); // one run at a time
  await expect(page.getByTestId("apps-result")).toHaveText("Notion is added to Kami. Sign in to finish.");
  await expect(page.getByTestId("app-state-notion")).toHaveText("Needs sign-in");
  await page.getByTestId("app-login-notion").click();
  await expect(page.getByTestId("apps-signing")).toContainText("Finish signing in to Notion in the browser page Hermes opened");
  await expect(page.getByTestId("apps-result")).toContainText("Kami is signed in to Notion");
  await expect(page.getByTestId("apps-result")).toContainText("/reload-mcp");
  await expect(page.getByTestId("app-state-notion")).toHaveText("Added, not checked");
  await expect(page.getByTestId("app-login-notion")).toHaveText("Sign in again");
  // an app with no sign-in: Connect alone, and the line says when the bot gets its tools
  await page.getByTestId("app-install-deepwiki").click();
  await expect(page.getByTestId("apps-result")).toContainText("DeepWiki is added to Kami. New chats get its tools within about a minute");
  const sent = (await calls("apps.")).filter((c) => c.op !== "apps.list").map((c) => [c.op, c.params]);
  expect(sent).toEqual([
    ["apps.install", { bot: "kami", name: "notion" }],
    ["apps.login", { bot: "kami", name: "notion" }],
    ["apps.install", { bot: "kami", name: "deepwiki" }],
  ]);
});

test("Remove asks first; a run that did not work shows Hermes' own words; a value it asks for points to the terminal", async ({ page }) => {
  await openApps(page);
  await page.getByTestId("app-remove-linear").click();
  await expect(page.getByRole("alertdialog")).toContainText("Remove Linear from Kami?");
  expect((await calls("apps.remove")).length).toBe(0);
  await page.getByTestId("app-confirm-remove").click();
  await expect(page.getByTestId("apps-result")).toHaveText("Linear is removed from Kami.");
  await expect(page.getByTestId("app-state-linear")).toHaveText("Not connected");
  expect((await calls("apps.remove")).map((c) => c.params)).toEqual([{ bot: "kami", name: "linear" }]);

  await mock("mock.appsNext", { verb: "login", line: "✗ Authentication failed: access_denied" });
  await page.getByTestId("app-login-figma").click();
  await expect(page.getByTestId("apps-result")).toHaveText("✗ Authentication failed: access_denied");
  await expect(page.getByTestId("apps-result")).toHaveAttribute("role", "alert");
  await expect(page.getByTestId("app-state-figma")).toHaveText("Needs sign-in");

  // Asana's install asks for a client id Hermes never reads from .env: no Connect, the command up front
  const asana = page.getByTestId("app-card-asana");
  await expect(asana).toContainText("Asks for ASANA_CLIENT_ID, ASANA_CLIENT_SECRET");
  await expect(asana).toContainText("only in a terminal");
  await expect(page.getByTestId("app-install-asana")).toHaveCount(0);
  await expect(page.getByTestId("app-cmd-asana")).toHaveText(/hermes -p kami mcp install asana/);
  await expect(page.getByTestId("app-open-terminal-asana")).toBeVisible();
  expect((await calls("apps.install")).length).toBe(0);
});

test("Sign in again asks first and says the current sign-in is dropped", async ({ page }) => {
  await openApps(page);
  await page.getByTestId("app-login-linear").click();
  await expect(page.getByRole("alertdialog")).toContainText("Hermes drops the current sign-in first");
  expect((await calls("apps.login")).length).toBe(0);
  await page.getByTestId("app-confirm-login").click();
  await expect(page.getByTestId("apps-result")).toContainText("Kami is signed in to Linear");
  expect((await calls("apps.login")).map((c) => c.params)).toEqual([{ bot: "kami", name: "linear" }]);
});

test("a run that ends while the page shows another bot leaves that bot's cards alone", async ({ page }) => {
  await openApps(page);
  await mock("mock.appsDelay", { verb: "login", ms: 800 });
  // Kami's reload after its run is held until the test lets it go, so the order below is fixed, not timed
  await mock("mock.appsHold", { bot: "kami" });
  await page.getByTestId("app-login-figma").click(); // Kami's Figma needs a sign-in: no confirm
  await expect(page.getByTestId("apps-signing")).toBeVisible();
  await page.getByTestId("apps-scope").click();
  await page.getByTestId("apps-scope-friren").click();
  await expect(page.getByTestId("apps-scope")).toContainText("Friren's apps");
  await expect(page.getByTestId("app-state-figma")).toHaveText("Not connected");
  // Friren is not busy: its buttons work while Kami's sign-in runs, and no sign-in note is shown for it
  await expect(page.getByTestId("app-install-linear")).toBeEnabled();
  await expect(page.getByTestId("apps-signing")).toHaveCount(0);
  // Kami's run has ended and its reload is waiting at the bridge; let it land
  await expect.poll(async () => (await calls("apps.list")).filter((c) => c.params.bot === "kami").length, { timeout: 5000 }).toBe(2);
  expect((await mock("mock.appsRelease", { bot: "kami" })).arrived).toBe(true);
  // a Friren request sent after the release answers after Kami's list on the same socket: once its line shows, the page
  // has handled Kami's list, and Friren's states and buttons are still Friren's
  await page.getByTestId("app-install-linear").click();
  await expect(page.getByTestId("apps-result")).toHaveText("Linear is added to Friren. Sign in to finish.");
  await expect(page.getByTestId("app-state-figma")).toHaveText("Not connected");
  await expect(page.getByTestId("app-state-datadog")).toHaveText("Not connected"); // Kami's is turned off
  await expect(page.getByTestId("app-install-figma")).toBeEnabled();
  await expect(page.getByTestId("app-card-google-workspace")).toHaveCount(0); // a Kami-only skill
  // back on Kami: its own result and state
  await page.getByTestId("apps-scope").click();
  await page.getByTestId("apps-scope-kami").click();
  await expect(page.getByTestId("app-state-figma")).toHaveText("Added, not checked");
  await expect(page.getByTestId("apps-result")).toContainText("Kami is signed in to Figma");
});

test("the scope chip switches bots; another bot starts with nothing connected", async ({ page }) => {
  await openApps(page);
  await page.getByTestId("apps-scope").click();
  await page.getByTestId("apps-scope-friren").click();
  await expect(page.getByTestId("apps-scope")).toContainText("Friren's apps");
  await expect(page.getByTestId("app-state-linear")).toHaveText("Not connected");
  await expect(page.getByTestId("app-card-google-workspace")).toHaveCount(0);
  await page.getByTestId("app-install-linear").click();
  await expect(page.getByTestId("apps-result")).toHaveText("Linear is added to Friren. Sign in to finish.");
  expect((await calls("apps.install")).map((c) => c.params)).toEqual([{ bot: "friren", name: "linear" }]);
});

test("the page translates (ko) with no raw keys", async ({ page }) => {
  await openApps(page);
  await page.evaluate(() => localStorage.setItem("omher.lang", "ko"));
  await page.reload();
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("apps-sec-work")).toContainText("업무 앱");
  await expect(page.getByTestId("app-state-linear")).toHaveText("추가됨 · 확인 안 함");
  await expect(page.getByTestId("apps")).not.toContainText("apps.");
});

test("a Hermes without a catalog: the bot's own servers with their state, Sign in and Remove, and how to add one", async ({ page }) => {
  await mock("mock.appsNoCatalog");
  await mock("mock.apps", { bot: "kami", name: "team-wiki", state: "installed" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-apps").click();
  const own = page.getByTestId("apps-sec-live-mcp");
  await expect(own.getByTestId("app-state-team-wiki")).toHaveText("Added, not checked");
  await expect(own.getByTestId("app-state-figma")).toHaveText("Needs sign-in");
  await expect(own.getByTestId("app-state-datadog")).toHaveText("Turned off");
  await expect(page.getByTestId("apps-add-cmd")).toHaveText(/hermes -p kami mcp add NAME --url ADDRESS/);
  await expect(page.getByTestId("apps")).not.toContainText("Update Hermes");
  await expect(page.getByTestId("app-install-notion")).toHaveCount(0);
  await page.getByTestId("app-login-figma").click();
  await expect(page.getByTestId("apps-result")).toContainText("Kami is signed in to figma");
  await page.getByTestId("app-remove-team-wiki").click();
  await page.getByTestId("app-confirm-remove").click();
  await expect(page.getByTestId("apps-result")).toHaveText("team-wiki is removed from Kami.");
  await expect(page.getByTestId("app-card-team-wiki")).toHaveCount(0);
  // a bot with none: said plainly, with the same way to add one
  await page.getByTestId("apps-scope").click();
  await page.getByTestId("apps-scope-friren").click();
  await expect(page.getByTestId("apps-none")).toHaveText("Friren has no apps yet.");
  await expect(page.getByTestId("apps-add-cmd")).toContainText("hermes -p friren mcp add");
  // or with a key, in Settings › Connections, for the same bot
  await page.getByTestId("apps-add-key").click();
  await expect(page.getByTestId("app-keys-view")).toContainText("Apps and keys of Friren");
});

test("two servers whose names read alike: Remove names the config entry and what it cannot undo; the keyboard keeps its place", async ({ page }) => {
  await mock("mock.appsNoCatalog");
  await mock("mock.apps", { bot: "kami", name: "team-wiki", state: "installed" });
  await mock("mock.apps", { bot: "kami", name: "team_wiki", state: "installed" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("app-name-team-wiki")).toHaveText("team-wiki");
  await expect(page.getByTestId("app-name-team_wiki")).toHaveText("team_wiki");
  const remove = page.getByRole("button", { name: "Remove · team_wiki", exact: true });
  const ask = page.getByRole("alertdialog");
  await remove.focus();
  await page.keyboard.press("Enter");
  await expect(ask).toContainText("Remove team_wiki from Kami?");
  await expect(ask).toContainText("omher cannot bring the entry back");
  await expect(ask).toContainText("stays in the bot's .env");
  await page.screenshot({ path: test.info().outputPath("remove-own.png") });
  // Cancel has the focus, so Enter never removes; closing gives the focus back to Remove
  await expect(ask.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(ask).toHaveCount(0);
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Escape");
  await expect(ask).toHaveCount(0);
  await expect(remove).toBeFocused();
  expect((await calls("apps.remove")).length).toBe(0);
  await page.keyboard.press("Enter");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("app-card-team_wiki")).toBeFocused();
  await expect(page.getByTestId("app-card-team_wiki")).toHaveCount(0);
  await expect(page.getByTestId("apps-result")).toHaveText("team_wiki is removed from Kami.");
  await expect(page.getByTestId("apps-result")).toBeFocused(); // its card is gone
  await expect(page.getByTestId("app-card-team-wiki")).toBeVisible();
  expect((await calls("apps.remove")).map((c) => c.params)).toEqual([{ bot: "kami", name: "team_wiki" }]);
});

test("after a sign-in the gateway's old refusal is set aside only until the next Reload or Test, and Test stays", async ({ page }) => {
  const rejected = { transport: "http", tools: 0, connected: false, disabled: false, needs_auth: true, status: "failed", source: "config", plugin: null, description: "", auth: "oauth", oauth_tokens_present: true, env_keys: [] };
  await mock("mock.mcp", { supported: true, servers: { kami: [{ ...rejected, name: "figma" }, { ...rejected, name: "linear" }] }, probes: {} });
  await openApps(page);
  const state = page.getByTestId("app-state-figma");
  await expect(state).toHaveText("Needs sign-in");
  for (const again of ["apps-mcp-reload", "mcp-test-figma"]) {
    await page.getByTestId("app-login-figma").click();
    await expect(page.getByTestId("apps-result")).toContainText("Kami is signed in to Figma");
    await expect(state).toHaveText("Added, not checked");
    await expect(page.getByTestId("mcp-test-figma")).toBeVisible();
    // another server's test asks the gateway nothing about this one
    await page.getByTestId("mcp-test-linear").click();
    await expect(page.getByTestId("mcp-probe-linear")).toBeVisible();
    await expect(state).toHaveText("Added, not checked");
    await page.getByTestId(again).click();
    await expect(state).toHaveText("Needs sign-in");
  }
});

test("servers omher cannot name are counted, never called no apps; one with only an address shows its sign-in command", async ({ page }) => {
  await mock("mock.appsNoCatalog");
  await mock("mock.appsHidden", { n: 1 });
  await mock("mock.apps", { bot: "kami", name: "wiki", state: "installed", row: { auth: "none", login_cmd: true } });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("app-cmd-wiki")).toHaveText(/hermes -p kami mcp login wiki/);
  await expect(page.getByTestId("app-login-wiki")).toHaveCount(0);
  await expect(page.getByTestId("apps-hidden")).toHaveText("Kami's config has servers omher does not show, because it cannot use their names: 1.");
  await page.screenshot({ path: test.info().outputPath("hidden-and-command.png") });
  await page.getByTestId("apps-scope").click();
  await page.getByTestId("apps-scope-friren").click();
  await expect(page.getByTestId("apps-hidden")).toContainText("Friren's config");
  await expect(page.getByTestId("apps-none")).toHaveCount(0);
});

test("a failed server keeps its own state beside one whose name only reads like it, which is counted", async ({ page }) => {
  // what the bridge sends for `linear` (failed), `linear ` in the config and `linear ` from a plugin (both connected)
  await mock("mock.appsNoCatalog");
  await mock("mock.appsHidden", { n: 1 });
  const failed = { name: "linear", transport: "http", tools: 0, connected: false, disabled: false, needs_auth: false, status: "failed", source: "config", plugin: null, description: "", auth: "oauth", oauth_tokens_present: true, env_keys: [] };
  await mock("mock.mcp", { supported: true, servers: { kami: [failed] }, probes: {}, hidden: 1 });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("mcp-live-status-linear")).toHaveText("Failed");
  await expect(page.getByTestId("app-card-linear")).not.toContainText("Connected");
  await expect(page.getByTestId("apps-hidden")).toContainText("cannot use their names: 2.");
});

test("a plugin's server says the plugin manages it and opens Plugins for that bot", async ({ page }) => {
  await mock("mock.mcp", {
    supported: true,
    servers: { kami: [{ name: "wiki", transport: "http", tools: 0, connected: false, disabled: false, needs_auth: true, status: "failed", source: "plugin", plugin: "team-wiki", description: "", auth: "oauth", oauth_tokens_present: true, env_keys: [] }] },
    probes: {},
  });
  await openApps(page);
  await expect(page.getByTestId("mcp-plugin-note-wiki")).toHaveText("The team-wiki plugin manages this server. Turn it off or remove it in Plugins.");
  await expect(page.getByTestId("app-cmd-wiki")).toHaveText(/hermes -p kami mcp login wiki/);
  await page.screenshot({ path: test.info().outputPath("plugin-server.png") });
  await page.getByTestId("mcp-plugins-wiki").click();
  await expect(page.getByTestId("plugins")).toBeVisible();
});
