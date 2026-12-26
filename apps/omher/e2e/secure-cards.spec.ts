// Hermes' secure prompts as cards in the chat (docs/OMHER-BOUNDARY.md rule 121), against the mock bridge. The shots go to
// SECURE_SHOTS (else Playwright's ignored test-results) and are mock data, for looking at the card only.
import { expect, test, type Page } from "@playwright/test";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.SECURE_SHOTS || "test-results";
const CANARY = "c4nary-Pa55 w0rd";

async function control(page: Page, op: string, params: Record<string, unknown> = {}): Promise<any> {
  return page.evaluate(async ({ port, op, params }) => {
    const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
    await new Promise<void>((res) => (ws.onopen = () => res()));
    const out = await new Promise<any>((res) => {
      ws.onmessage = (m) => {
        const f = JSON.parse(String(m.data));
        if (f.id === "ctl") res(f);
      };
      ws.send(JSON.stringify({ id: "ctl", op, ...params }));
    });
    ws.close();
    return out.result;
  }, { port: MOCK, op, params });
}

const ask = (page: Page, card: Record<string, unknown> = {}, more: Record<string, unknown> = {}) =>
  control(page, "mock.ask", { bot: "kami", kind: "secure", card, ...more });
const answers = async (page: Page) => (await control(page, "mock.calls")).calls.filter((c: any) => c.op === "secure.respond").map((c: any) => c.params);

async function start(page: Page, theme: "light" | "dark" = "dark") {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await control(page, "mock.reset");
  await page.evaluate(async (th) => {
    const m = await import(/* @vite-ignore */ "/src/state/store.ts");
    m.getStore().actions.setTheme(th as "light" | "dark");
  }, theme);
}

/** Every place of the page a typed value could be left in. */
const kept = (page: Page) => page.evaluate(async () => {
  const m = await import(/* @vite-ignore */ "/src/state/store.ts");
  const dbs = await Promise.all((await indexedDB.databases()).map(async ({ name }) => {
    const db = await new Promise<IDBDatabase>((res, rej) => {
      const r = indexedDB.open(name!);
      r.onsuccess = () => res(r.result);
      r.onerror = () => rej(r.error);
    });
    const rows = await Promise.all([...db.objectStoreNames].map((s) => new Promise((res) => {
      const r = db.transaction(s).objectStore(s).getAll();
      r.onsuccess = () => res(r.result);
      r.onerror = () => res(null);
    })));
    db.close();
    return [name, rows];
  }));
  return JSON.stringify([
    { ...localStorage }, { ...sessionStorage }, dbs, m.getStore().getState(), document.cookie, location.href, document.title,
    document.documentElement.outerHTML, [...document.querySelectorAll("input,textarea")].map((e) => (e as HTMLInputElement).value),
  ]);
});

test("a login is typed with the keyboard, handed over once and left nowhere on the page", async ({ page }) => {
  const said: string[] = [];
  page.on("console", (m) => said.push(m.text()));
  page.on("pageerror", (e) => said.push(String(e)));
  await start(page);
  await ask(page);
  const card = page.getByRole("group", { name: "Log in to login.example.test" });
  await expect(card).toBeVisible();
  await expect(page.getByTestId("secure-site")).toHaveText("https://login.example.test");
  await expect(card.getByRole("timer")).toHaveAccessibleName(/^2:\d\d left$|^3:00 left$/);
  await expect(card.getByRole("button", { name: "Save and fill in" })).toBeDisabled();
  await expect(page.getByTestId("composer")).toHaveAttribute("placeholder", /Use the card above/);
  expect(await page.evaluate(() => document.activeElement?.closest(".card-secure"))).toBeNull(); // it takes no focus by itself
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-tag")).toHaveText("Enter");
  await page.getByTestId("needs-item").first().click();
  await expect(card.getByLabel("Username or email")).toBeFocused();
  await page.keyboard.type("person@example.test");
  await page.keyboard.press("Enter"); // the password is still empty: on to it, nothing sent
  await expect(card.getByLabel("Password")).toBeFocused();
  expect(await answers(page)).toEqual([]);
  await page.keyboard.type(CANARY);
  await page.waitForTimeout(700); // the card is settled: a click or key that landed as it moved does not count
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("card-line").filter({ hasText: "Given to Hermes" })).toBeVisible();
  const sent = await answers(page);
  expect(sent).toHaveLength(1);
  expect(sent[0]).toEqual({ bot: "kami", request_id: sent[0].request_id, kind: "vault.save_login", identifier: "person@example.test", password: CANARY });
  const left = (await kept(page)) + said.join("\n");
  expect(left).toContain("secure-"); // the store and the page were read
  for (const piece of [CANARY, "c4nary", "person@example.test"]) expect(left).not.toContain(piece);
});

test("a link that drops with the answer on it sends nothing again, and the field is empty", async ({ page }) => {
  let drop = true;
  const frames: string[] = [];
  await page.routeWebSocket(new RegExp(`127\\.0\\.0\\.1:${MOCK}`), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      if (String(m).includes('"secure.respond"')) {
        frames.push(String(m));
        if (drop) {
          drop = false;
          void ws.close();
          void server.close();
          return;
        }
      }
      server.send(m);
    });
  });
  await start(page);
  await ask(page, { kind: "vault.code" });
  const field = page.getByLabel("One-time code");
  await field.fill(CANARY);
  await page.waitForTimeout(700);
  await page.getByTestId("secure-enter").click();
  await expect.poll(() => frames.length).toBe(1);
  // the mock still waits on it, so the read after the reconnect raises the card again, empty
  await expect(field).toBeEditable({ timeout: 15_000 });
  await expect(field).toHaveValue("");
  await page.waitForTimeout(1500);
  expect(frames).toHaveLength(1);
  expect(await kept(page)).not.toContain("c4nary");
  await field.fill("123456");
  await page.waitForTimeout(700);
  await page.getByTestId("secure-enter").click();
  await expect(page.getByTestId("card-line").filter({ hasText: "Given to Hermes" })).toBeVisible();
  expect(frames).toHaveLength(2);
});

test("a failure empties the field and says so in fixed words", async ({ page }) => {
  await start(page);
  await ask(page, { kind: "vault.unlock_prompt" });
  await control(page, "mock.secure_fail", { code: "not_sent" });
  const field = page.getByLabel("Bitwarden master password");
  await field.fill(CANARY);
  await page.waitForTimeout(700);
  await page.getByTestId("secure-enter").click();
  await expect(page.getByRole("alert").filter({ hasText: "It did not reach Hermes" })).toBeVisible();
  await expect(field).toHaveValue("");
  await expect(page.getByTestId("secure-enter")).toBeDisabled();
  expect(await answers(page)).toHaveLength(1);
  expect(await kept(page)).not.toContain("c4nary");
});

test("Not now declines without a value", async ({ page }) => {
  await start(page);
  await ask(page, { kind: "secret" });
  await expect(page.getByTestId("secure-words")).toContainText("The skill demo-search says");
  await page.getByLabel("Value").fill(CANARY);
  await page.waitForTimeout(700);
  await page.getByRole("button", { name: "Not now" }).click();
  await expect(page.getByTestId("card-line").filter({ hasText: "You did not enter it" })).toBeVisible();
  const sent = await answers(page);
  expect(sent).toEqual([{ bot: "kami", request_id: sent[0].request_id, kind: "secret", decline: true }]);
});

test("it comes back after a reload, empty", async ({ page }) => {
  await start(page);
  await ask(page);
  await page.getByLabel("Password").fill(CANARY);
  await page.reload();
  await expect(page.getByTestId("card-secure")).toBeVisible();
  await expect(page.getByLabel("Password")).toHaveValue("");
  expect(await kept(page)).not.toContain("c4nary");
});

test("one that runs out keeps the keyboard until the person leaves it", async ({ page }) => {
  await start(page);
  await ask(page, { left_s: 2 }, { timeout_ms: 2600 });
  const field = page.getByLabel("Password");
  await field.click();
  await page.keyboard.type("c4nary");
  await expect(page.getByRole("alert").filter({ hasText: "ask the bot again" })).toBeVisible({ timeout: 6000 });
  await expect(field).toHaveValue("");
  await page.waitForTimeout(1200); // Hermes closed it too
  await expect(field).toBeFocused();
  await page.keyboard.type("rest-of-it");
  await expect(field).toHaveValue("");
  await expect(page.getByTestId("composer")).toHaveValue("");
  expect(await kept(page)).not.toContain("rest-of-it");
  await page.getByTestId("composer").click();
  await expect(page.getByTestId("card-line").filter({ hasText: "Time ran out. If it is still needed, ask the bot again." })).toBeVisible();
  expect(await answers(page)).toEqual([]);
});

test("an Enter that commits Korean does not hand it over", async ({ page }) => {
  await start(page);
  await ask(page, { kind: "vault.code" });
  await page.waitForTimeout(700);
  const field = page.getByLabel("One-time code");
  await field.click();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.imeSetComposition", { text: "한", selectionStart: 1, selectionEnd: 1 });
  await field.dispatchEvent("keydown", { key: "Enter", keyCode: 229, isComposing: true, bubbles: true, cancelable: true });
  expect(await answers(page)).toEqual([]);
  await cdp.send("Input.insertText", { text: "한" });
  await expect(field).toHaveValue("한");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await answers(page)).map((a: any) => a.value)).toEqual(["한"]);
});

test("a phone page takes a login but not a computer's password", async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { __OMHER_RELAY__: 1 }));
  await start(page);
  await ask(page, { kind: "sudo" });
  await expect(page.getByTestId("secure-elsewhere")).toHaveText("Enter this on your computer. A phone cannot take it, and with only a phone connected the bot is told no at once.");
  await expect(page.getByTestId("card-secure").locator("input, button")).toHaveCount(0);
});

test("a page that is not a secure context takes nothing", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, "isSecureContext", { value: false }));
  await start(page);
  await ask(page);
  await expect(page.getByTestId("secure-elsewhere")).toContainText("https");
  await expect(page.getByTestId("card-secure").locator("input")).toHaveCount(0);
  expect((await control(page, "mock.calls")).calls.filter((c: any) => c.op === "secure.ready")).toEqual([]);
});

test("a long sudo command is opened before it can run, and no password manager is offered the fields", async ({ page }) => {
  await start(page);
  await ask(page, { kind: "sudo", command: `sudo sh -c '${"echo line; ".repeat(60)}rm -rf /srv/demo'` });
  const field = page.getByLabel("Password of the account Hermes runs as");
  await field.fill("x");
  await page.waitForTimeout(700);
  await expect(page.getByTestId("secure-enter")).toBeDisabled();
  await page.getByTestId("ask-show-all").click();
  await expect(page.getByTestId("card-secure")).toContainText("rm -rf /srv/demo");
  await expect(page.getByTestId("secure-enter")).toBeEnabled();
  await expect(page.locator(".card-secure form")).toHaveCount(0);
  for (const [name, value] of [["type", "password"], ["autocomplete", "one-time-code"], ["data-1p-ignore", "true"], ["data-lpignore", "true"], ["data-bwignore", "true"], ["data-form-type", "other"]])
    await expect(field).toHaveAttribute(name, value);
});

const CARDS: [string, Record<string, unknown>][] = [
  ["login", {}],
  ["login-lookalike", { origin: "http://xn--pple-43d.example", host: "xn--pple-43d.example", reads_as: "\u0430pple.example" }],
  ["code", { kind: "vault.code" }],
  ["unlock", { kind: "vault.unlock_prompt" }],
  ["secret", { kind: "secret" }],
  ["sudo", { kind: "sudo" }],
];
for (const theme of ["light", "dark"] as const)
  test(`shots, ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    for (const [name, card] of CARDS) {
      await start(page, theme);
      await ask(page, card);
      const at = page.getByTestId("card-secure");
      await expect(at).toBeVisible();
      if (name === "login") await page.screenshot({ path: join(SHOTS, `mock-window-${theme}.png`) });
      await at.locator("input").first().focus();
      await at.screenshot({ path: join(SHOTS, `mock-${name}-${theme}.png`) });
      await page.reload();
    }
  });
