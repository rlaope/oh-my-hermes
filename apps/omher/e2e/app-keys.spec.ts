// Settings › Connections › apps and their keys (src/connections/keys/AppKeysView.tsx, BOUNDARY rule 127), against the mock
// bridge: an app is added by its address, one gets a key, and the key stays nowhere in the page.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const KEY = "MADEUP-key-0123456789";
const site = (host: string) => ({ origin: `https://${host}`, host });
const LINEAR = { name: "linear", saved: false, why: "", seen: "h1", site: site("mcp.linear.app") };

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

async function open(page: Page, set: object = {}, lang = "en"): Promise<string> {
  const bot = ((await mock("bots.list")).bots as { name: string }[]).map((b) => b.name).filter((n) => !n.includes(":"))[0];
  await mock("mock.vault", { bot, set });
  await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
  await page.goto("/");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible(); // the first chat, once open, takes the view
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="app-keys:${bot}"]`).click();
  await expect(page.getByTestId("app-keys-view")).toBeVisible();
  return bot;
}
const kept = (page: Page) =>
  page.evaluate(() => [document.documentElement.outerHTML, ...[...document.querySelectorAll("input")].map((i) => i.value), JSON.stringify(localStorage), JSON.stringify(sessionStorage), location.href].join("\n"));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("adds an app by keyboard, says where it leads, sends it once and keeps nothing of the key", async ({ page }) => {
  const bot = await open(page);
  await expect(page.getByTestId("ak-row")).toHaveCount(2);
  await expect(page.getByTestId("ak-row").nth(1)).toContainText("It starts a program on this computer.");
  await expect(page.getByTestId("ak-row").nth(1).getByRole("button")).toHaveCount(0);
  await page.getByTestId("ak-add").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("ak-name")).toBeFocused();
  await page.keyboard.type("notion");
  await page.keyboard.press("Tab");
  await page.keyboard.type("mcp.notion.com/mcp");
  await expect(page.getByTestId("ak-where")).toContainText("Hermes connects to mcp.notion.com.");
  await page.keyboard.press("Tab");
  await page.keyboard.type(`${KEY} x`);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-said")).toContainText("A key has no spaces");
  expect(await asked("apps.add")).toEqual([]);
  await page.getByTestId("ak-key").fill(KEY);
  await page.getByTestId("ak-key").press("Enter");
  await expect(page.getByTestId("vl-said")).toHaveText("notion was added to Kami and its key is saved. omher has not tried it.");
  await expect(page.getByTestId("ak-row")).toHaveCount(3);
  await expect(page.getByTestId("ak-add")).toBeFocused();
  expect(await asked("apps.add")).toEqual([{ bot, name: "notion", address: "mcp.notion.com/mcp", key: KEY }]);
  expect(await kept(page)).not.toContain(KEY);
});

test("an address that Hermes would fill in, or that is not allowed, is never sent; a local one is named", async ({ page }) => {
  await open(page);
  await page.getByTestId("ak-add").click();
  await expect(page.getByTestId("ak-may")).toContainText("Hermes, its plugins and programs can use this key in other places too");
  await page.getByTestId("ak-name").fill("bad");
  for (const bad of ["https://x.example/?k=${OPENAI_API_KEY}", "https://x.example/$HOME", "http://x.example", "https://me:pw@x.example", "https://0xa9fea9fe/"]) {
    await page.getByTestId("ak-address").fill(bad);
    await expect(page.getByTestId("ak-where")).toContainText("Enter an https address");
    await page.getByTestId("ak-save").click();
    await expect(page.getByTestId("vl-said")).toContainText("Enter an https address");
  }
  for (const [address, local] of [["https://192.168.0.9/m", true], ["https://nas.local", true], ["https://mcp.linear.app", false]] as const) {
    await page.getByTestId("ak-address").fill(address);
    await expect(page.getByTestId("ak-where")).toContainText("Hermes connects to");
    await expect(page.getByText("This is a computer in your own network.")).toHaveCount(local ? 1 : 0);
  }
  await page.getByTestId("ak-address").fill("https://\u0430pple.com");
  await expect(page.getByTestId("ak-where")).toContainText("xn--pple-43d.com (\u0430pple.com)");
  await page.getByTestId("ak-name").fill("Bad Name");
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("A name has only small letters");
  expect(await asked("apps.add")).toEqual([]);
});

test("a key for an app whose settings changed: nothing is sent, the new address is shown, the second Save works", async ({ page }) => {
  const bot = await open(page);
  await page.getByTestId("ak-set").click();
  await expect(page.getByTestId("ak-may")).toContainText("Hermes, its plugins and programs can use this key in other places too");
  await expect(page.getByTestId("ak-key")).toBeFocused();
  await expect(page.getByTestId("ak-where")).toHaveText("Hermes connects to mcp.linear.app.");
  await page.getByTestId("ak-key").fill(KEY);
  await mock("mock.vault", { bot, set: { apps: [{ ...LINEAR, seen: "h9", site: site("moved.example") }] } });
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("Nothing was sent: the settings of linear changed while this page was open. Check where it leads now. Hermes connects to moved.example.");
  await expect(page.getByTestId("ak-where")).toHaveText("Hermes connects to moved.example.");
  await expect(page.getByTestId("ak-key")).toHaveValue("");
  await page.getByTestId("ak-key").fill(KEY);
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toHaveText("The key of linear is saved for Kami. omher has not tried it.");
  expect((await asked("apps.key_set")).map((c) => c.seen)).toEqual(["h1", "h9"]);
  expect(await kept(page)).not.toContain(KEY);
});

test("each reason why no key can be set here is said, in place of the button", async ({ page }) => {
  const why = { program: "starts a program", locked: "whoever manages this computer", address: "sends no key to this address", oauth: "signs in through the browser", headers: "other headers", taken: "Another setting uses the name" };
  await open(page, { apps: Object.keys(why).map((w) => ({ ...LINEAR, name: w, why: w })) });
  for (const [i, words] of Object.values(why).entries()) await expect(page.getByTestId("ak-row").nth(i)).toContainText(words);
  await expect(page.getByTestId("ak-set")).toHaveCount(0);
});

test("an app that was not added while the person was elsewhere: its form comes back with all but the key", async ({ page }) => {
  const bot = await open(page, { slow: 1500, fail: { "apps.add": "refused" } });
  await page.getByTestId("ak-add").click();
  await page.getByTestId("ak-name").fill("notion");
  await page.getByTestId("ak-address").fill("https://mcp.notion.com/mcp");
  await page.getByTestId("ak-key").fill(KEY);
  await page.getByTestId("ak-save").click();
  await page.getByTestId("settings-nav-providers").click();
  const words = "Hermes did not accept it. Nothing changed. The field was emptied, so type the key again.";
  await expect(page.getByTestId("vl-late")).toContainText(words);
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("ak-name")).toHaveValue("notion");
  await expect(page.getByTestId("ak-address")).toHaveValue("https://mcp.notion.com/mcp");
  await expect(page.getByTestId("ak-key")).toHaveValue("");
  await expect(page.getByTestId("vl-said")).toHaveText(words);
  await expect(page.getByTestId("vl-late")).toHaveCount(0);
  expect(await kept(page)).not.toContain(KEY);
  await mock("mock.vault", { bot, set: { slow: 0, fail: {} } });
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("notion was added to Kami.");
  expect(await asked("apps.add")).toHaveLength(2);
});

test("an old key that stays under another name is named before and after, and nothing is called replaced", async ({ page }) => {
  await open(page, { apps: [{ name: "custom", saved: true, old: ["SHARED_TOKEN"], why: "", seen: "h1", site: { origin: "https://x.example", host: "x.example" } }] });
  const leaves = "The app then uses the new key. The old one stays in the .env file of Kami, as SHARED_TOKEN.";
  await expect(page.getByTestId("ak-set")).toHaveText("Save another key");
  await page.getByTestId("ak-set").click();
  await expect(page.getByTestId("ak-leaves")).toHaveText(leaves);
  await expect(page.getByTestId("ak-form")).not.toContainText(/replace/i);
  await page.getByTestId("ak-key").fill(KEY);
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toHaveText(`The key of custom is saved for Kami. omher has not tried it. ${leaves}`);
});

for (const [code, words] of [
  ["leads_inside", "This address leads to a place that computers keep for themselves, such as a cloud machine's own settings. Nothing was sent. The field was emptied, so type the key again."],
  ["exists", "Kami already has an app called notion. Nothing changed. The field was emptied, so type the key again."],
  ["name_taken", "Another setting of Kami uses the name this key would get. Choose another name. Nothing changed. The field was emptied, so type the key again."],
  ["key_only", "notion was not added, but Hermes may have kept the key in the .env file of Kami. The list, read again just now, does not show notion. The field was emptied, so type the key again."],
  ["timeout", "No answer came, so it is not known whether it worked. The list, read again just now, does not show notion. The field was emptied, so type the key again."],
] as const)
  test(`adding that ends in ${code} says so, keeps the name and address, and sends nothing again`, async ({ page }) => {
    await open(page, { fail: { "apps.add": code } });
    await page.getByTestId("ak-add").click();
    await page.getByTestId("ak-name").fill("notion");
    await page.getByTestId("ak-address").fill("https://mcp.notion.com");
    await page.getByTestId("ak-key").fill(KEY);
    await page.getByTestId("ak-save").click();
    await expect(page.getByTestId("vl-said")).toHaveText(words);
    await expect(page.getByTestId("ak-name")).toHaveValue("notion");
    await expect(page.getByTestId("ak-address")).toHaveValue("https://mcp.notion.com");
    await expect(page.getByTestId("ak-key")).toHaveValue("");
    expect(await asked("apps.add")).toHaveLength(1);
  });

test("a key Hermes left out is not told as saved, and an app that is there closes the form", async ({ page }) => {
  await open(page, { after: { "apps.add": "no_key" } });
  await page.getByTestId("ak-add").click();
  await page.getByTestId("ak-name").fill("notion");
  await page.getByTestId("ak-address").fill("https://mcp.notion.com");
  await page.getByTestId("ak-key").fill(KEY);
  await page.getByTestId("ak-save").click();
  await expect(page.getByTestId("vl-said")).toHaveText("Hermes did not save the key, but it may have changed the settings of notion. The list, read again just now, shows notion.");
  await expect(page.getByTestId("ak-form")).toHaveCount(0);
});

test("what was typed is dropped only after a yes, and a failure told after leaving opens this view again", async ({ page }) => {
  const bot = await open(page);
  await page.getByTestId("ak-add").click();
  await page.getByTestId("ak-name").fill("notion");
  await page.getByTestId("settings-nav-providers").click();
  await expect(page.getByTestId("vl-keep")).toBeFocused();
  await page.getByTestId("vl-keep").click();
  await expect(page.getByTestId("ak-name")).toHaveValue("notion");
  await page.getByTestId("ak-address").fill("https://mcp.notion.com");
  await mock("mock.vault", { bot, set: { slow: 1500, after: { "apps.add": "timeout" } } });
  await page.getByTestId("ak-save").click();
  await page.getByTestId("settings-nav-providers").click();
  await expect(page.getByTestId("vl-late")).toContainText("Apps and keys of Kami");
  await expect(page.getByTestId("vl-late")).toContainText("No answer came");
  await expect(page.getByTestId("vl-late")).toContainText("shows notion");
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("app-keys-view")).toBeVisible();
  await expect(page.getByTestId("ak-row")).toHaveCount(3);
});

for (const lang of ["en", "ko", "ja", "zh"])
  test(`fits 320 px with a form open, light and dark (${lang})`, async ({ page }) => {
    const far = site("a-very-long-name-of-a-server-somewhere.internal.example-company.internal");
    await open(page, { apps: [{ ...LINEAR, saved: true, site: far }, { ...LINEAR, name: "a-very-long-name-of-an-app-that-somebody-gave-it-once-upon-a-time", why: "headers", site: far }] }, lang);
    const shot = (name: string) => page.getByTestId("connections-page").screenshot({ path: test.info().outputPath(`${lang}-${name}.png`) });
    const over = () => page.getByTestId("connections-page").evaluate((el) =>
      [...el.querySelectorAll<HTMLElement>("*")].filter((n) => n.getBoundingClientRect().right > el.getBoundingClientRect().right + 0.5).map((n) => n.className || n.tagName));
    await page.getByTestId("ak-add").click();
    await page.getByTestId("ak-name").fill("notion");
    await page.getByTestId("ak-address").fill("https://192.168.0.9/mcp");
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await shot(colorScheme);
    }
    // the page itself at 320 px, as in vault.spec.ts: the window never gets this narrow, its columns can
    await page.addStyleTag({ content: ".svc{width:320px!important}" });
    expect(await over()).toEqual([]);
    await shot("320");
    await page.getByTestId("ak-cancel").click();
    await page.getByTestId("vl-drop-yes").click();
    await page.getByTestId("ak-set").click();
    expect(await over()).toEqual([]);
  });
