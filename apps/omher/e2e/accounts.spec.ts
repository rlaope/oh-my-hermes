// Settings › Accounts: the coding-CLI logins on this computer that sessions start with. The page reads
// accounts.list from the (mock) bridge and asks the desktop app for what only it knows: which CLIs are here,
// each CLI's own login status, and the CLI's own sign-in. A plain browser has no app, so these tests inject a
// stand-in (`window.__omherAccountHost`) that records calls and lets the test finish or cancel a sign-in.
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS_DIR || join(dirname(fileURLToPath(import.meta.url)), "__shots__");

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "a1") res(msg);
    };
    ws.send(JSON.stringify({ id: "a1", op, ...params }));
  });
  ws.close();
  return reply.result;
}
const callsOf = async (op: string) =>
  ((await mock("mock.calls")).calls as { op: string; params: Record<string, unknown> }[]).filter((c) => c.op === op);

/** The desktop app's part, as the Rust commands answer it: claude/codex/pi on this computer, Claude signed in
 *  (`claude auth status --json` -> owner@example.com, max_20x), every sign-in recorded and held open. */
function installHost() {
  type Ev = { kind: "line"; text: string } | { kind: "exit"; code: number | null };
  const w = window as any;
  w.__acct = { signIns: [] as { cli: string; account: string }[], cancels: [] as number[], status: {} as Record<string, unknown>, live: {} as Record<number, (e: Ev) => void>, asked: [] as string[] };
  w.__acct.status["claude:default"] = { logged_in: true, email: "owner@example.com", plan: "max_20x", method: "claude.ai" };
  w.__acct.status["codex:default"] = { logged_in: true, email: null, plan: null, method: "chatgpt" };
  w.__acct.status["codex:work"] = { logged_in: true, email: null, plan: null, method: "chatgpt" };
  w.__omherAccountHost = {
    canSignIn: true,
    clis: async () => ({ claude: true, codex: true, pi: true, omp: false, grok: false, gemini: false }),
    status: async (cli: string, account: string) => {
      w.__acct.asked.push(`${cli}:${account}`);
      return w.__acct.status[`${cli}:${account}`] ?? (cli === "claude" ? { logged_in: false, email: null, plan: null, method: "none" } : null);
    },
    signIn: async (cli: string, account: string, on: (e: Ev) => void) => {
      const n = w.__acct.signIns.push({ cli, account });
      w.__acct.live[n] = on;
      setTimeout(() => on({ kind: "line", text: "Opening browser to sign in…" }), 0);
      return n;
    },
    cancel: async (n: number) => {
      w.__acct.cancels.push(n);
      w.__acct.live[n]?.({ kind: "exit", code: null });
    },
  };
  /** The CLI's sign-in finished in the browser (`email`) or was closed without one (null). */
  w.__finishSignIn = (n: number, email: string | null) => {
    const s = w.__acct.signIns[n - 1];
    if (email) w.__acct.status[`${s.cli}:${s.account}`] = { logged_in: true, email, plan: "pro", method: "claude.ai" };
    w.__acct.live[n]?.({ kind: "exit", code: email ? 0 : 1 });
  };
}

async function openAccounts(page: Page, theme: "dark" | "light" = "dark", expiresIn?: Record<string, number>) {
  await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
  await page.addInitScript(installHost);
  // `loginExpiresAt` of a CLI's status, this many hours from now
  if (expiresIn)
    await page.addInitScript((e: Record<string, number>) => {
      const st = (window as any).__acct.status;
      for (const [k, h] of Object.entries(e)) st[k] = { ...st[k], login_expires_at: new Date(Date.now() + h * 3600_000).toISOString() };
    }, expiresIn);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("me").click();
  await expect(page.getByTestId("accounts-page")).toBeVisible();
}

const row = (page: Page, cli: string, id: string) => page.getByTestId(`accounts-${cli}`).locator(`[data-testid=account-row][data-id="${id}"]`);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the user row opens Accounts: one plain header line, CLIs on this computer only", async ({ page }) => {
  await openAccounts(page);
  await expect(page.getByTestId("settings-nav-accounts")).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".st-nav button").first()).toHaveText("Accounts");
  await expect(page.getByTestId("me")).toHaveClass(/\bon\b/);
  await expect(page.getByTestId("accounts-lead")).toHaveText("Logins omher uses when it runs Claude Code, Codex or pi for you. Bots are set up under Bots.");
  // the coding CLIs found here, then the GitHub accounts Tasks › Me reads as (GithubAccounts.tsx)
  await expect(page.locator(".acc-g")).toHaveCount(4);
  await expect(page.locator(".acc-g .acc-gh b")).toHaveText(["Claude Code", "Codex", "pi", "GitHub"]);
  await expect(page.getByTestId("accounts-missing")).toHaveText("Not on this computer: oh-my-pi, Grok, Gemini CLI.");
  // "Bots" in the header line opens Settings › Bots
  await page.getByTestId("accounts-to-bots").click();
  await expect(page.getByTestId("settings-nav-bots")).toHaveAttribute("aria-current", "page");
  await page.getByTestId("settings-nav-accounts").click();
  const text = await page.getByTestId("accounts-page").innerText();
  for (const gone of ["Stack your logins", "fill-first", "config.yaml", "secret-key", "CPA ", "management"]) expect(text).not.toContain(gone);
});

test("This computer: Claude's own login from its status: email, then source · plan; no In use with one login; CPA logins listed read-only", async ({ page }) => {
  await openAccounts(page);
  const me = row(page, "claude", "default");
  await expect(me.locator(".acc-n")).toHaveText("owner@example.com");
  await expect(me.locator(".acc-sub")).toHaveText("This computer · also in CLIProxyAPI · Max 20x");
  await expect(me.getByTestId("account-plan")).toHaveText("Max 20x");
  // the only Claude login: nothing to choose between, so no "In use"
  await expect(me.getByTestId("account-pill")).toHaveCount(0);
  await expect(me).toHaveAttribute("data-in-use", "true");
  await expect(page.getByTestId("accounts-claude").getByTestId("accounts-also")).toHaveText(
    "5 logins come from CLIProxyAPI, which signs in and switches them itself. The ones only it holds are read-only here, and nothing on this computer records their usage.",
  );
  await expect(page.getByTestId("accounts-also")).toHaveCount(1);
  // Codex: usage ring with a plain tooltip; only one In use per CLI
  const codex = row(page, "codex", "default");
  await expect(codex.getByTestId("account-usage")).toHaveAttribute("title", /^5-hour limit: 73% used · resets [^\n]+\nWeekly limit: 60% used · resets /);
  // no email known: "This computer" is the title, and the subtitle is source · plan like every other CLI
  await expect(codex.locator(".acc-n")).toHaveText("This computer");
  await expect(codex.locator(".acc-sub")).toContainText("ChatGPT login · Pro · 5-hour limit: 73% used · resets");
  await expect(page.getByTestId("accounts-codex").getByTestId("account-pill")).toHaveText(["In use"]);
  // one switch per CLI with more than one login, with its sentence
  await expect(page.getByTestId("autoswitch-codex")).toHaveAttribute("role", "switch");
  await expect(page.getByTestId("autoswitch-row-codex")).toContainText("When this account reaches the level below, new sessions use the next one with room.");
  await expect(page.getByTestId("autoswitch-claude")).toHaveCount(0);
  // + Add account only where omher can run the CLI's own sign-in
  await expect(page.getByTestId("add-account-claude")).toBeVisible();
  await expect(page.getByTestId("add-account-codex")).toBeVisible();
  await expect(page.getByTestId("add-account-pi")).toBeDisabled();
  await expect(page.getByTestId("add-account-pi")).toContainText("Soon");
  const html = await page.content();
  for (const k of ["access_token", "refresh_token", "id_token", "api_key", "OPENAI_API_KEY"]) expect(html).not.toContain(k);
});

test("all five Claude logins: CLIProxyAPI's other four as read-only rows, no menu, pill, ring or switch", async ({ page }) => {
  await openAccounts(page);
  const g = page.getByTestId("accounts-claude");
  await expect(g.getByTestId("account-row")).toHaveCount(5);
  await expect(g.locator(".acc-n")).toHaveText(["owner@example.com", "ana@example.com", "ben@example.com", "cho@example.com", "team@example.org"]);
  const cpa = g.locator('[data-testid=account-row][data-source="cpa"]');
  await expect(cpa).toHaveCount(4);
  await expect(cpa.first().locator(".acc-sub")).toHaveText("CLIProxyAPI · No usage record on this computer");
  await expect(cpa.getByTestId("account-menu")).toHaveCount(0);
  await expect(cpa.getByTestId("account-pill")).toHaveCount(0);
  await expect(cpa.locator(".usage-ring")).toHaveCount(0);
  await expect(cpa.first()).toHaveAttribute("data-in-use", "false");
  // only one login omher can start a session with: still no In use and no auto-switch for Claude
  await expect(g.getByTestId("account-pill")).toHaveCount(0);
  await expect(page.getByTestId("autoswitch-claude")).toHaveCount(0);
  // the desktop app is never asked about a CLIProxyAPI login (no folder, no CLI to ask)
  await expect.poll(() => page.evaluate(() => [...new Set((window as any).__acct.asked.filter((k: string) => k.startsWith("claude:")))])).toEqual(["claude:default"]);
  const html = await page.content();
  for (const k of ["access_token", "refresh_token", "auth-dir", ".cli-proxy-api"]) expect(html).not.toContain(k);
});

test("the lines under each group keep one 8px rhythm", async ({ page }) => {
  await openAccounts(page);
  const gaps = await page.getByTestId("accounts-page").evaluate((p) => {
    const out: [string, number][] = [];
    for (const el of p.querySelectorAll(".acc-auto, .acc-also, .acc-msg, .acc-foot")) {
      const prev = el.previousElementSibling as HTMLElement | null;
      if (!prev) continue;
      out.push([el.className, Math.round(el.getBoundingClientRect().top - prev.getBoundingClientRect().bottom)]);
    }
    return out;
  });
  expect(gaps.length).toBeGreaterThanOrEqual(4);
  for (const [cls, gap] of gaps) expect(gap, cls).toBe(8);
});

test("two left edges: page lines on the card's edge, each CLI's heading, names and lines on the rows' text column", async ({ page }) => {
  await openAccounts(page);
  const x = await page.getByTestId("accounts-page").evaluate((p) => {
    const left = (sel: string, root: Element = p) => Math.round(root.querySelector(sel)!.getBoundingClientRect().left * 2) / 2;
    const g = p.querySelector("[data-testid=accounts-claude]")!;
    const ring = g.querySelector(".acc-row .acc-ring")!.getBoundingClientRect();
    const head = g.querySelector(".acc-gh-i")!.getBoundingClientRect();
    return {
      title: left(".st-gh"), lead: left(".acc-lead"), card: left(".st-grp"), missing: left(".acc-missing"),
      gh: left(".acc-gh b", g), name: left(".acc-n", g), also: left(".acc-also", g), add: left(".acc-addbtn", g),
      ring: ring.left + ring.width / 2, headMark: head.left + head.width / 2,
    };
  });
  for (const k of ["title", "lead", "missing"] as const) expect(x[k], k).toBe(x.card);
  expect(x.gh, "heading name vs row name").toBe(x.name);
  expect(Math.abs(x.headMark - x.ring), "heading mark vs row mark").toBeLessThanOrEqual(0.5);
  expect(x.also, "Also found vs row names").toBe(x.name);
  // + Add account's text (inside its 6px hover padding) on the names' column
  expect(Math.abs(x.add + 6 - x.name), "+ Add account vs row names").toBeLessThanOrEqual(0.5);
});

test("+ Add account runs the CLI's own sign-in; when it ends signed in, the row shows the email and plan", async ({ page }) => {
  await openAccounts(page);
  const g = page.getByTestId("accounts-claude");
  await g.getByTestId("add-account-claude").click();
  await g.getByTestId("add-label-claude").fill("Work");
  await g.getByTestId("add-confirm-claude").click();
  await expect(g.getByTestId("signin-panel")).toContainText("Finish signing in to Claude Code in your browser.");
  await expect(g.getByTestId("signin-lines")).toHaveText("Opening browser to sign in…");
  expect((await callsOf("accounts.add")).map((c) => c.params)).toEqual([{ cli: "claude", label: "Work" }]);
  expect(await page.evaluate(() => (window as any).__acct.signIns)).toEqual([{ cli: "claude", account: "work" }]);
  // no field anywhere asks for a code, token or key
  await expect(g.locator("input")).toHaveCount(0);

  await mock("mock.accounts", { cli: "claude", signed_in: { id: "work", email: "work@example.com" } });
  await page.evaluate(() => (window as any).__finishSignIn(1, "work@example.com"));
  await expect(g.getByTestId("signin-panel")).toHaveCount(0);
  const work = row(page, "claude", "work");
  await expect(work.getByTestId("account-name")).toContainText("work@example.com");
  await expect(work.getByTestId("account-name")).toContainText("Work · Added in omher");
  await expect(work.getByTestId("account-plan")).toHaveText("Pro");
  await expect(work.getByTestId("account-pill")).toHaveCount(0); // signed in, not in use
  expect(await callsOf("accounts.discard")).toEqual([]);
  await expect(page.getByTestId("autoswitch-claude")).toBeVisible(); // two logins now
});

test("cancelling the sign-in stops it and removes the empty folder", async ({ page }) => {
  await openAccounts(page);
  const g = page.getByTestId("accounts-claude");
  const own = g.locator('[data-testid=account-row]:not([data-source="cpa"])');
  await g.getByTestId("add-account-claude").click();
  await g.getByTestId("add-confirm-claude").click();
  await expect(g.getByTestId("signin-panel")).toBeVisible();
  await expect(own).toHaveCount(2);
  await g.getByTestId("signin-cancel").click();
  await expect(g.getByTestId("signin-panel")).toHaveCount(0);
  await expect(g.getByTestId("accounts-msg")).toHaveText("Sign-in cancelled. Nothing was added.");
  await expect(own).toHaveCount(1);
  expect(await page.evaluate(() => (window as any).__acct.cancels)).toEqual([1]);
  expect((await callsOf("accounts.discard")).map((c) => c.params)).toEqual([{ cli: "claude", account: "account-2" }]);
  // a sign-in the CLI ends without a login (browser closed) cleans up the same way
  await g.getByTestId("add-account-claude").click();
  await g.getByTestId("add-confirm-claude").click();
  await expect(g.getByTestId("signin-panel")).toBeVisible();
  await page.evaluate(() => (window as any).__finishSignIn(2, null));
  await expect(g.getByTestId("signin-panel")).toHaveCount(0);
  await expect(own).toHaveCount(1);
  expect((await callsOf("accounts.discard")).length).toBe(2);
});

test("Use for new sessions moves In use; a name can be set on any row", async ({ page }) => {
  await openAccounts(page);
  await row(page, "codex", "work").getByTestId("account-menu").click();
  await page.getByRole("button", { name: "Use for new sessions" }).click();
  await expect(row(page, "codex", "work").getByTestId("account-pill")).toHaveText("In use");
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveCount(0);
  expect((await callsOf("accounts.set_active")).map((c) => c.params)).toEqual([{ cli: "codex", account: "work" }]);

  await row(page, "claude", "default").getByTestId("account-menu").click();
  await page.getByRole("button", { name: "Add a name…" }).click();
  await page.getByTestId("rename-input").fill("Personal");
  await page.getByTestId("rename-input").press("Enter");
  await expect(row(page, "claude", "default").getByTestId("account-name")).toContainText("Personal · This computer");
  expect((await callsOf("accounts.label")).map((c) => c.params)).toEqual([{ cli: "claude", account: "default", label: "Personal" }]);
});

test("remove asks first; cancel keeps the row, confirm deletes only that account; This computer has no Remove", async ({ page }) => {
  await openAccounts(page);
  const g = page.getByTestId("accounts-codex");
  await row(page, "codex", "work").getByTestId("account-menu").click();
  await page.getByRole("button", { name: "Remove…" }).click();
  await expect(g.getByTestId("remove-confirm")).toContainText("Remove Work from omher?");
  await g.getByTestId("remove-confirm").getByRole("button", { name: "Cancel" }).click();
  await expect(g.getByTestId("account-row")).toHaveCount(2);
  expect(await callsOf("accounts.remove")).toEqual([]);
  await row(page, "codex", "work").getByTestId("account-menu").click();
  await page.getByRole("button", { name: "Remove…" }).click();
  await g.getByTestId("remove-confirm").getByRole("button", { name: "Remove" }).click();
  await expect(g.getByTestId("account-row")).toHaveCount(1);
  expect((await callsOf("accounts.remove")).map((c) => c.params)).toEqual([{ cli: "codex", account: "work" }]);
  await row(page, "codex", "default").getByTestId("account-menu").click();
  await expect(page.getByRole("button", { name: "Remove…" })).toHaveCount(0);
});

test("auto-switch: the in-use account hits its limit → the next one, a toast and one quiet chat line", async ({ page }) => {
  await openAccounts(page);
  await mock("mock.accounts", { limit: "default" });
  await expect(row(page, "codex", "work").getByTestId("account-pill")).toHaveText("In use");
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveText(/^Limited until/);
  const toast = page.getByTestId("accounts-codex").getByTestId("accounts-toast");
  await expect(toast).toHaveText(/^Switched Codex to Work for new sessions \(limit on This computer, resets .+\)$/);
  expect((await callsOf("accounts.set_active")).map((c) => c.params)).toEqual([{ cli: "codex", account: "work", auto: true }]);
  await page.getByTestId("bot-kami").click();
  const line = page.getByTestId("system-line");
  await expect(line).toHaveCount(1);
  await expect(line).toHaveText(/^Switched Codex to Work/);
  expect(await callsOf("chat.send")).toEqual([]);
});

test("switch threshold: 90% by default under Auto-switch, steps 80 to 100 saved per CLI, on the switches' text column", async ({ page }) => {
  await openAccounts(page);
  const seg = page.getByTestId("switchat-codex");
  await expect(seg).toHaveAttribute("role", "radiogroup");
  await expect(seg).toHaveAttribute("aria-label", "Switch Codex at");
  await expect(seg.getByRole("radio")).toHaveText(["80%", "85%", "90%", "95%", "100%"]);
  await expect(seg.getByRole("radio", { checked: true })).toHaveText("90%");
  await expect(page.getByTestId("switchat-row-codex")).toContainText("Moves before the limit, only to an account with at least 5 points more room.");
  const y = async (id: string) => (await page.getByTestId(id).boundingBox())!.y;
  expect(await y("switchat-row-codex")).toBeGreaterThan(await y("autoswitch-row-codex"));
  expect(await y("resetfirst-row-codex")).toBeGreaterThan(await y("switchat-row-codex"));
  const left = (id: string) => page.getByTestId(id).evaluate((r) => Math.round(r.querySelector(".acc-auto-t > b")!.getBoundingClientRect().left));
  expect(await left("switchat-row-codex")).toBe(await left("autoswitch-row-codex"));
  await seg.getByRole("radio", { name: "95%" }).click();
  await expect(seg.getByRole("radio", { checked: true })).toHaveText("95%");
  expect(await page.evaluate(() => localStorage.getItem("omher.switchat"))).toBe('{"codex":95}');
  // Auto-switch off: the threshold cannot be changed
  await page.getByTestId("autoswitch-codex").click();
  await expect(seg.getByRole("radio", { name: "80%" })).toBeDisabled();
});

test("auto-switch at the threshold: the account in use at 92% moves before its limit to one with room, said once", async ({ page }) => {
  await openAccounts(page);
  await mock("mock.accounts", { cli: "codex", usage: { id: "work", windows: [{ label: "5 hours", used_percent: 20, resets_in_min: 200 }] } });
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveText("In use");
  await mock("mock.accounts", { cli: "codex", usage: { id: "default", windows: [{ label: "5 hours", used_percent: 92, resets_in_min: 60 }] } });
  await expect(row(page, "codex", "work").getByTestId("account-pill")).toHaveText("In use");
  // not limited: the line names the level, not a limit
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveCount(0);
  const toast = page.getByTestId("accounts-codex").getByTestId("accounts-toast");
  await expect(toast).toHaveText(/^Switched Codex to Work for new sessions \(This computer at 92%, resets .+\)$/);
  expect((await callsOf("accounts.set_active")).map((c) => c.params)).toEqual([{ cli: "codex", account: "work", auto: true }]);
});

test("auto-switch at the threshold: no account with room keeps the one in use and says so once", async ({ page }) => {
  await openAccounts(page);
  await mock("mock.accounts", { cli: "codex", usage: { id: "work", windows: [{ label: "5 hours", used_percent: 88, resets_in_min: 200 }] } });
  await mock("mock.accounts", { cli: "codex", usage: { id: "default", windows: [{ label: "5 hours", used_percent: 93, resets_in_min: 60 }] } });
  const toast = page.getByTestId("accounts-codex").getByTestId("accounts-toast");
  await expect(toast).toHaveText(/^Codex: no other account has room, so new sessions stay on This computer \(at 93%, resets .+\)$/);
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveText("In use");
  // another read of the same window: no second line. Wait until that read reached the page (the row shows 87%):
  // the no-room check runs on the same read, in the same chain of resolved promises, before the page is looked at
  const reads = (await callsOf("accounts.list")).length;
  await mock("mock.accounts", { cli: "codex", usage: { id: "work", windows: [{ label: "5 hours", used_percent: 87, resets_in_min: 200 }] } });
  await expect.poll(async () => (await callsOf("accounts.list")).length).toBeGreaterThan(reads);
  await expect(row(page, "codex", "work")).toContainText("87% used");
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("system-line")).toHaveCount(1);
  expect(await callsOf("accounts.set_active")).toEqual([]);
});

test("auto-switch off: a limit does not move the account in use", async ({ page }) => {
  await openAccounts(page);
  await page.getByTestId("autoswitch-codex").click();
  await expect(page.getByTestId("autoswitch-codex")).toHaveAttribute("aria-checked", "false");
  await mock("mock.accounts", { limit: "default" });
  await expect(row(page, "codex", "default").getByTestId("account-pill")).toHaveText(/^Limited until/);
  await page.waitForTimeout(300);
  await expect(row(page, "codex", "work").getByTestId("account-pill")).toHaveCount(0);
  expect(await callsOf("accounts.set_active")).toEqual([]);
});

test("login days left: under the row's subtitle, nothing for Codex or a status with no time", async ({ page }) => {
  await openAccounts(page, "dark", { "claude:default": 12 * 24 + 5, "codex:work": 2 * 24 + 23 });
  const me = row(page, "claude", "default");
  await expect(me.getByTestId("account-login-left")).toHaveText("Login: 12 days left");
  await expect(me.getByTestId("account-login-left")).toHaveAttribute("data-soon", "false");
  // Codex logins have no expiry: a time in its status shows nothing
  await expect(row(page, "codex", "work").getByTestId("account-login-left")).toHaveCount(0);
  await expect(row(page, "codex", "default").getByTestId("account-login-left")).toHaveCount(0);
  const html = await page.content();
  for (const k of ["access_token", "refresh_token", "id_token", "api_key", "login_expires_at"]) expect(html).not.toContain(k);
});

test("login days left: red within three days", async ({ page }) => {
  await openAccounts(page, "dark", { "claude:default": 2 * 24 + 23 });
  const me = row(page, "claude", "default").getByTestId("account-login-left");
  await expect(me).toHaveText("Login: 2 days left");
  await expect(me).toHaveAttribute("data-soon", "true");
  // the theme's danger colour, not the muted subtitle grey
  const [red, danger] = await me.evaluate((el) => {
    const probe = document.createElement("span");
    probe.style.color = "var(--danger)";
    el.parentElement!.appendChild(probe);
    const out = [getComputedStyle(el).color, getComputedStyle(probe).color];
    probe.remove();
    return [out[0], out[1]];
  });
  expect(red).toBe(danger);
});

test("login days left: expired past the time", async ({ page }) => {
  await openAccounts(page, "light", { "claude:default": -3 });
  await expect(row(page, "claude", "default").getByTestId("account-login-left")).toHaveText("Login: expired");
});

test("login days left: hours under a day", async ({ page }) => {
  await openAccounts(page, "light", { "claude:default": 5.5 });
  await expect(row(page, "claude", "default").getByTestId("account-login-left")).toHaveText("Login: 5 h left");
  if (process.env.OMHER_SHOTS) {
    for (const theme of ["light", "dark"] as const) {
      if (theme === "dark") {
        await page.evaluate(() => localStorage.setItem("omher.theme", "dark"));
        await page.reload();
        await page.getByTestId("me").click();
      }
      await expect(row(page, "claude", "default").getByTestId("account-login-left")).toBeVisible();
      mkdirSync(process.env.OMHER_SHOTS, { recursive: true });
      await page.mouse.move(5, 5);
      await page.getByTestId("accounts-page").screenshot({ path: join(process.env.OMHER_SHOTS, `accounts-login-left-${theme}.png`), animations: "disabled" });
    }
  }
});

test("screenshots: Accounts in dark and light (T11b)", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  for (const theme of ["dark", "light"] as const) {
    await mock("mock.reset");
    await page.setViewportSize({ width: 1180, height: 820 });
    await openAccounts(page, theme);
    await expect(row(page, "claude", "default").getByTestId("account-plan")).toHaveText("Max 20x");
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `T11b-accounts-${theme}.png`), animations: "disabled" });
    await row(page, "codex", "work").getByTestId("account-menu").click();
    await page.screenshot({ path: join(SHOTS, `T11b-menu-${theme}.png`), animations: "disabled" });
    await page.keyboard.press("Escape");
    await page.getByTestId("add-account-claude").click();
    await page.getByTestId("add-label-claude").fill("Work");
    await page.getByTestId("add-confirm-claude").click();
    await expect(page.getByTestId("signin-panel")).toBeVisible();
    await page.mouse.move(5, 5);
    await page.screenshot({ path: join(SHOTS, `T11b-signin-${theme}.png`), animations: "disabled" });
  }
});

test("the two switches share one text column; the meta line wraps at 900 instead of cutting the reset time", async ({ page }) => {
  await openAccounts(page);
  const col = async (id: string) =>
    page.getByTestId(id).evaluate((r) => ({ b: Math.round(r.querySelector("b")!.getBoundingClientRect().left), line: Math.round(r.querySelector(".acc-auto-t > span")!.getBoundingClientRect().left) }));
  const a = await col("autoswitch-row-codex");
  const b = await col("resetfirst-row-codex");
  // label over its description, and both switches' text on the same x
  expect(a.line, JSON.stringify(a)).toBe(a.b);
  expect(b, JSON.stringify({ a, b })).toEqual(a);
  for (const w of [1280, 900]) {
    await page.setViewportSize({ width: w, height: w === 900 ? 600 : 820 });
    const sub = row(page, "codex", "default").locator(".acc-sub");
    await expect(sub).toContainText("resets");
    expect(await sub.evaluate((el) => el.scrollWidth <= el.clientWidth + 1 && getComputedStyle(el).textOverflow !== "ellipsis"), `${w}px`).toBe(true);
  }
});

test("the GitHub group keeps the CLI groups' two edges: mark in the mark column, heading and lead on the text column", async ({ page }) => {
  await openAccounts(page);
  const x = await page.getByTestId("accounts-page").evaluate((p) => {
    const l = (el: Element | null) => Math.round(el!.getBoundingClientRect().left * 2) / 2;
    const c = (el: Element | null) => { const r = el!.getBoundingClientRect(); return r.left + r.width / 2; };
    const cli = p.querySelector("[data-testid=accounts-claude]")!;
    const gh = p.querySelector("[data-testid=accounts-github]")!;
    return { cliName: l(cli.querySelector(".acc-gh b")), cliMark: c(cli.querySelector(".acc-gh-i")), ghName: l(gh.querySelector(".acc-gh b")), ghMark: c(gh.querySelector(".acc-gh-i")), ghLead: l(gh.querySelector(".acc-lead")) };
  });
  expect(x.ghName, JSON.stringify(x)).toBe(x.cliName);
  expect(x.ghLead, JSON.stringify(x)).toBe(x.cliName);
  expect(Math.abs(x.ghMark - x.cliMark), JSON.stringify(x)).toBeLessThanOrEqual(0.5);
});

test("the switch notice starts on the rows' text column", async ({ page }) => {
  await openAccounts(page);
  await mock("mock.accounts", { limit: "default" });
  const g = page.getByTestId("accounts-codex");
  const toast = g.getByTestId("accounts-toast");
  await expect(toast).toBeVisible();
  const x = await g.evaluate((el) => {
    const t = el.querySelector<HTMLElement>("[data-testid=accounts-toast]")!;
    const range = document.createRange();
    range.selectNodeContents(t);
    return { text: Math.round(range.getBoundingClientRect().left), name: Math.round(el.querySelector(".acc-n")!.getBoundingClientRect().left) };
  });
  expect(Math.abs(x.text - x.name), JSON.stringify(x)).toBeLessThanOrEqual(1);
});
