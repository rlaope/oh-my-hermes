// Settings › Connections › site logins (src/connections/vault, BOUNDARY rule 123), against the mock bridge: a login is
// added, moved and removed, a password manager unlocked and locked, and what was typed stays nowhere in the page.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const PASSWORD = "MADEUP-pass-0123456789";
const KEY = "JBSWY3DPEHPK3PXPMADEUP";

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
const asked = async (op: string) => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === op).map((c) => c.params);
const ROW = { id: "vault_mock1", origin: "https://github.com", host: "github.com", label: "github.com", identifier: "me@example.com", has_otp: true, revision: 2 };

async function open(page: Page, set: object = {}, lang = "en"): Promise<string> {
  const bot = ((await mock("bots.list")).bots as { name: string }[]).map((b) => b.name).filter((n) => !n.includes(":"))[0];
  await mock("mock.vault", { bot, set });
  await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-connections").click();
  expect(await asked("logins.list")).toEqual([]); // the list of services alone reads no vault
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await expect(page.getByTestId("vault-view")).toBeVisible();
  return bot;
}
/** Everything the page keeps: the DOM with its fields, and both storages. */
const kept = (page: Page) =>
  page.evaluate(() => [document.documentElement.outerHTML, ...[...document.querySelectorAll("input")].map((i) => i.value), JSON.stringify(localStorage), JSON.stringify(sessionStorage), location.href].join("\n"));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("adds a login by keyboard, names the real site, and keeps nothing that was typed", async ({ page }) => {
  const bot = await open(page);
  await expect(page.getByTestId("vl-none")).toBeVisible();
  await page.getByTestId("vl-add").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-address")).toBeFocused();
  await page.keyboard.type("http://github.com");
  await expect(page.getByTestId("vl-site")).toContainText("Enter an https address");
  await page.getByTestId("vl-address").fill("\u0430pple.com");
  await expect(page.getByTestId("vl-site")).toContainText("https://xn--pple-43d.com");
  await expect(page.getByTestId("vl-site")).toContainText("Letters can look alike");
  await page.getByTestId("vl-address").fill("github.com/login");
  await expect(page.getByTestId("vl-site")).toContainText("Used only on https://github.com");
  await page.keyboard.press("Tab");
  await page.keyboard.type("me@example.com");
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  await page.keyboard.press("Tab");
  await page.keyboard.type(PASSWORD);
  await expect(page.getByTestId("vl-password")).toHaveAttribute("type", "password");
  await page.getByTestId("vl-otp").fill(KEY);
  await expect(page.getByTestId("vl-form")).toContainText("in the same vault");
  await page.getByTestId("vl-otp").press("Enter");
  await expect(page.getByTestId("vl-row")).toHaveCount(1);
  await expect(page.getByTestId("vl-row")).toContainText("2FA key saved");
  await expect(page.getByTestId("vl-add")).toBeVisible();
  expect(await asked("logins.add")).toEqual([{ bot, address: "github.com/login", identifier: "me@example.com", password: PASSWORD, otp: KEY }]);
  const page_ = await kept(page);
  for (const v of [PASSWORD, KEY]) expect(page_).not.toContain(v);
});

test("a login that moves needs its password again and loses its 2FA key; one that changed is read again", async ({ page }) => {
  const bot = await open(page, { rows: [ROW, { ...ROW, id: "vault_mock2", origin: "https://xn--pple-43d.com", host: "xn--pple-43d.com", reads_as: "\u0430pple.com", label: "Shop", has_otp: false }] });
  await expect(page.getByTestId("vl-row").nth(1)).toContainText("Letters can look alike");
  await page.getByTestId("vl-edit").first().click();
  await expect(page.getByTestId("vl-save")).toBeDisabled(); // nothing changed yet
  await page.getByTestId("vl-address").fill("gitlab.com");
  await expect(page.getByTestId("vl-form")).toContainText("type the password again");
  await expect(page.getByTestId("vl-form")).toContainText("is removed unless you type one");
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-row").first()).toContainText("gitlab.com");
  await expect(page.getByTestId("vl-row").first()).not.toContainText("2FA");
  expect(await asked("logins.update")).toEqual([{ bot, login: ROW.id, revision: 2, address: "gitlab.com", password: PASSWORD }]);

  await page.getByTestId("vl-edit").first().click();
  await page.getByTestId("vl-password").fill(PASSWORD);
  await mock("mock.vault", { bot, set: { rows: [{ ...ROW, revision: 9 }] } });
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("It changed in the meantime");
  await expect(page.getByTestId("vl-form")).toHaveCount(0);
  await expect(page.getByTestId("vl-row")).toContainText("github.com");
  expect(await kept(page)).not.toContain(PASSWORD);
});

test("a refused save keeps the address and username, clears the password and sends nothing again", async ({ page }) => {
  const bot = await open(page, { fail: { "logins.add": "refused" } });
  await page.getByTestId("vl-add").click();
  await page.getByTestId("vl-address").fill("github.com");
  await page.getByTestId("vl-user").fill("me");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("Hermes did not accept it. Nothing changed. The password field was cleared.");
  await expect(page.getByTestId("vl-user")).toHaveValue("me");
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await expect(page.getByTestId("vl-password")).toBeFocused();
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  expect(await asked("logins.add")).toHaveLength(1);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("vl-add")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.locator(`[data-service="logins:${bot}"]`)).toBeFocused();
});

test("removing names the site, the username and the bot, and starts on Cancel", async ({ page }) => {
  const bot = await open(page, { rows: [ROW], others: 2 });
  await expect(page.getByTestId("vault-view")).toContainText("cards or addresses: 2");
  await page.getByTestId("vl-remove").click();
  await expect(page.getByTestId("vl-confirm")).toContainText("github.com (me@example.com)");
  await expect(page.getByTestId("vl-confirm").getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-confirm")).toHaveCount(0);
  await expect(page.getByTestId("vl-remove")).toBeFocused();
  expect(await asked("logins.remove")).toEqual([]);
  await page.getByTestId("vl-remove").click();
  await page.getByTestId("vl-remove-yes").click();
  await expect(page.getByTestId("vl-none")).toBeVisible();
  await expect(page.getByTestId("vl-back")).toBeFocused();
  expect(await asked("logins.remove")).toEqual([{ bot, login: ROW.id }]);
});

test("a manager: a wrong password, unlock with how long it lasts, Lock on the same row, off, and one not installed", async ({ page }) => {
  const bot = await open(page, { wait: 200 });
  const one = page.locator('[data-manager="onepassword"]');
  await expect(page.locator('[data-manager="bitwarden"]')).toContainText("Its program bw is not on this computer");
  await expect(page.locator('[data-manager="bitwarden"]').getByRole("switch")).toHaveCount(0);
  await one.getByTestId("vl-unlock").click();
  await expect(page.getByTestId("vl-unlock-form")).toContainText("There is no time limit");
  await page.getByTestId("vl-master").fill("wrong");
  await page.getByTestId("vl-unlock-go").click();
  await expect(page.getByTestId("vl-unlock-go")).toBeDisabled();
  await expect(page.getByTestId("vl-said")).toContainText("It did not unlock");
  await page.getByTestId("vl-master").fill("made-up-master");
  await page.keyboard.press("Enter");
  await expect(one).toContainText("logins " + (await botLabel(page)) + " can use: 12");
  await expect(one).toContainText("There is no time limit");
  expect(await kept(page)).not.toContain("made-up-master");
  await one.getByTestId("vl-lock").click();
  await expect(one).toContainText("Locked");
  await one.getByRole("switch").click();
  await expect(one).toContainText("does not use it");
  await expect(one.getByTestId("vl-unlock")).toHaveCount(0);
  expect(await asked("managers.set")).toEqual([{ bot, name: "onepassword", enabled: false }]);
});
const botLabel = async (page: Page) => (await page.locator(".vl h2").innerText()).replace("Site logins of ", "");

test("a manager that opens with a service token says that Lock did not close it", async ({ page }) => {
  await open(page, { managers: [{ id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: true, token: true, count: 1 }] });
  await page.getByTestId("vl-lock").click();
  await expect(page.getByTestId("vl-said")).toContainText("1Password is still open");
});

test("a read that can open Chrome waits for a yes, each time the view is opened", async ({ page }) => {
  const bot = await open(page, { browser: true, rows: [ROW] });
  await expect(page.getByTestId("vl-browser")).toContainText("can open Chrome");
  await expect(page.getByTestId("vl-manager")).toHaveCount(2);
  await page.getByTestId("vl-browser-yes").click();
  await expect(page.getByTestId("vl-row")).toHaveCount(1);
  await page.getByTestId("vl-back").click();
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await expect(page.getByTestId("vl-browser")).toBeVisible();
  expect((await asked("logins.list")).map((p) => !!p.browser_ok)).toEqual([false, true, false]);
});

test("a bot that is off says so and links to it", async ({ page }) => {
  await open(page, { off: true });
  await expect(page.getByTestId("vl-fail")).toContainText("this page does not start it");
  await expect(page.getByTestId("vl-rows")).toHaveCount(0);
  await page.getByTestId("vl-fail").getByRole("button").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
});

for (const lang of ["en", "ko", "ja", "zh"])
  test(`fits 320 px with a form open, light and dark (${lang})`, async ({ page }) => {
    await open(page, { rows: [ROW, { ...ROW, id: "vault_mock2", origin: "https://a-very-long-name-of-a-site.accounts.example-company.com", host: "a-very-long-name-of-a-site.accounts.example-company.com" }] }, lang);
    await page.getByTestId("vl-edit").first().click();
    const shot = async (name: string) => process.env.VL_SHOT && (await page.getByTestId("connections-page").screenshot({ path: `${process.env.VL_SHOT}/${lang}-${name}.png` }));
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await shot(`wide-${colorScheme}`);
    }
    // the page itself at 320 px, as in connections.spec.ts: the window never gets this narrow, its columns can
    await page.addStyleTag({ content: ".svc{width:320px!important}" });
    expect(await page.getByTestId("connections-page").evaluate((el) =>
      [...el.querySelectorAll<HTMLElement>("*")].filter((n) => n.getBoundingClientRect().right > el.getBoundingClientRect().right + 0.5).map((n) => n.className || n.tagName))).toEqual([]);
    await shot("320");
  });
