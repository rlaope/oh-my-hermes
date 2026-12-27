// The phone's page as the omh-mobile app carries it (vite.phone-app.config.ts, src/phone/appLink.ts) over the mock
// bridge. The stand-in for the app's Rust side opens the mock's socket for `chat_open` and refuses every command the page
// has no business with.
import { expect, test, type Page } from "@playwright/test";

const PORT = Number(process.env.OMHER_PORT || 5307);
const ORIGIN = `http://${process.env.OMHER_HOST || "127.0.0.1"}:${process.env.OMHER_PHONE_APP_PORT || PORT + 3}`;
const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_PHONE_SHOTS;

test.use({ baseURL: ORIGIN, viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2, storageState: { cookies: [], origins: [] } });

async function open(page: Page, o: { fail?: string; lang?: string; theme?: string } = {}): Promise<void> {
  await page.addInitScript(({ url, fail, lang, theme }) => {
    localStorage.setItem("omher.lang", lang);
    localStorage.setItem("omher.theme", theme);
    const w = window as any;
    Object.assign(w, { fail, calls: [], opened: [], looks: [], target: null });
    w.omhAndroid = {
      takeLaunchTarget: () => { const t = w.target; w.target = null; return t; },
      openLink: (u: string) => (w.opened.push(u), true),
      setPageLook: (...c: unknown[]) => w.looks.push(c),
    };
    const Socket = WebSocket, chats = new Map<number, WebSocket>(), callbacks = new Map<number, (m: unknown) => void>();
    let seq = 0;
    const feed = (channel: { id: number }) => {
      let index = 0;
      return (message: unknown) => callbacks.get(channel.id)?.({ index: index++, message });
    };
    w.__TAURI_INTERNALS__ = {
      transformCallback: (cb: (m: unknown) => void) => (callbacks.set(++seq, cb), seq),
      unregisterCallback: (id: number) => callbacks.delete(id),
      invoke: async (cmd: string, a: any) => {
        w.calls.push(cmd);
        if (cmd === "chat_open") {
          if (w.fail) throw { kind: w.fail, message: "what the computer said" };
          const id = ++seq, ws = new Socket(url), frame = feed(a.onFrame), closed = feed(a.onClose);
          await new Promise((r) => (ws.onopen = r));
          ws.onmessage = (m) => frame(String(m.data));
          ws.onclose = () => closed(null);
          chats.set(id, ws);
          return id;
        }
        if (cmd === "config_get") return { link: { host: "studio.local" } };
        if (cmd === "chat_send") return chats.get(a.id)!.send(a.frame);
        if (cmd === "chat_close") return a.id === null ? null : chats.get(a.id)?.close();
        if (["status", "widget_snapshot_save", "reading_positions_load", "reading_positions_save"].includes(cmd)) return null;
        throw new Error(`${cmd} refused`);
      },
    };
  }, { url: `ws://127.0.0.1:${MOCK}/?token=e2e`, fail: o.fail ?? null, lang: o.lang ?? "en", theme: o.theme ?? "light" });
  await page.goto("/chat/phone.html");
}
const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` });
};
const seen = <T,>(page: Page, key: string): Promise<T> => page.evaluate((k) => (window as any)[k], key);

test("chats through the app's own commands, and opens a link in the phone's browser", async ({ page }) => {
  await open(page);
  await page.getByTestId("phone-bot-kami").click();
  const box = page.locator(".composer textarea");
  await box.fill("hello from the app");
  await page.getByTestId("send").click();
  await expect(page.locator(".thread")).toContainText("hello from the app");
  await page.evaluate(() => {
    const a = document.createElement("a");
    a.href = "https://example.com/a";
    a.textContent = "a link";
    a.id = "probe";
    document.querySelector(".thread")!.append(a);
    a.click();
  });
  expect(await seen(page, "opened")).toEqual(["https://example.com/a"]);
  expect(page.url()).toBe(`${ORIGIN}/chat/phone.html`);
  expect((await seen<unknown[][]>(page, "looks")).at(-1)?.[3]).toBe(true);
  expect(new Set(await seen<string[]>(page, "calls"))).not.toContain("bridge_status");
});

test("Settings leads to the computer's status and to setup, and offers no sign-in, install or push", async ({ page }) => {
  await open(page, { theme: "dark" });
  await page.getByRole("button", { name: "Settings" }).click();
  await expect(page.getByTestId("phone-app-notices")).toBeVisible();
  await expect(page.getByText("Your bots answer from omher on your computer, over SSH.")).toBeVisible();
  await expect(page.locator(".ph-push")).toHaveCount(0);
  await expect(page.locator(".ph-add")).toHaveCount(0);
  await shot(page, "app-settings");
  await page.route("**/index.html", (r) => r.fulfill({ body: "<p>the app's first page</p>", contentType: "text/html" }));
  await page.getByRole("button", { name: "Change or forget this computer" }).click();
  await expect(page).toHaveURL(`${ORIGIN}/index.html#setup`);
});

for (const [fail, says, button] of [
  ["omher_closed", "turn on Settings > General > Phone app", "Try again"],
  ["auth_rejected", "Pair it again", "Check the computer"],
  ["command_failed", "what the computer said", "Try again"],
] as const)
  test(`says why there is no chat: ${fail}`, async ({ page }) => {
    await open(page, { fail });
    const bar = page.locator(".ph-conn");
    await expect(bar).toContainText("Not connected");
    await expect(bar).toContainText(says);
    await shot(page, `app-${fail}`);
    if (button === "Try again") {
      await page.evaluate(() => ((window as any).fail = null));
      await bar.getByRole("button", { name: button }).click();
      await expect(page.getByTestId("phone-bot-kami")).toBeVisible();
      await expect(bar).toHaveCount(0);
    } else {
      // sshd blocks an address that keeps failing to sign in: the refused key was sent once, whatever connections the page has
      const asked = (await seen<string[]>(page, "calls")).filter((c) => c === "chat_open").length;
      await page.waitForTimeout(4000);
      expect((await seen<string[]>(page, "calls")).filter((c) => c === "chat_open").length).toBe(asked);
      await expect(bar.getByRole("button", { name: button })).toBeVisible();
    }
  });

test("a phone that keeps the app from the home network is told apart from a computer that is off", async ({ page }) => {
  await open(page, { fail: "unreachable" });
  const bar = page.locator(".ph-conn");
  await expect(bar).toContainText("The phone can't reach your computer");
  await page.evaluate(() => Object.assign((window as any).omhAndroid, { mayReachNetwork: () => (window as any).may === true, openAppSettings: () => (window as any).opened.push("settings") }));
  await bar.getByRole("button", { name: "Try again" }).click();
  await expect(bar).toContainText("allow Nearby devices");
  await shot(page, "app-no-network");
  await bar.getByRole("button", { name: "Open phone settings" }).click();
  expect(await seen(page, "opened")).toEqual(["settings"]);
  // back from the settings, with the permission
  await page.evaluate(() => (Object.assign(window as any, { may: true, fail: null }), document.dispatchEvent(new Event("visibilitychange")), window.dispatchEvent(new Event("online"))));
  await expect(page.getByTestId("phone-bot-kami")).toBeVisible();
  await expect(bar).toHaveCount(0);
});

for (const lang of ["ko", "ja", "zh"])
  test(`the reason and Settings fit in ${lang}`, async ({ page }) => {
    await open(page, { fail: "unreachable", lang, theme: lang === "ja" ? "dark" : "light" });
    await expect(page.locator(".ph-conn button")).toBeVisible();
    await shot(page, `app-unreachable-${lang}`);
    await page.locator(".ph-tabs button, nav button").last().click();
    await expect(page.getByTestId("phone-app-notices")).toBeVisible();
    await shot(page, `app-settings-${lang}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  });
