// Settings › Connections › site logins (src/connections/vault, BOUNDARY rule 124), against the mock bridge: a login is
// added, moved and removed, a password manager unlocked and locked, and what was typed stays nowhere in the page.
import { expect, test, type Page } from "@playwright/test";
import { closeFromSidebar } from "./split-drag-helpers";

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
const AT = Math.floor(new Date("2026-12-20T14:02:00").getTime() / 1000);
const USE = { at: AT, action: "fill", backend: "local", origin: "https://github.com", host: "github.com", login: "vault_mock1" };
const asked = async (op: string) => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === op).map((c) => c.params);
const ROW = { id: "vault_mock1", origin: "https://github.com", host: "github.com", label: "github.com", identifier: "me@example.com", has_otp: true, revision: 2 };

async function open(page: Page, set: object = {}, lang = "en"): Promise<string> {
  const bot = ((await mock("bots.list")).bots as { name: string }[]).map((b) => b.name).filter((n) => !n.includes(":"))[0];
  await mock("mock.vault", { bot, set });
  await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
  await page.goto("/");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible(); // the first chat, once open, takes the view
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
  await expect(page.getByTestId("vl-form")).toContainText("kept in the same place");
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
  await expect(page.getByTestId("vl-otp-goes")).toContainText("Saving removes the 2FA key");
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-row").first()).toContainText("gitlab.com");
  await expect(page.getByTestId("vl-form")).toHaveCount(0);
  await expect(page.getByTestId("vl-said")).toHaveText("Saved for Kami. The old 2FA key was removed.");
  await expect(page.getByTestId("vl-row").first()).not.toContainText("2FA key saved");
  expect(await asked("logins.update")).toEqual([{ bot, login: ROW.id, revision: 2, site: ROW.origin, address: "gitlab.com", password: PASSWORD }]);
});

test("a login changed elsewhere: what was typed stays, the rest follows, and the next save works", async ({ page }) => {
  const bot = await open(page, { rows: [ROW] });
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-user").fill("typed@example.com");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await mock("mock.vault", { bot, set: { rows: [{ ...ROW, revision: 9, origin: "https://gitlab.com", host: "gitlab.com" }] } });
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("changed somewhere else in the meantime, so nothing was done. It is now gitlab.com with me@example.com.");
  await expect(page.getByTestId("vl-user")).toHaveValue("typed@example.com");
  await expect(page.getByTestId("vl-address")).toHaveValue("https://gitlab.com"); // nobody typed over it
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await expect(page.getByTestId("vl-password")).toBeFocused();
  await page.keyboard.type(PASSWORD);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-form")).toHaveCount(0);
  expect((await asked("logins.update")).map((p) => [p.revision, p.address, p.identifier])).toEqual([[2, undefined, "typed@example.com"], [9, undefined, "typed@example.com"]]);

  // gone meanwhile: the same text goes on as a new login
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-user").fill("again@example.com");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await mock("mock.vault", { bot, set: { rows: [] } });
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("no longer in the list. What you typed is kept here");
  await expect(page.getByTestId("vl-user")).toHaveValue("again@example.com");
  await expect(page.getByTestId("vl-address")).toHaveValue("https://gitlab.com");
  expect(await kept(page)).not.toContain(PASSWORD);
});

test("Check again under a filled form: a login that is gone or moved is told, and no typed password stays for it", async ({ page }) => {
  const bot = await open(page, { rows: [ROW] });
  const again = async (rows: unknown[]) => {
    await mock("mock.vault", { bot, set: { rows } });
    await page.getByTestId("vl-again").click();
  };
  const moved = { ...ROW, revision: 5, origin: "https://gitlab.com", host: "gitlab.com" };
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-otp").fill("JBSWY3DPEHPK3PXPMADEUP");
  await expect(page.getByTestId("vl-save")).toBeEnabled();
  await again([moved]);
  await expect(page.getByTestId("vl-said")).toHaveText("This login was changed somewhere else meanwhile: it is now https://gitlab.com with me@example.com. Check it before you save. The password and 2FA key fields were emptied, so type them again.");
  await expect(page.getByTestId("vl-address")).toHaveValue("https://gitlab.com");
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await expect(page.getByTestId("vl-otp")).toHaveValue("");
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  expect(await asked("logins.update")).toEqual([]);

  // gone, with only a password typed: the form goes on as a new login and says which fields it lost
  await page.getByTestId("vl-password").fill(PASSWORD);
  await again([]);
  await expect(page.getByTestId("vl-said")).toContainText("no longer in the list");
  await expect(page.getByTestId("vl-said")).toContainText("fields were emptied");
  await expect(page.getByTestId("vl-address")).toHaveValue("https://gitlab.com");
  await expect(page.getByTestId("vl-user")).toHaveValue(ROW.identifier);
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await page.getByTestId("vl-cancel").click();

  // and with a typed username; an untouched form just closes, and nothing asks about a form that is gone
  await again([ROW]);
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-user").fill("typed");
  await again([]);
  await expect(page.getByTestId("vl-user")).toHaveValue("typed");
  await expect(page.getByTestId("vl-said")).not.toContainText("emptied");
  await page.getByTestId("vl-cancel").click();
  await again([ROW]);
  await page.getByTestId("vl-edit").click();
  await again([]);
  await expect(page.getByTestId("vl-form")).toHaveCount(0);
  await again([ROW]);
  await page.getByTestId("vl-remove").click();
  await page.getByTestId("vl-back").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
});

test("a 2FA key can be typed after its removal was ticked and the address changed", async ({ page }) => {
  await open(page, { rows: [ROW] });
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-otp-drop").check();
  await expect(page.getByTestId("vl-otp")).not.toBeEditable();
  await page.getByTestId("vl-address").fill("gitlab.com");
  await page.getByTestId("vl-otp").fill("JBSWY3DPEHPK3PXPMADEUP");
  await page.getByTestId("vl-address").fill(ROW.origin);
  await expect(page.getByTestId("vl-otp")).toBeEditable();
  await expect(page.getByTestId("vl-otp-drop")).not.toBeChecked();
});

test("no answer: it says that nobody knows, what the fresh list shows, and never that nothing was saved", async ({ page }) => {
  const bot = await open(page, { after: { "logins.add": "timeout" } });
  const add = async (user: string) => {
    await page.getByTestId("vl-address").fill("github.com");
    await page.getByTestId("vl-user").fill(user);
    await page.getByTestId("vl-password").fill(PASSWORD);
    await page.getByTestId("vl-save").click();
  };
  await page.getByTestId("vl-add").click();
  await add("me");
  await expect(page.getByTestId("vl-said")).toHaveText(/No answer came, so it is not known whether it worked\. The list, read again just now, has a login for https:\/\/github\.com with me\./);
  await expect(page.getByTestId("vl-user")).toHaveValue("me");
  await expect(page.getByTestId("vl-twin")).toBeVisible();
  await mock("mock.vault", { bot, set: { after: {}, fail: { "logins.add": "gateway_error" } } });
  await add("you");
  await expect(page.getByTestId("vl-said")).toContainText("has no new login for https://github.com with you");
  // the list cannot be read either: no word about a list that was read, and the form is still there
  await mock("mock.vault", { bot, set: { fail: { "logins.add": "unknown", "logins.list": "timeout" } } });
  await add("they");
  await expect(page.getByTestId("vl-said")).toContainText("The list could not be read again.");
  await expect(page.getByTestId("vl-said")).not.toContainText("just now");
  await expect(page.getByTestId("vl-fail")).toContainText("The list below is from before.");
  await expect(page.getByTestId("vl-user")).toHaveValue("they");
  await expect(page.getByTestId("vl-row")).toHaveCount(1);
  await page.getByTestId("vl-again").click();
  await expect(page.getByTestId("vl-again")).toHaveText("Check again");
  await expect(page.getByTestId("vl-user")).toHaveValue("they");
  await mock("mock.vault", { bot, set: { fail: { "logins.add": "bot_offline" } } });
  await add("they");
  await expect(page.getByTestId("vl-said")).toContainText("Kami is off, so nothing was changed.");
});

test("a Lock from another page during an unlock is not told as a wrong password", async ({ page }) => {
  const bot = await open(page, { wait: 700 });
  const one = page.locator('[data-manager="onepassword"]');
  await one.getByTestId("vl-unlock").click();
  await page.getByTestId("vl-master").fill("made-up-master");
  await page.getByTestId("vl-unlock-go").click();
  await expect(page.getByTestId("vl-unlock-go")).toHaveText("Unlocking…");
  await expect.poll(async () => (await asked("managers.unlock")).length).toBe(1);
  await mock("managers.lock", { bot, name: "onepassword" });
  // it claims no state of its own: the Lock can still fail, and the line above comes from the fresh list
  await expect(page.getByTestId("vl-said")).toHaveText("Lock was pressed while this was being unlocked, maybe on another page. That says nothing about the password you typed. 1Password is locked now, and still turned on for Kami. The field was emptied.");
  await expect(page.getByTestId("vl-said")).not.toContainText("Check the master password");
  await expect(page.getByTestId("vl-master")).toBeFocused();
  await page.keyboard.type("made-up-master");
  await page.keyboard.press("Enter");
  await expect(one).toContainText("Unlocked. Kami can now use");
});

test("with 10 logins every result is said where the person is", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 820 });
  const rows = Array.from({ length: 10 }, (_, i) => ({ ...ROW, id: `vault_many${i}`, origin: `https://s${i}.example.com`, host: `s${i}.example.com`, label: `s${i}.example.com` }));
  const bot = await open(page, { rows, fail: { "logins.add": "refused", "logins.update": "refused" } });
  const said = page.getByTestId("vl-said");
  await page.getByTestId("vl-add").click();
  await page.getByTestId("vl-address").fill("github.com");
  await page.getByTestId("vl-user").fill("me");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(said).toContainText("It was not accepted. Nothing changed.");
  await expect(said).toBeInViewport({ ratio: 1 });
  await expect(page.getByTestId("vl-password")).toBeInViewport({ ratio: 1 });
  await mock("mock.vault", { bot, set: { fail: {} } });
  await page.keyboard.type(PASSWORD);
  await page.keyboard.press("Enter");
  await expect(said).toHaveText("Saved for Kami.");
  await expect(said).toBeInViewport({ ratio: 1 });
  await expect(page.getByTestId("vl-add")).toBeFocused();
  await page.getByTestId("vl-remove").nth(8).click();
  await page.getByTestId("vl-remove-yes").click();
  await expect(said).toHaveText("The login for s8.example.com was removed.");
  await expect(said).toBeInViewport({ ratio: 1 });
  await expect(said).toBeFocused();
  await page.locator('[data-manager="onepassword"]').getByRole("switch").click();
  await expect(said).toHaveText("Kami no longer uses 1Password.");
  await expect(said).toBeInViewport({ ratio: 1 });
});

test("a filled form is dropped only after a yes, and nothing leaves while it is saved", async ({ page }) => {
  const bot = await open(page, { rows: [ROW, { ...ROW, id: "vault_mock2", host: "two.example.com", origin: "https://two.example.com" }] });
  await page.getByTestId("vl-edit").first().click();
  await page.getByTestId("vl-user").fill("typed");
  for (const go of [() => page.getByTestId("vl-back").click(), () => page.getByTestId("vl-edit").nth(1).click(), () => page.keyboard.press("Escape")]) {
    await go();
    await expect(page.getByTestId("vl-drop")).toBeInViewport();
    await expect(page.getByTestId("vl-keep")).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("vl-user")).toHaveValue("typed");
    await page.getByTestId("vl-user").focus();
  }
  await page.getByTestId("vl-edit").nth(1).click();
  await page.getByTestId("vl-drop-yes").click();
  await expect(page.getByTestId("vl-address")).toHaveValue("https://two.example.com");
  await expect(page.getByTestId("vl-user")).toHaveValue(ROW.identifier);
  // an untouched form asks nothing, and a save holds the way out
  await mock("mock.vault", { bot, set: { slow: 700, fail: { "logins.update": "refused" } } });
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-save")).toHaveText("Saving…");
  await page.getByTestId("vl-back").click({ force: true });
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("vl-said")).toContainText("Nothing changed");
  await page.getByTestId("vl-back").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
});

test("a login kept for a plain http address can get a new password", async ({ page }) => {
  const bot = await open(page, { rows: [{ ...ROW, origin: "http://nas.example", host: "nas.example", label: "nas.example" }] });
  await page.getByTestId("vl-edit").click();
  await expect(page.getByTestId("vl-site")).toHaveText("Used only on http://nas.example");
  await expect(page.getByTestId("vl-form")).not.toContainText("The site or username changed");
  await expect(page.getByTestId("vl-otp-goes")).toBeEmpty();
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toHaveText("Saved for Kami.");
  expect(await asked("logins.update")).toEqual([{ bot, login: ROW.id, revision: 2, site: "http://nas.example", password: PASSWORD }]);
});

test("a refused save keeps the address and username, clears the password and sends nothing again", async ({ page }) => {
  const bot = await open(page, { fail: { "logins.add": "refused" } });
  await page.getByTestId("vl-add").click();
  await page.getByTestId("vl-address").fill("github.com");
  await page.getByTestId("vl-user").fill("me");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("It was not accepted. Nothing changed. The password and 2FA key fields were emptied, so type them again.");
  await expect(page.getByTestId("vl-user")).toHaveValue("me");
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await expect(page.getByTestId("vl-password")).toBeFocused();
  await expect(page.getByTestId("vl-save")).toBeDisabled();
  expect(await asked("logins.add")).toHaveLength(1);
  await page.keyboard.press("Escape");
  await page.getByTestId("vl-drop-yes").click();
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
  await expect(page.getByTestId("vl-said")).toBeFocused();
  expect(await asked("logins.remove")).toEqual([{ bot, login: ROW.id }]);
});

test("a manager: a wrong password, unlock with how long it lasts, Lock on the same row, off, and one not installed", async ({ page }) => {
  const bot = await open(page, { wait: 200 });
  const one = page.locator('[data-manager="onepassword"]');
  await expect(page.locator('[data-manager="bitwarden"]')).toContainText("The Bitwarden command line tool (bw) is not on this computer");
  await expect(page.locator('[data-manager="bitwarden"]').getByRole("switch")).toHaveCount(0);
  await one.getByTestId("vl-unlock").click();
  await expect(page.getByTestId("vl-all")).toHaveText("Once unlocked, Kami can use every login in 1Password, not only one site's.");
  await expect(page.getByTestId("vl-unlock-form")).toContainText("until you press Lock or Kami stops. There is no time limit");
  await page.getByTestId("vl-master").fill("wrong");
  await page.getByTestId("vl-unlock-go").click();
  await expect(page.getByTestId("vl-unlock-go")).toBeDisabled();
  await expect(page.getByTestId("vl-said")).toContainText("It did not unlock");
  await page.getByTestId("vl-master").fill("made-up-master");
  await page.keyboard.press("Enter");
  await expect(one).toContainText("logins " + (await botLabel(page)) + " can use: 12");
  await expect(one).toContainText("There is no time limit");
  expect(await kept(page)).not.toContain("made-up-master");
  await one.getByTestId("vl-lock").focus();
  await page.keyboard.press("Enter");
  await expect(one).toContainText("Locked. Kami can no longer use");
  await expect(one.getByTestId("vl-unlock")).toBeFocused(); // the same button, and Escape still leaves
  await one.getByRole("switch").focus();
  await page.keyboard.press("Space");
  await expect(one).toContainText("does not use it");
  await expect(one.getByTestId("vl-unlock")).toHaveCount(0);
  await expect(one.getByRole("switch")).toBeFocused();
  expect(await asked("managers.set")).toEqual([{ bot, name: "onepassword", enabled: false }]);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
});
const botLabel = async (page: Page) => (await page.locator(".vl h2").innerText()).replace("Site logins of ", "");

test("a manager that opens with a service token says that Lock did not close it", async ({ page }) => {
  const bot = await open(page, { managers: [{ id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: true, token: true, count: 1 }] });
  await page.getByTestId("vl-lock").click();
  await expect(page.getByTestId("vl-said")).toContainText("1Password is still open for Kami. It gets in with a saved access key");
  // nothing is said before the list was read, and without a list nobody knows
  await mock("mock.vault", { bot, set: { slowList: 900 } });
  await page.getByTestId("vl-lock").click();
  await expect(page.getByTestId("vl-again")).toHaveText("Checking…");
  await expect(page.getByTestId("vl-said")).toHaveCount(0);
  await expect(page.getByTestId("vl-said")).toContainText("still open");
  await mock("mock.vault", { bot, set: { slowList: 0, fail: { "logins.list": "timeout" } } });
  await page.getByTestId("vl-lock").click();
  await expect(page.getByTestId("vl-said")).toHaveText("Lock was sent, but the list could not be read again. It is not known whether Kami can still use the logins in 1Password.");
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
    await open(page, { rows: [ROW, { ...ROW, id: "vault_mock2", origin: "https://a-very-long-name-of-a-site.accounts.example-company.com", host: "a-very-long-name-of-a-site.accounts.example-company.com" }], uses: [USE, { ...USE, backend: "bitwarden", origin: "https://a-very-long-name-of-a-site.accounts.example-company.com", host: "a-very-long-name-of-a-site.accounts.example-company.com" }] }, lang);
    await page.getByTestId("vl-use").click();
    await expect(page.getByTestId("vl-used")).toHaveCount(2);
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
    if (process.env.VL_SHOT) await page.getByTestId("vl-uses").screenshot({ path: `${process.env.VL_SHOT}/${lang}-uses.png` });
  });

test("every way out of the page asks before a filled form is dropped", async ({ page }) => {
  const bot = await open(page, { rows: [ROW] });
  const other = ((await mock("bots.list")).bots as { name: string }[]).map((b) => b.name).find((n) => n !== bot && !n.includes(":"))!;
  const view = page.getByTestId("vault-view");
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("vl-user").fill("typed");
  const ways = [
    () => page.getByTestId("settings-nav-general").click(),
    () => page.getByTestId("page-back").click(),
    () => page.getByTestId("nav-settings").click(),
    () => page.getByTestId(`bot-${other}`).first().click(),
    () => page.getByText("Tasks", { exact: true }).first().click(),
  ];
  for (const go of ways) {
    await go();
    await expect(page.getByTestId("vl-drop")).toBeInViewport();
    await expect(page.getByTestId("vl-keep")).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("vl-user")).toHaveValue("typed");
  }
  await page.getByTestId("settings-nav-general").click();
  await page.getByTestId("vl-drop-yes").click();
  await expect(view).toHaveCount(0);
  await expect(page.getByTestId("settings-nav-general")).toHaveAttribute("aria-current", "page");
  // an untouched form asks nothing
  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await page.getByTestId("vl-edit").click();
  await page.getByTestId("settings-nav-general").click();
  await expect(view).toHaveCount(0);
});

test("a save whose page was left says its result anyway, and one that failed keeps the address and username", async ({ page }) => {
  const bot = await open(page, { rows: [ROW], slow: 600 });
  const leave = async () => {
    await page.getByTestId("vl-save").click();
    await expect(page.getByTestId("vl-save")).toHaveText("Saving…");
    await page.getByTestId("settings-nav-general").click();
    await expect(page.getByTestId("vault-view")).toHaveCount(0);
  };
  const late = page.getByTestId("vl-late");
  const add = async (user: string) => {
    await page.getByTestId("vl-add").click();
    await page.getByTestId("vl-address").fill("gitlab.com");
    await page.getByTestId("vl-user").fill(user);
    await page.getByTestId("vl-password").fill(PASSWORD);
  };
  await add("me");
  await leave();
  await expect(late).toContainText("Site logins of Kami");
  await expect(late).toContainText("Saved for Kami.");
  await expect(late).toBeInViewport({ ratio: 1 });
  await page.getByTestId("vl-late-close").click();
  await expect(late).toHaveCount(0);

  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await mock("mock.vault", { bot, set: { fail: { "logins.add": "refused" } } });
  await add("again");
  await leave();
  await expect(late).toContainText("It was not accepted. Nothing changed.");
  expect(await kept(page)).not.toContain(PASSWORD);
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("vl-address")).toHaveValue("gitlab.com");
  await expect(page.getByTestId("vl-user")).toHaveValue("again");
  await expect(page.getByTestId("vl-password")).toHaveValue("");
  await expect(page.getByTestId("vl-said")).toContainText("It was not accepted.");
  await expect(late).toHaveCount(0);
  await page.getByTestId("vl-cancel").click();

  // a change that was done, though no answer said so: not told as somebody else's
  await mock("mock.vault", { bot, set: { fail: {}, after: { "logins.update": "timeout" } } });
  await page.getByTestId("vl-edit").first().click();
  await page.getByTestId("vl-user").fill("moved");
  await page.getByTestId("vl-password").fill(PASSWORD);
  await leave();
  await expect(late).toHaveText(/No answer came, so it is not known whether it worked\./);
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("vl-said")).toContainText("No answer came, so it is not known whether it worked. The list, read again just now, shows it changed: https://github.com with moved.");
  await expect(page.getByTestId("vl-said")).not.toContainText("somewhere else");
});

/** Fill the open form, save, go to General while it runs, and wait for the notice. */
async function saveAndLeave(page: Page, fill: Record<string, string>) {
  for (const [id, value] of Object.entries(fill)) await page.getByTestId(id).fill(value);
  await page.getByTestId("vl-save").click();
  await expect(page.getByTestId("vl-save")).toHaveText("Saving…");
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
}

test("a late failure never holds the person where its form is not drawn: a bot that asks for Chrome first", async ({ page }) => {
  await open(page, { browser: true, slow: 600, fail: { "logins.add": "refused" } });
  await page.getByTestId("vl-browser-yes").click();
  await page.getByTestId("vl-add").click();
  await saveAndLeave(page, { "vl-address": "gitlab.com", "vl-user": "me", "vl-password": PASSWORD });
  const late = page.getByTestId("vl-late");
  await expect(late).toContainText("It was not accepted.");
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("vl-browser")).toBeVisible();
  await expect(late).toHaveCount(1); // not dropped before its form is there
  await expect(page.getByTestId("vl-kept")).toHaveText("What you typed is kept. Read the list to open it again.");
  await expect(page.getByTestId("vl-browser-yes")).toBeFocused();
  await page.getByTestId("vl-back").focus();
  await page.getByTestId("vl-late-show").click(); // the view is there already
  await expect(page.getByTestId("vl-browser-yes")).toBeFocused();
  const hidden = () => page.getByTestId("vault-view").evaluate((view) =>
    [...view.querySelectorAll<HTMLElement>("button")].filter((b) => {
      b.scrollIntoView({ block: "center" });
      const r = b.getBoundingClientRect();
      return !b.contains(document.elementFromPoint(r.right - 4, r.top + r.height / 2)) || !b.contains(document.elementFromPoint(r.left + 4, r.top + r.height / 2));
    }).map((b) => b.textContent || b.getAttribute("aria-label")));
  const before = page.viewportSize()!;
  for (const [width, height] of [[1024, 700], [1280, 720], [1440, 900], [1728, 1117]]) {
    await page.setViewportSize({ width, height });
    await expect(late).toBeInViewport({ ratio: 1 });
    expect(await hidden(), `${width}x${height}`).toEqual([]); // the notice lies over no button
  }
  await page.setViewportSize(before);
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
  await page.getByTestId("vl-late-show").click();
  await page.getByTestId("vl-browser-yes").click();
  await expect(page.getByTestId("vl-address")).toHaveValue("gitlab.com");
  await expect(page.getByTestId("vl-said")).toContainText("It was not accepted. Nothing changed. The password and 2FA key fields were emptied");
  await expect(late).toHaveCount(0);
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("vl-drop")).toBeVisible(); // now there is a form to ask in
});

test("the notice covers nothing in Settings: every page scrolls clear of it, and a closed terminal's Undo is above it", async ({ page }) => {
  const bot = await open(page, { browser: true, slow: 600, fail: { "logins.add": "refused" } });
  type W = { __omherCloseGraceMs: number; __omherSessions: { startTerminal(a: string, cwd: string): string } };
  const term = await page.evaluate(() => {
    const w = window as unknown as W;
    w.__omherCloseGraceMs = 60_000;
    return w.__omherSessions.startTerminal("shell", "/home/you/code/web-app");
  });
  await expect(page.locator(`[data-testid="terminal"][data-session="${term}"] .xterm-rows`)).toContainText("login shell in");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await page.getByTestId("vl-browser-yes").click();
  await page.getByTestId("vl-add").click();
  await saveAndLeave(page, { "vl-address": "gitlab.com", "vl-user": "me", "vl-password": PASSWORD });
  const late = page.getByTestId("vl-late");
  await expect(late).toContainText("It was not accepted.");
  const before = page.viewportSize()!;
  const under: string[] = [];
  for (const [width, height] of [[1024, 700], [1280, 720]]) {
    await page.setViewportSize({ width, height });
    const navs = await page.locator('[data-testid^="settings-nav-"]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.testid!));
    expect(navs.length).toBeGreaterThan(8);
    for (const nav of navs) {
      await page.getByTestId(nav).click();
      await page.waitForTimeout(150);
      under.push(
        ...(await page.locator(".st-body").evaluate((body, at) => {
          body.scrollTop = body.scrollHeight;
          const n = document.querySelector("[data-testid=vl-late]")!.getBoundingClientRect();
          return [...body.querySelectorAll<HTMLElement>("button, input, select, textarea, a[href]")]
            .filter((b) => {
              const r = b.getBoundingClientRect();
              return r.width > 0 && r.right > n.left && r.left < n.right && r.bottom > n.top;
            })
            .map((b) => `${at}: ${b.dataset.testid || b.textContent}`);
        }, `${nav} ${width}x${height}`)),
      );
    }
  }
  expect(under).toEqual([]);
  await page.setViewportSize(before);
  await closeFromSidebar(page, term);
  const undo = page.getByTestId("close-toast-undo");
  await expect(undo).toBeVisible();
  const [n, u] = [(await late.boundingBox())!, (await page.getByTestId(`close-toast-${term}`).boundingBox())!];
  expect(u.y + u.height).toBeLessThanOrEqual(n.y);
  await undo.click({ timeout: 2000 });
  await expect(page.getByTestId(`session-${term}`)).toBeVisible();
  await page.getByTestId("vl-late-close").click({ timeout: 2000 });
  await expect(late).toHaveCount(0);
});

test("Enter held down on Show does not go on to say yes to Chrome", async ({ page }) => {
  await open(page, { browser: true, slow: 600, fail: { "logins.add": "refused" } });
  await page.getByTestId("vl-browser-yes").click();
  await page.getByTestId("vl-add").click();
  await saveAndLeave(page, { "vl-address": "gitlab.com", "vl-user": "me", "vl-password": PASSWORD });
  await page.getByTestId("vl-late-show").focus();
  await page.keyboard.down("Enter");
  await expect(page.getByTestId("vl-browser-yes")).toBeFocused();
  for (let i = 0; i < 3; i++) await page.keyboard.down("Enter"); // the key repeats
  await page.waitForTimeout(300);
  await expect(page.getByTestId("vl-browser")).toBeVisible();
  await expect(page.getByTestId("vl-browser-yes")).toBeFocused();
  await page.keyboard.up("Enter");
  await page.keyboard.press("Enter"); // a press of its own
  await expect(page.getByTestId("vl-address")).toHaveValue("gitlab.com");
});

test("a late failure for a login that is gone meanwhile opens as a new one, also when the list cannot be read again", async ({ page }) => {
  const bot = await open(page, { rows: [ROW], slow: 600, fail: { "logins.update": "refused" } });
  await page.getByTestId("vl-edit").click();
  await saveAndLeave(page, { "vl-user": "moved", "vl-password": PASSWORD });
  await expect(page.getByTestId("vl-late")).toContainText("It was not accepted.");
  await mock("mock.vault", { bot, set: { rows: [], slowList: 800 } });
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("vl-form")).toBeVisible();
  await mock("mock.vault", { bot, set: { fail: { "logins.list": "timeout" } } }); // the read after it fails
  await expect(page.getByTestId("vl-address")).toHaveValue("https://github.com");
  await expect(page.getByTestId("vl-user")).toHaveValue("moved");
  await expect(page.getByTestId("vl-said")).toContainText("The login is no longer in the list.");
  await expect(page.getByTestId("vl-fail")).toBeVisible();
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("vl-drop")).toBeVisible();
  await page.getByTestId("vl-drop-yes").click();
  await expect(page.getByTestId("vault-view")).toHaveCount(0);
});

test("a late result does not wait for a slow list, and a form opened again says that its password was emptied", async ({ page }) => {
  const bot = await open(page, { rows: [ROW], slow: 500 });
  await mock("mock.vault", { bot, set: { slowList: 5000 } });
  await page.getByTestId("vl-add").click();
  await saveAndLeave(page, { "vl-address": "gitlab.com", "vl-user": "me", "vl-password": PASSWORD });
  await expect(page.getByTestId("vl-late")).toContainText("Saved for Kami.", { timeout: 2000 });
  await page.getByTestId("vl-late-close").click();
  await mock("mock.vault", { bot, set: { slowList: 0, fail: { "logins.update": "changed" } } });
  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="logins:${bot}"]`).click();
  await page.getByTestId("vl-edit").first().click();
  await mock("mock.vault", { bot, set: { slowList: 5000 } });
  await saveAndLeave(page, { "vl-password": PASSWORD });
  await expect(page.getByTestId("vl-late")).toContainText("changed somewhere else", { timeout: 2000 });
  await expect(page.getByTestId("vl-late")).toHaveCount(1);
  await mock("mock.vault", { bot, set: { slowList: 0 } });
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("vl-said")).toContainText("so type them again");
  expect(await kept(page)).not.toContain(PASSWORD);
});

for (const way of ["dropped", "put back as it was"])
  test(`the words of a late failure are not said about another login, its form ${way}`, async ({ page }) => {
    const B = { ...ROW, id: "vault_mock2", origin: "https://b.example.com", host: "b.example.com", identifier: "bee" };
    const bot = await open(page, { rows: [ROW, B], slow: 600, fail: { "logins.update": "refused" } });
    await page.getByTestId("vl-edit").first().click();
    await saveAndLeave(page, { "vl-user": "moved", "vl-password": PASSWORD });
    await expect(page.getByTestId("vl-late")).toContainText("It was not accepted.");
    await mock("mock.vault", { bot, set: { slowList: 2500 } });
    await page.getByTestId("vl-late-show").click();
    await expect(page.getByTestId("vl-user")).toHaveValue("moved"); // and the list is being read again
    const change = () => mock("mock.vault", { bot, set: { slowList: 0, rows: [ROW, { ...B, identifier: "bee2", revision: 3 }] } });
    const edit = async () => {
      await page.getByTestId("vl-edit").nth(1).click();
      await expect(page.getByTestId("vl-user")).toHaveValue("bee");
      await page.getByTestId("vl-password").fill(PASSWORD);
    };
    if (way === "dropped") {
      await page.keyboard.press("Escape");
      await page.getByTestId("vl-drop-yes").click();
      await expect(page.getByTestId("vl-again")).toHaveText("Check again"); // the list came with no form open
      await edit();
      await change();
      await page.getByTestId("vl-again").click();
    } else {
      await page.getByTestId("vl-user").fill(ROW.identifier);
      await edit();
      await change(); // the list still on its way shows it
    }
    await expect(page.getByTestId("vl-said")).toContainText("This login was changed somewhere else meanwhile: it is now https://b.example.com with bee2.");
    await expect(page.getByTestId("vl-said")).not.toContainText("not accepted");
  });

test("a manager setting that failed says what the manager is now, not that nothing changed", async ({ page }) => {
  const bot = await open(page, { managers: [{ id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: true, count: 1 }], fail: { "managers.set": "refused" } });
  await mock("mock.vault", { bot, set: { managers: [{ id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: false, count: 1 }] } }); // Hermes locked it first
  await page.getByTestId("vl-manager-on").click();
  await expect(page.getByTestId("vl-said")).toHaveText("The setting could not be saved. 1Password is locked now, and still turned on for Kami.");
  await mock("mock.vault", { bot, set: { slow: 500 } });
  await page.getByTestId("vl-manager-on").click();
  await page.getByTestId("page-back").click();
  await expect(page.getByTestId("vl-late")).toContainText("The setting could not be saved. 1Password is locked now");
});

test("recent use is read only when it is opened, each time anew, and tells two logins of one site apart", async ({ page }) => {
  const bot = await open(page, {
    rows: [ROW, { ...ROW, id: "vault_mock2", identifier: "work@example.com" }, { ...ROW, id: "vault_mock3", origin: "https://moved.example.com", host: "moved.example.com", identifier: "moved@example.com" }],
    uses: [{ ...USE, login: "vault_mock2" }, USE, { ...USE, backend: "onepassword", login: undefined }, { ...USE, action: "save_login", origin: "https://gitlab.com", host: "gitlab.com", login: "vault_mock3" }],
  });
  const part = page.getByTestId("vl-use");
  await expect(part).toHaveAttribute("aria-expanded", "false");
  expect(await asked("logins.used")).toEqual([]);
  await part.focus();
  await page.keyboard.press("Enter");
  const lines = page.getByTestId("vl-used");
  await expect(lines).toHaveCount(4);
  await expect(lines.nth(0)).toContainText("Last filled in: Dec 20, 2026");
  await expect(lines.nth(0)).toContainText("now saved with work@example.com");
  await expect(lines.nth(1)).toContainText("now saved with me@example.com");
  await expect(lines.nth(2)).toContainText("from 1Password");
  await expect(lines.nth(3)).toContainText("Saved in a chat");
  await expect(lines.nth(3)).toContainText("now saved for another site");
  await expect(lines.nth(3)).not.toContainText("moved@example.com");
  await expect(page.getByTestId("vl-use-names")).toHaveCount(0);
  await mock("mock.vault", { bot, set: { rows: [ROW] } });
  await page.getByTestId("vl-again").click();
  await expect(lines.nth(0)).toContainText("not in the list above");
  await part.focus();
  await expect(page.getByTestId("vl-use-about")).toContainText("This is no proof");
  await expect(part).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-uses")).toHaveCount(0);
  await mock("mock.vault", { bot, set: { uses: [] } });
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-use-none")).toHaveText("No use found in the newest part of the chat history.");
  expect(await asked("logins.used")).toEqual([{ bot }, { bot }]);
});

test("recent use: a history that cannot be read is no empty one, a late answer for a closed part is dropped, and a bot can be off", async ({ page }) => {
  const bot = await open(page, { off: true, uses: [USE], fail: { "logins.used": "unreadable" } });
  await page.getByTestId("vl-use").click();
  await expect(page.getByTestId("vl-use-none")).toContainText("could not be read, so it is not known");
  await page.getByTestId("vl-use").click();
  await mock("mock.vault", { bot, set: { fail: {}, slowUse: 700 } });
  await page.getByTestId("vl-use").click();
  await expect(page.getByTestId("vl-use-none")).toHaveText("Reading the chat history…");
  await page.getByTestId("vl-use").click();
  await mock("mock.vault", { bot, set: { uses: [], slowUse: 0 } });
  await page.getByTestId("vl-use").click();
  await expect(page.getByTestId("vl-use-none")).toContainText("No use found");
  await page.waitForTimeout(900);
  await expect(page.getByTestId("vl-used")).toHaveCount(0);
  await mock("mock.vault", { bot, set: { uses: [USE] } });
  await page.getByTestId("vl-use").click();
  await page.getByTestId("vl-use").click();
  await expect(page.getByTestId("vl-used")).toHaveCount(1); // the bot is off all the time
  await expect(page.getByTestId("vl-used")).not.toContainText("not in the list above"); // nobody read it
  await expect(page.getByTestId("vl-use-names")).toHaveText("The usernames are missing here because the list of logins was not read.");
});

test("recent use while the page asks about Chrome does not blame a bot that is on", async ({ page }) => {
  await open(page, { browser: true, rows: [ROW], uses: [USE] });
  await expect(page.getByTestId("vl-browser")).toBeVisible();
  await page.getByTestId("vl-use").click();
  await expect(page.getByTestId("vl-used")).toHaveCount(1);
  await expect(page.getByTestId("vl-use-names")).toHaveText("The usernames are missing here because the list of logins was not read.");
  await page.getByTestId("vl-browser-yes").click();
  await expect(page.getByTestId("vl-use-names")).toHaveCount(0);
});
