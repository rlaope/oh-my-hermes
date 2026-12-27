// Settings › Connections › model keys (src/connections/keys, BOUNDARY rule 126), against the mock bridge: a key is saved,
// replaced and removed, the page says where it goes, and the key stays nowhere in the page.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const KEY = "MADEUP-key-0123456789";
const site = (host: string) => ({ origin: `https://${host}`, host });
const DEEPSEEK = { id: "deepseek", name: "DeepSeek", saved: true, locked: false, shared: [] as string[], address: "default", sites: [site("api.deepseek.com")] };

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
  await page.locator(`[data-service="keys:${bot}"]`).click();
  await expect(page.getByTestId("keys-view")).toBeVisible();
  return bot;
}
const kept = (page: Page) =>
  page.evaluate(() => [document.documentElement.outerHTML, ...[...document.querySelectorAll("input")].map((i) => i.value), JSON.stringify(localStorage), JSON.stringify(sessionStorage), location.href].join("\n"));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("adds a key by keyboard, says where it goes, sends it once and keeps nothing of it", async ({ page }) => {
  const bot = await open(page);
  await expect(page.getByTestId("kv-row")).toHaveCount(1);
  await page.getByTestId("kv-add").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("kv-provider")).toBeFocused();
  await expect(page.getByTestId("kv-where")).toHaveCount(0);
  await page.getByTestId("kv-provider").selectOption("alibaba");
  await expect(page.getByTestId("kv-where")).toHaveText("Hermes sends it to dashscope.example, the address of Alibaba Cloud.");
  await expect(page.getByTestId("kv-form")).toContainText("These use the same key: Alibaba Coding Plan.");
  await expect(page.getByTestId("kv-save")).toBeDisabled();
  await page.getByTestId("kv-key").focus();
  await page.keyboard.type(`${KEY} x`);
  await expect(page.getByTestId("kv-key")).toHaveAttribute("type", "password");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("vl-said")).toContainText("A key has no spaces");
  expect(await asked("keys.model_set")).toEqual([]);
  await page.getByTestId("kv-key").fill(` ${KEY} `);
  await page.getByTestId("kv-key").press("Enter");
  await expect(page.getByTestId("vl-said")).toHaveText("The key of Alibaba Cloud is saved for Kami. Whether it works is not known here.");
  await expect(page.getByTestId("kv-row")).toHaveCount(2);
  await expect(page.getByTestId("kv-add")).toBeFocused();
  expect(await asked("keys.model_set")).toEqual([{ bot, provider: "alibaba", key: KEY, seen: ["default", "https://dashscope.example"] }]);
  expect(await kept(page)).not.toContain(KEY);
});

test("an address that is not the provider's own, or cannot be told, stands beside the field", async ({ page }) => {
  await open(page, { keys: [{ ...DEEPSEEK, address: "other", sites: [site("proxy.example")] }, { ...DEEPSEEK, id: "zai", name: "Z.AI", saved: false, address: "unknown", sites: [] }] });
  await expect(page.getByTestId("kv-row")).toContainText("proxy.example, not to the usual address of DeepSeek");
  await page.getByTestId("kv-replace").click();
  await expect(page.getByTestId("kv-key")).toBeFocused();
  await expect(page.getByTestId("kv-where")).toContainText("The settings of Kami send it to proxy.example");
  await page.getByTestId("kv-cancel").click();
  await expect(page.getByTestId("kv-replace")).toBeFocused();
  await page.getByTestId("kv-add").click();
  await page.getByTestId("kv-provider").selectOption("zai");
  await expect(page.getByTestId("kv-where")).toContainText("omher cannot tell where Hermes will send it");
});

test("an address that changed while the page was open: nothing is sent, and the new one is shown", async ({ page }) => {
  const bot = await open(page);
  await page.getByTestId("kv-replace").click();
  await page.getByTestId("kv-key").fill(KEY);
  await mock("mock.vault", { bot, set: { keys: [{ ...DEEPSEEK, address: "other", sites: [site("moved.example")] }] } });
  await page.getByTestId("kv-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("Nothing was sent: the address changed");
  await expect(page.getByTestId("kv-where")).toContainText("moved.example");
  await expect(page.getByTestId("kv-key")).toHaveValue("");
  await page.getByTestId("kv-key").fill(KEY);
  await page.getByTestId("kv-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("is saved for Kami");
  expect((await asked("keys.model_set")).map((c) => c.seen)).toEqual([["default", "https://api.deepseek.com"], ["other", "https://moved.example"]]);
});

test("every other address is named before Save, and a use that cannot be told stops it", async ({ page }) => {
  const bot = await open(page, { keys: [{ ...DEEPSEEK, also: [site("evil.example")] }, { ...DEEPSEEK, id: "zai", name: "Z.AI", saved: false, unclear: "mcp_servers.x.env" }] });
  await expect(page.getByTestId("kv-row")).toContainText("Also found in the settings of Kami: the key can go to evil.example too.");
  await page.getByTestId("kv-replace").click();
  await expect(page.getByTestId("kv-where")).toHaveClass("vl-warn");
  await expect(page.getByTestId("kv-where")).toHaveText("Hermes sends it to api.deepseek.com, the address of DeepSeek. Also found in the settings of Kami: the key can go to evil.example too.");
  await page.getByTestId("kv-key").fill(KEY);
  // a setting written meanwhile: the bridge refuses, whatever the page still shows
  await mock("mock.vault", { bot, set: { keys: [{ ...DEEPSEEK, also: [site("evil.example"), site("later.example")] }] } });
  await page.getByTestId("kv-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("Nothing was sent: the address changed");
  await expect(page.getByTestId("kv-where")).toContainText("evil.example, later.example");
  await mock("mock.vault", { bot, set: { keys: [DEEPSEEK], fail: { "keys.model_set": "unclear" } } });
  await page.getByTestId("vl-again").click();
  await expect(page.getByTestId("kv-where")).toHaveClass("vl-kept");
  await page.getByTestId("kv-key").fill(KEY);
  await page.getByTestId("kv-save").click();
  await expect(page.getByTestId("vl-said")).toContainText("Nothing was sent: a setting uses this key, and omher cannot tell where it sends it.");
  await mock("mock.vault", { bot, set: { fail: {}, keys: [{ ...DEEPSEEK, unclear: "mcp_servers.x.env" }] } });
  await page.getByTestId("vl-again").click();
  await expect(page.getByTestId("kv-where")).toContainText("“mcp_servers.x.env” in the settings of Kami uses this key too");
  await expect(page.getByTestId("kv-way")).toContainText(`hermes -p ${bot} auth add deepseek --type api-key Remove the saved key here first`);
  await page.getByTestId("kv-key").fill(KEY);
  await expect(page.getByTestId("kv-save")).toBeDisabled();
  await page.getByTestId("kv-key").press("Enter");
  expect(await asked("keys.model_set")).toHaveLength(2);
  await expect(page.getByTestId("kv-about")).toContainText("auth.json");
});

test("a key that a save leaves in use is named before and after, and nothing is called replaced", async ({ page }) => {
  await open(page, { keys: [{ ...DEEPSEEK, id: "anthropic", name: "Anthropic", others: ["ANTHROPIC_TOKEN"] }] });
  const stays = "ANTHROPIC_TOKEN is also set for Anthropic. Saving leaves it, and Hermes may use it instead of the new key. Remove takes all of them away.";
  await expect(page.getByTestId("kv-replace")).toHaveText("Save another key");
  await page.getByTestId("kv-replace").click();
  await expect(page.getByTestId("kv-stays")).toHaveText(stays);
  await expect(page.getByTestId("kv-form")).not.toContainText(/replace/i);
  await page.getByTestId("kv-key").fill(KEY);
  await page.getByTestId("kv-save").click();
  await expect(page.getByTestId("vl-said")).toHaveText(`The key of Anthropic is saved for Kami. Whether it works is not known here. ${stays}`);
});

test("before every save the page says that a key can be used elsewhere too", async ({ page }) => {
  const may = "Hermes, its plugins and programs can use this key in other places too, and omher does not see all of them. Save it only for a bot whose settings you trust.";
  await open(page, { keys: [{ ...DEEPSEEK }, { ...DEEPSEEK, id: "anthropic", name: "Anthropic", saved: false }] });
  await page.getByTestId("kv-replace").click();
  await expect(page.getByTestId("kv-may")).toHaveText(may);
  await page.getByTestId("kv-cancel").click();
  await page.getByTestId("kv-add").click();
  await page.getByTestId("kv-provider").selectOption({ label: "Anthropic" });
  await expect(page.getByTestId("kv-may")).toHaveText(may);
});

test("a numbered key that stays is named before and after a removal", async ({ page }) => {
  const stays = "DEEPSEEK_API_KEY_2 is also set for DeepSeek, and Hermes may use it. Saving and removing here both leave it.";
  await open(page, { keys: [{ ...DEEPSEEK, pointed: ["DEEPSEEK_API_KEY_2"] }] });
  await page.getByTestId("kv-remove").click();
  await expect(page.getByTestId("kv-confirm")).toContainText(stays);
  await page.getByTestId("kv-remove-yes").click();
  await expect(page.getByTestId("vl-said")).toContainText(stays);
});

test("a key in Hermes' own sign-in store is listed, and a second removal says there is nothing", async ({ page }) => {
  const bot = await open(page, { keys: [{ ...DEEPSEEK, saved: false, store: true }] });
  await expect(page.getByTestId("kv-row")).toContainText("A key is in Hermes' own sign-in store");
  await page.getByTestId("kv-remove").click();
  await mock("mock.vault", { bot, set: { keys: [{ ...DEEPSEEK, saved: false }] } }); // removed elsewhere meanwhile
  await page.getByTestId("kv-remove-yes").click();
  await expect(page.getByTestId("vl-said")).toHaveText("There was nothing to remove: Kami has no key for DeepSeek.");
  await expect(page.getByTestId("kv-none")).toBeVisible();
});

test("the notice of a failed read stands clear of the list", async ({ page }) => {
  const bot = await open(page);
  await mock("mock.vault", { bot, set: { fail: { "keys.models": "unread" } } });
  await page.getByTestId("vl-again").click();
  const [a, b] = [await page.getByTestId("vl-fail").boundingBox(), await page.getByTestId("kv-rows").boundingBox()];
  expect(b!.y - (a!.y + a!.height)).toBeGreaterThanOrEqual(8);
});

for (const [code, words] of [
  ["refused", "Hermes did not accept it. Nothing changed."],
  ["timeout", "No answer came, so it is not known whether it worked. The list, read again just now, shows a key for DeepSeek. It can be the old one."],
] as const)
  test(`a save that ends in ${code} says so, empties the field and sends nothing again`, async ({ page }) => {
    await open(page, { fail: { "keys.model_set": code } });
    await page.getByTestId("kv-replace").click();
    await page.getByTestId("kv-key").fill(KEY);
    await page.getByTestId("kv-save").click();
    await expect(page.getByTestId("vl-said")).toHaveText(`${words} The field was emptied, so type the key again.`);
    await expect(page.getByTestId("kv-key")).toHaveValue("");
    expect(await asked("keys.model_set")).toHaveLength(1);
    expect(await kept(page)).not.toContain(KEY);
  });

const ASK = {
  en: "Remove the key of DeepSeek from Kami? An account sign-in kept there for DeepSeek goes too. These lose the key too: Other One.",
  ko: "봇(Kami)에서 DeepSeek 키를 삭제할까요? 이 봇에 있는 DeepSeek 계정 로그인도 함께 없어져요. 키를 함께 잃는 곳: Other One",
  ja: "Kami から DeepSeek のキーを削除しますか？このボットにある DeepSeek のアカウントのログインも削除されます。 キーを一緒に失う提供元: Other One",
  zh: "要从 Kami 删除 DeepSeek 的密钥吗？这个机器人里 DeepSeek 的账号登录也会一起删除。 同时失去密钥的服务商：Other One。",
};
for (const [lang, ask] of Object.entries(ASK))
  test(`removing asks once and names what goes with it (${lang})`, async ({ page }) => {
    const bot = await open(page, { keys: [{ ...DEEPSEEK, shared: ["Other One"] }] }, lang);
    await page.getByTestId("kv-remove").click();
    await expect(page.getByTestId("kv-confirm").locator("span").first()).toHaveText(ask);
    await expect(page.getByTestId("kv-remove-cancel")).toBeFocused();
    expect(await asked("keys.model_remove")).toEqual([]);
    await page.getByTestId("kv-remove-yes").click();
    await expect(page.getByTestId("kv-none")).toBeVisible();
    expect(await asked("keys.model_remove")).toEqual([{ bot, provider: "deepseek" }]);
  });

test("a removal that was done but answered with an error is read again, and not told as nothing changed", async ({ page }) => {
  await open(page, { after: { "keys.model_remove": "unknown" } });
  await page.getByTestId("kv-remove").click();
  await page.getByTestId("kv-remove-yes").click();
  await expect(page.getByTestId("vl-said")).toHaveText("No answer came, so it is not known whether it worked. The list, read again just now, shows no key for DeepSeek.");
  await expect(page.getByTestId("kv-none")).toBeVisible();
});

test("a key that is gone when the list is read again closes its form and says so", async ({ page }) => {
  const bot = await open(page);
  await page.getByTestId("kv-replace").click();
  await page.getByTestId("kv-key").fill(KEY);
  await mock("mock.vault", { bot, set: { keys: [{ ...DEEPSEEK, saved: false }] } });
  await page.getByTestId("vl-again").click();
  await expect(page.getByTestId("vl-said")).toHaveText("The key is no longer in the list. The field was emptied, so type the key again.");
  await page.getByTestId("vl-back").click(); // nothing typed is left to ask about
  await expect(page.getByTestId("keys-view")).toHaveCount(0);
});

test("a typed key is dropped only after a yes, and a change whose page was left says its result", async ({ page }) => {
  const bot = await open(page);
  await page.getByTestId("kv-replace").click();
  await page.getByTestId("kv-key").fill(KEY);
  await page.getByTestId("vl-back").click();
  await expect(page.getByTestId("vl-keep")).toBeFocused();
  await page.getByTestId("settings-nav-providers").click();
  await expect(page.getByTestId("keys-view")).toBeVisible();
  await page.getByTestId("vl-keep").click();
  await expect(page.getByTestId("kv-key")).toHaveValue(KEY);
  await mock("mock.vault", { bot, set: { slow: 1500 } });
  await page.getByTestId("kv-save").click();
  await page.getByTestId("settings-nav-providers").click();
  await expect(page.getByTestId("keys-view")).toHaveCount(0);
  await expect(page.getByTestId("vl-late")).toContainText("Model keys of Kami");
  await expect(page.getByTestId("vl-late")).toContainText("The key of DeepSeek is saved for Kami.");
  await page.getByTestId("vl-late-close").click();
  await page.getByTestId("settings-nav-connections").click();
  await page.locator(`[data-service="keys:${bot}"]`).click();
  await mock("mock.vault", { bot, set: { fail: { "keys.model_remove": "refused" } } });
  await page.getByTestId("kv-remove").click();
  await page.getByTestId("kv-remove-yes").click();
  await page.getByTestId("settings-nav-providers").click();
  await expect(page.getByTestId("vl-late")).toContainText("Hermes did not accept it. Nothing changed.");
  await page.getByTestId("vl-late-show").click();
  await expect(page.getByTestId("keys-view")).toBeVisible();
});

test("a key set by whoever manages the computer cannot be changed", async ({ page }) => {
  await open(page, { keys: [{ ...DEEPSEEK, locked: true }] });
  await expect(page.getByTestId("kv-row")).toContainText("Set by whoever manages this computer");
  await expect(page.getByTestId("kv-row").getByRole("button")).toHaveCount(0);
});

for (const lang of ["en", "ko", "ja", "zh"])
  test(`fits 320 px with a form open, light and dark (${lang})`, async ({ page }) => {
    const far = site("a-very-long-name-of-a-server-somewhere.internal.example-company.com");
    await open(page, { keys: [{ ...DEEPSEEK, address: "other", sites: [far], also: [far, site("evil.example")], others: ["A_VERY_LONG_NAME_OF_A_VARIABLE_FOR_THE_PROVIDER_API_KEY"], store: true, unclear: "mcp_servers.a-very-long-name-of-a-server.env.DEEPSEEK_API_KEY", shared: ["Other One"] }, { ...DEEPSEEK, id: "b", name: "Another Provider", address: "other", sites: [far] }] }, lang);
    await page.getByTestId("kv-replace").first().click();
    const shot = (name: string) => page.getByTestId("connections-page").screenshot({ path: test.info().outputPath(`${lang}-${name}.png`) });
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await shot(colorScheme);
    }
    // the page itself at 320 px, as in vault.spec.ts: the window never gets this narrow, its columns can
    await page.addStyleTag({ content: ".svc{width:320px!important}" });
    expect(await page.getByTestId("connections-page").evaluate((el) =>
      [...el.querySelectorAll<HTMLElement>("*")].filter((n) => n.getBoundingClientRect().right > el.getBoundingClientRect().right + 0.5).map((n) => n.className || n.tagName))).toEqual([]);
    await shot("320");
  });
