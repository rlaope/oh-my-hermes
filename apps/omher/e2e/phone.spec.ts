// The phone's own page (vite.phone.config.ts, src/phone) over the mock bridge: four places, nothing of a terminal, every
// control under a finger, nothing wider than the screen. The stand-in for remote/phone.js answers only the commands the
// allow list (remote/phone-allow.json) names and fails the test's `refused` check for any other.
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test";
import fs from "node:fs";

const PORT = Number(process.env.OMHER_PORT || 5307);
const ORIGIN = `http://${process.env.OMHER_HOST || "127.0.0.1"}:${process.env.OMHER_PHONE_PORT || PORT + 2}`;
const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_PHONE_SHOTS;
const ALLOW = JSON.parse(fs.readFileSync(new URL("../remote/phone-allow.json", import.meta.url), "utf8"));
const COMMANDS: string[] = ALLOW.commands.flatMap((g: { names: string[] }) => g.names);
const OPS: string[] = ALLOW.ops.flatMap((g: { names: string[] }) => g.names);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "ph1") res(msg);
    };
    ws.send(JSON.stringify({ id: "ph1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

type Look = { width?: number; height?: number; lang?: string; theme?: string; storage?: Record<string, string>; path?: string; slow?: string[]; refuse?: Record<string, object>; init?: () => void; route?: (page: Page) => Promise<void> };
async function open(browser: Browser, o: Look = {}): Promise<Page & { ops: Set<string>; sent: Record<string, unknown>[]; urls: string[]; late: Awaited<ReturnType<typeof slow>> }> {
  const context = await browser.newContext({
    baseURL: ORIGIN,
    viewport: { width: o.width ?? 390, height: o.height ?? 844 },
    hasTouch: true,
    isMobile: true,
    deviceScaleFactor: 2,
    storageState: {
      cookies: [],
      origins: [{ origin: ORIGIN, localStorage: Object.entries({
        "omher.lang": o.lang ?? "en", "omher.theme": o.theme ?? "light", ...o.storage,
      }).map(([name, value]) => ({ name, value })) }],
    },
  });
  const page = (await context.newPage()) as Page & { ops: Set<string>; sent: Record<string, unknown>[]; urls: string[]; late: Awaited<ReturnType<typeof slow>> };
  if (o.slow) page.late = await slow(page, o.slow, o.refuse);
  page.ops = new Set();
  page.sent = [];
  page.urls = [];
  page.on("request", (r) => page.urls.push(r.url()));
  page.on("websocket", (ws) => ws.on("framesent", (f) => {
    try {
      const frame = JSON.parse(String(f.payload));
      if (!ws.url().includes(`:${MOCK}`) || !frame.op) return;
      page.ops.add(frame.op);
      page.sent.push(frame);
    } catch { /* not a request */ }
  }));
  await page.addInitScript(({ url, allowed }) => {
    const w = window as any;
    w.__OMHER_RELAY__ = "test";
    w.__refused = [];
    w.__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: (cmd: string) => {
        if (cmd === "bridge_url") return Promise.resolve(url);
        if (!allowed.includes(cmd)) {
          w.__refused.push(cmd);
          return Promise.reject(new Error(`${cmd} refused`));
        }
        return Promise.resolve(cmd === "bridge_status" ? { mode: "local" } : null);
      },
    };
  }, { url: `ws://127.0.0.1:${MOCK}/?token=e2e`, allowed: COMMANDS });
  if (o.init) await page.addInitScript(o.init);
  await o.route?.(page);
  await page.goto(o.path ?? "/");
  await expect(page.getByTestId("phone-bot-kami").or(page.getByTestId("header"))).toBeVisible();
  return page;
}
const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

/** Nothing is wider than the screen, and every control in view takes a 44px finger. */
async function fits(page: Page, where: string) {
  const bad = await page.evaluate(() => {
    const out: string[] = [];
    const w = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth > w) out.push(`page ${document.documentElement.scrollWidth} > ${w}`);
    for (const el of document.querySelectorAll<HTMLElement>(".ph-scroll, .thread, .ph-sheet, .main")) if (el.scrollWidth > el.clientWidth + 1 && !/hidden|clip/.test(getComputedStyle(el).overflowX)) out.push(`${el.className} ${el.scrollWidth} > ${el.clientWidth}: ${[...el.querySelectorAll("*")].filter((x) => x.getBoundingClientRect().right > el.getBoundingClientRect().right + 1).slice(0, 3).map((x) => x.className)}`);
    const top = document.querySelector("dialog[open]") ?? document.body;
    for (const el of top.querySelectorAll<HTMLElement>("button, input, textarea, summary, [role=switch]")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || el.closest("[inert], .md")) continue;
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      const mine = (x: number, y: number) => {
        const hit = document.elementFromPoint(x, y);
        return !!hit && (el.contains(hit) || !!hit.closest("label")?.contains(el));
      };
      if (!mine(cx, cy)) continue; // under a bar: reached by scrolling
      const reach = (dx: number, dy: number) => {
        let n = 0;
        while (n < 23 && mine(cx + dx * (n + 1), cy + dy * (n + 1))) n++;
        return n;
      };
      const wide = reach(-1, 0) + reach(1, 0) + 1, high = reach(0, -1) + reach(0, 1) + 1;
      const list = el.closest(".ph-scroll")?.getBoundingClientRect(); // a control half under its list's edge is reached by scrolling
      const clipped = cy - 24 < (list?.top ?? 0) || cy + 24 > (list?.bottom ?? innerHeight);
      if (wide < 43 || (high < 43 && !clipped)) out.push(`${el.dataset.testid || el.className || el.textContent} ${wide}x${high} box ${Math.round(r.width)}x${Math.round(r.height)} at ${Math.round(r.left)},${Math.round(r.top)}`);
      if (!(el.getAttribute("aria-label") || el.textContent?.trim() || el.title || (el as HTMLInputElement).labels?.length || el.getAttribute("aria-labelledby"))) out.push(`no name: ${el.outerHTML.slice(0, 90)}`);
    }
    return out;
  });
  expect(bad, where).toEqual([]);
}

test.beforeEach(async () => void (await mock("mock.reset")));

for (const [width, height, lang, theme] of [[390, 844, "en", "light"], [390, 844, "ko", "dark"], [320, 568, "ko", "light"], [320, 568, "en", "dark"], [844, 390, "en", "light"]] as const) {
  test(`every place fits a ${width}x${height} screen (${lang}, ${theme})`, async ({ browser }) => {
    await mock("thread.create", { bot: "kami", title: "Release notes" });
    const { room_id } = await mock("rooms.create", { bot: "kami", name: "Release room", members: ["kami", "friren"] });
    await mock("rooms.send", { bot: "kami", room_id, text: "Is the build ready?" });
    const thread = (await mock("thread.list", { bot: "kami" })).threads[0]?.thread;
    const page = await open(browser, { width, height, lang, theme });
    await mock("mock.emit", { events: [
      { event: "approval.request", bot: "kami", request_id: "a1", title: "Run shell command", command: "pnpm build && pnpm test --reporter=verbose", choices: ["once", "session", "deny"] },
      { event: "clarify.request", bot: "friren", request_id: "q1", question: "Which branch should I deploy? main or next." },
    ] });
    await expect(page.getByTestId("phone-tab-needs").locator(".ph-n")).toHaveText("2");
    const at = `${width}-${lang}-${theme}`;
    await shot(page, `bots-${at}`);
    await fits(page, "bots");
    await page.getByTestId(`phone-room-${room_id}`).tap();
    await expect(page.getByTestId("phone-room")).toContainText("Is the build ready?");
    await shot(page, `room-${at}`);
    await fits(page, "room");
    await page.getByTestId("phone-back").tap();
    await page.getByTestId("phone-bot-kami").tap();
    await expect(page.getByTestId("composer")).toBeVisible();
    await page.waitForTimeout(400);
    await shot(page, `chat-${at}`);
    const name = await page.getByTestId("model-label").boundingBox();
    if (name) expect(name.height, "the model's name is one line").toBeLessThan(30);
    expect(await page.getByTestId("model-label").evaluate((e) => e.scrollWidth <= e.clientWidth), "the whole name shows").toBe(true);
    await fits(page, "chat");
    await page.getByTestId("phone-threads").tap();
    await expect(page.getByTestId("phone-thread-main")).toBeVisible();
    await shot(page, `threads-${at}`);
    await fits(page, "threads");
    if (thread) {
      await page.getByTestId(`phone-thread-${thread}`).tap();
      await expect(page.getByTestId("thread-chat")).toBeVisible();
      await page.waitForTimeout(300);
      await shot(page, `thread-${at}`);
      await fits(page, "thread");
      await page.getByTestId("phone-back").tap(); // the thread's Back is the bot's chat
      await expect(page.getByTestId("header")).toBeVisible();
    } else await page.getByTestId("phone-threads-close").tap();
    await page.getByTestId("phone-back").tap();
    await page.getByTestId("phone-tab-needs").tap();
    await page.waitForTimeout(200);
    await shot(page, `needs-${at}`);
    await fits(page, "needs");
    await page.getByTestId("phone-tab-settings").tap();
    await shot(page, `settings-${at}`);
    await fits(page, "settings");
    expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
    expect([...page.ops].filter((op) => !OPS.includes(op))).toEqual([]);
    // what the dev server was asked for; the built chunks are checked in scripts/phone-build.test.mjs
    expect(page.urls.filter((u) => /@xterm|\/src\/(?:main|app\/App|sessions\/(?:sessions|SessionView|SessionPlans|SessionsSection|TermMediaViewer|termShare|term\/(?:engine|TermMenu))|terminal\/(?:Panel|terms|host))\.tsx?/.test(u))).toEqual([]);
    await page.context().close();
  });
}

test("send words and a picture, answer from Needs you, and use only ops on the allow list", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.emit", { held: true, events: [{ event: "approval.request", bot: "friren", request_id: "a9", title: "Run shell command", command: "ls", choices: ["once", "deny"] }] });
  await page.getByTestId("phone-tab-needs").tap();
  await expect(page.getByText("ls", { exact: true })).toBeVisible();
  await page.locator(".ph-needs").getByRole("button", { name: "Allow once" }).tap();
  await expect(page.getByTestId("phone-tab-needs").locator(".ph-n")).toHaveCount(0);
  await page.getByTestId("phone-tab-bots").tap();
  await page.getByTestId("phone-bot-kami").tap();
  const box = page.getByTestId("composer");
  await expect(box).not.toBeFocused(); // opening a chat does not raise the keyboard
  await page.locator("input[type=file]").first().setInputFiles({ name: "shot.png", mimeType: "image/png", buffer: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64") });
  await box.fill("hello from a phone");
  await page.getByRole("button", { name: /^Send/ }).tap();
  await expect(page.locator(".thread")).toContainText("hello from a phone");
  await expect.poll(() => [...page.ops]).toEqual(expect.arrayContaining(["approval.respond", "chat.attach", "chat.send"]));
  expect([...page.ops].filter((op) => !OPS.includes(op))).toEqual([]);
  expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
  await page.context().close();
});

test("a login opens in a sheet, by a tap only: closing answers nothing, Not now declines, and it is sent once", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  await page.getByTestId("composer").tap();
  await mock("mock.ask", { bot: "kami", kind: "secure", card: { origin: "https://xn--pypal-4ve.example", host: "xn--pypal-4ve.example", reads_as: "pаypal.example" } });
  const row = page.getByTestId("secure-ask"), sheet = page.getByTestId("phone-ask-sheet"), entry = page.getByTestId("secure-open");
  await expect(row).toContainText("xn--pypal-4ve.example");
  await expect(row.locator("input")).toHaveCount(0);
  await expect(sheet).toHaveCount(0);
  await expect(page.getByTestId("composer")).toBeFocused(); // nothing took the keyboard
  await entry.tap();
  await expect(sheet.getByTestId("secure-site")).toContainText("https://xn--pypal-4ve.example");
  await expect(sheet.getByTestId("secure-reads")).toContainText("pаypal.example");
  await expect(sheet.getByRole("heading")).toHaveText("Kami");
  await expect(sheet.getByTestId("secure-left")).toBeVisible();
  await expect(sheet.locator("input:focus")).toHaveCount(0);
  for (const b of await sheet.locator("button:visible, input:visible").all()) {
    const box = (await b.boundingBox())!;
    expect(box.height, await b.evaluate((e) => e.outerHTML.slice(0, 90))).toBeGreaterThanOrEqual((await b.getAttribute("data-testid")) === "secure-eye" ? 38 : 44); // Show sits inside its field
  }
  const x = async (l: Locator) => (await l.boundingBox())!.x;
  expect(await x(sheet.getByTestId("secure-enter"))).toBe(await x(sheet.locator("input").first()));
  // three ways to close it: none answers
  for (const close of [() => page.getByTestId("phone-ask-close").tap(), () => page.goBack(), () => page.touchscreen.tap(20, 20)]) {
    await close();
    await expect(sheet).toHaveCount(0);
    await expect(row).toBeVisible();
    await entry.tap();
    await expect(sheet).toBeVisible();
  }
  expect([...page.ops]).not.toContain("secure.respond");
  await sheet.locator("input").first().fill("kim@example.test");
  await sheet.locator("input").nth(1).fill("not-a-real-one");
  await sheet.getByTestId("secure-enter").tap();
  await expect(sheet).toHaveCount(0);
  await expect(page.getByTestId("phone-notice")).toHaveText("Answered");
  expect(page.sent.filter((f) => f.op === "secure.respond").map(({ id: _, ...f }) => f)).toEqual([
    { op: "secure.respond", bot: "kami", request_id: expect.any(String), kind: "vault.save_login", identifier: "kim@example.test", password: "not-a-real-one" },
  ]);
  expect(await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]))).not.toMatch(/not-a-real-one|kim@example/);
  // from the list of what waits, and declined
  await mock("mock.ask", { bot: "kami", kind: "secure", card: { kind: "vault.code" } });
  await page.getByTestId("phone-back").tap();
  await page.getByTestId("phone-tab-needs").tap();
  await page.getByTestId("phone-need").getByTestId("secure-open").tap();
  await sheet.getByTestId("secure-decline").tap();
  await expect(page.getByTestId("phone-notice")).toContainText("You did not enter it");
  expect(page.sent.filter((f) => f.op === "secure.respond").at(-1)).toMatchObject({ kind: "vault.code", decline: true });
  await page.context().close();
});

test("a thread's login names the bot as the person named it, and its closed line shows the whole site", async ({ browser }) => {
  await mock("bots.rename", { bot: "kami", name: "Weekend planner" });
  const { threads: [thread] } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Hotel for May", ago: 60 }] });
  const page = await open(browser, { width: 320 });
  await page.getByTestId("phone-bot-kami").tap();
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  await expect(page.getByTestId("thread-title")).toHaveText("Hotel for May");
  const host = "accounts.long-booking-name.example";
  await mock("mock.emit", { events: [
    { event: "turn.start", bot: "kami", session: thread },
    { event: "secure.request", bot: "kami", session: thread, request_id: "t1", kind: "vault.save_login", origin: `https://${host}`, host },
  ] });
  await page.getByTestId("secure-open").tap();
  const sheet = page.getByTestId("phone-ask-sheet");
  await expect(sheet.getByRole("heading")).toHaveText("Weekend planner");
  await expect(sheet).toContainText("Weekend planner can see the username, not the password.");
  await mock("mock.emit", { events: [{ event: "prompt.expired", bot: "kami", session: thread, request_id: "t1", reason: "timeout" }] });
  await expect(sheet).toHaveCount(0);
  const line = page.getByTestId("card-line");
  await expect(line).toContainText(host);
  await shot(page, "closed-line-320");
  const cut = await line.locator(".line-t").evaluate((e) => [e.scrollWidth - e.clientWidth, e.scrollHeight - e.clientHeight, e.scrollHeight - e.closest(".line")!.clientHeight]);
  for (const over of cut) expect(over).toBeLessThanOrEqual(0);
  await page.context().close();
});

test("an open sheet goes with a line when the login is answered elsewhere or runs out", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  const { request_id } = await mock("mock.ask", { bot: "kami", kind: "secure" });
  await page.getByTestId("secure-open").tap();
  await expect(page.getByTestId("phone-ask-sheet")).toBeVisible();
  await mock("secure.respond", { bot: "kami", request_id, kind: "vault.save_login", decline: true });
  await expect(page.getByTestId("phone-ask-sheet")).toHaveCount(0);
  await expect(page.getByTestId("phone-notice")).toContainText("Answered elsewhere");
  await mock("mock.ask", { bot: "kami", kind: "secure", timeout_ms: 2500 });
  await page.getByTestId("secure-open").tap();
  await expect(page.getByTestId("phone-ask-sheet")).toBeVisible();
  await expect(page.getByTestId("phone-notice")).toContainText("Time ran out");
  await expect(page.getByTestId("phone-ask-sheet")).toHaveCount(0);
  await page.context().close();
});

test("a notice tapped over an open sheet closes it: nothing typed goes to the first bot's request", async ({ browser }) => {
  const page = await open(browser);
  await expect(page.getByTestId("phone-bot-friren")).toBeVisible();
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  await mock("mock.ask", { bot: "kami", kind: "secure" });
  const tap = (data: object) => page.evaluate((d) => {
    navigator.serviceWorker.dispatchEvent(new MessageEvent("message", { data: { type: "omher:notification-click", ...d } }));
  }, data);
  const sheet = page.getByTestId("phone-ask-sheet");
  for (const data of [{ bot: "friren" }, { session: "an-old-terminal-notice" }]) {
    if (!(await page.getByTestId("secure-open").isVisible())) {
      await page.getByTestId("phone-back").tap();
      await page.getByTestId("phone-bot-kami").tap();
    }
    await page.getByTestId("secure-open").tap();
    await sheet.locator("input").first().tap();
    await page.keyboard.type("kim");
    await tap(data);
    await expect(sheet).toHaveCount(0);
    await page.keyboard.type("private");
    if ("bot" in data) await expect(page.getByTestId("header")).toContainText("Friren");
  }
  await page.getByTestId("phone-bot-kami").tap();
  await page.getByTestId("secure-open").tap();
  for (const field of await sheet.locator("input").all()) await expect(field).toHaveValue("");
  expect(page.sent.filter((f) => f.op === "secure.respond")).toEqual([]);
  await page.context().close();
});

test("an open sheet stays through a lost link and takes the code when the bridge raises it again", async ({ browser }) => {
  let drop = () => {};
  const page = await open(browser, { route: (p) => p.routeWebSocket(new RegExp(`:${MOCK}/`), (ws) => {
    const server = ws.connectToServer();
    drop = () => { void ws.close({ code: 1011 }); void server.close(); };
  }) });
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  await mock("mock.ask", { bot: "kami", kind: "secure", card: { kind: "vault.code" } });
  await page.getByTestId("secure-open").tap();
  const sheet = page.getByTestId("phone-ask-sheet");
  await sheet.locator("input").fill("12");
  drop();
  await expect(sheet.getByTestId("secure-err")).toContainText("What you typed was cleared", { timeout: 20_000 });
  await expect(sheet.locator("input")).toHaveValue("");
  await expect(sheet.locator("input")).toBeEditable();
  await sheet.locator("input").fill("123456");
  await sheet.getByTestId("secure-enter").tap();
  await expect(page.getByTestId("phone-notice")).toHaveText("Answered");
  expect(page.sent.filter((f) => f.op === "secure.respond").map((f) => f.value)).toEqual(["123456"]);
  await page.context().close();
});

for (const [way, says] of [
  ["cloudflare", "Answer on your computer, or open omher over Tailscale. This page came through Cloudflare, which could read what you type."],
  ["unknown", "Answer on your computer, or open omher over Tailscale. On this connection someone else could read what you type."],
  ["other", "Answer on your computer. This phone cannot take it right now."], // refused for a reason this page does not know
] as const)
  test(`a phone the bridge takes no login from says why (${way})`, async ({ browser }) => {
    await mock("mock.secure_way", { way });
    const page = await open(browser);
    await page.getByTestId("phone-bot-kami").tap();
    await expect(page.getByTestId("composer")).toBeVisible();
    await mock("mock.ask", { bot: "kami", kind: "secure" });
    const card = page.getByTestId("card-secure");
    await expect(card).toContainText("Log in to a site");
    await expect(card.getByTestId("secure-left")).toBeVisible();
    await expect(card.getByTestId("secure-elsewhere")).toHaveText(says);
    await expect(card.locator("input, button")).toHaveCount(0);
    expect([...page.ops]).not.toContain("secure.respond");
    await page.context().close();
  });

test("a password of the computer has no field on a phone, only a line that a bot waits for it", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  for (const [card, title] of [
    [{ kind: "sudo", waiting: true }, "Enter the sudo password"],
    [{ kind: "vault.unlock_prompt", waiting: true }, "Unlock a password manager"],
    [{ kind: "secret", waiting: true }, "Enter a key"],
    [{ kind: "sudo" }, "Enter the sudo password"], // the bridge sends a phone no such event: a page that got one still takes nothing
  ] as const) {
    await mock("mock.ask", { bot: "kami", kind: "secure", card });
    const last = page.getByTestId("card-secure").last();
    await expect(last).toContainText(title);
    await expect(last.getByTestId("secure-elsewhere")).toHaveText("Enter this on your computer. A phone cannot take it, and with only a phone connected the bot is told no at once.");
    await expect(page.getByTestId("card-secure").locator("input, button")).toHaveCount(0);
    await mock("mock.endTurn", { bot: "kami" });
  }
  expect([...page.ops]).not.toContain("secure.respond");
  await page.context().close();
});

test("a folder chat's ask is answered in Needs you, and nothing there or in its notification opens the chat", async ({ browser }) => {
  const page = await open(browser, { path: "/?omherBot=kami&omherFolder=f1" });
  await expect(page.getByTestId("phone")).toHaveAttribute("data-view", "home");
  await expect(page.getByTestId("phone-needs-none")).toBeVisible();
  await mock("mock.emit", { held: true, events: [{ event: "approval.request", bot: "kami", session: "f1", request_id: "a7", title: "Run shell command", command: "ls", choices: ["once", "deny"] }] });
  const card = page.getByTestId("phone-need");
  await expect(card.getByText("ls", { exact: true })).toBeVisible();
  await expect(card.locator("button.ph-need-who")).toHaveCount(0);
  await card.locator(".ph-need-who").tap();
  await expect(page.getByTestId("phone")).toHaveAttribute("data-view", "home");
  await expect(card.getByRole("button", { name: "Allow once" })).toBeEnabled();
  expect([...page.ops].filter((op) => op === "thread.open")).toEqual([]);
  await shot(page, "folder-ask-mock");
  await page.context().close();
});

/** Goes to the next question, or back to the one before. */
const next = (card: Locator) => card.getByRole("button", { name: "Next", exact: true }).tap();
const back = (card: Locator) => card.getByRole("button", { name: "Back", exact: true }).tap();
const answersSent = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.respond").map((c: any) => c.params.answers);

test("a phone asks one question at a time, shows the answers, and sends them only on Submit", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  await page.getByTestId("phone-bot-kami").tap();
  const card = page.locator(".thread").getByTestId("card-interview");
  const at = card.getByTestId("iv-step");
  await expect(at).toHaveText("1/3");
  await expect(card.getByTestId("iv-question")).toHaveCount(1);
  const read = card.getByText("Question 1 of 3"); // for a screen reader; the eye has "1/3"
  expect((await read.boundingBox())!.width).toBeLessThanOrEqual(1);
  await expect(card.getByRole("button", { name: "Back", exact: true })).toBeDisabled();
  await expect(card.getByRole("button", { name: "Submit" })).toHaveCount(0);
  await expect(card.locator(".iv-num").first()).toBeHidden(); // a number is a key to press
  const skip = card.getByTestId("iv-skip-all");
  for (const n of ["2", "3"]) {
    await expect(skip).toHaveCount(0); // a finger that misses Next must not skip the card
    await next(card);
    await expect(at).toHaveText(`${n}/3`);
  }
  await expect(skip).toHaveCount(0);
  await next(card);
  await expect(skip).toBeVisible(); // nothing answered: offered beside the answers
  for (let i = 0; i < 3; i++) await back(card);
  await card.getByRole("radio", { name: "Users" }).tap();
  await expect(at).toHaveText("1/3"); // a pick can still be changed before Next
  await next(card);
  await expect(at).toHaveText("2/3");
  await expect(card.locator(".iv-step")).toBeFocused();
  await next(card); // left without an answer
  const field = card.locator("input.card-in");
  await field.fill("the beta");
  await field.press("Enter"); // the keyboard's own key goes on, and sends nothing
  const review = card.getByTestId("iv-review");
  await expect(review.locator("li")).toHaveText([/Who is the release note for\?Users/, /Which sections should it have\?no answer/, /Anything to leave out\?the beta/]);
  await expect(card.getByTestId("iv-count")).toHaveText("2 of 3 answered · 1 will be skipped");
  expect(await card.locator(".card-btn").evaluateAll((all) => all.filter((e) => e.getBoundingClientRect().height < 44).map((e) => e.textContent))).toEqual([]);
  await fits(page, "the answers before Submit");
  await review.getByRole("button", { name: "Change: Which sections should it have?" }).tap();
  await expect(at).toHaveText("2/3");
  await card.getByRole("checkbox", { name: "Fixes" }).tap();
  await next(card);
  await expect(field).toHaveValue("the beta");
  await next(card);
  expect(await answersSent()).toEqual([]);
  await page.waitForTimeout(600);
  await card.getByRole("button", { name: "Submit" }).tap();
  await expect.poll(answersSent).toHaveLength(1);
  expect((await answersSent())[0]).toMatchObject({ q1: "Users", q3: "the beta" });
  expect(JSON.stringify((await answersSent())[0].q2)).toContain("Fixes");
  await expect(card).toHaveCount(0);
  await page.context().close();
});

test("a double tap on the last Next does not submit, and a second one on Back does not skip all", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  await page.getByTestId("phone-bot-kami").tap();
  const card = page.locator(".thread").getByTestId("card-interview");
  /** Two taps at one place, as fast as a finger makes them. */
  const twice = async (name: string) => {
    const b = (await card.getByRole("button", { name, exact: true }).boundingBox())!;
    const [x, y] = [b.x + b.width / 2, b.y + b.height / 2];
    await page.touchscreen.tap(x, y);
    await page.waitForTimeout(80);
    await page.touchscreen.tap(x, y);
  };
  await card.getByRole("radio", { name: "Users" }).tap();
  await next(card);
  await next(card);
  await expect(card.getByTestId("iv-step")).toHaveText("3/3");
  // the button that sends, at the very place of the tap: a card at the end of the chat keeps its lower edge
  await card.getByRole("button", { name: "Next", exact: true }).tap();
  await card.getByRole("button", { name: "Submit" }).tap();
  await page.waitForTimeout(300);
  expect(await answersSent()).toEqual([]);
  await expect(card.getByTestId("iv-review")).toBeVisible();
  await back(card);
  await back(card);
  await card.getByRole("checkbox", { name: "Fixes" }).tap();
  await twice("Back");
  await expect(card.getByTestId("iv-step")).toHaveText("1/3");
  await page.waitForTimeout(300);
  expect(await answersSent()).toEqual([]);
  await page.context().close();
});

test("the question on the screen stays when the card is drawn again, and Next leaves the text field", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  await page.getByTestId("phone-bot-kami").tap();
  const card = page.locator(".thread").getByTestId("card-interview");
  await next(card);
  await next(card);
  await card.locator("input.card-in").tap();
  await page.keyboard.type("the beta");
  const saved = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save").map((c: any) => c.params.answer);
  await page.waitForTimeout(800);
  expect(await saved()).toEqual([]);
  // some browsers leave the cursor in the field when a button is pressed
  await card.getByRole("button", { name: "Back", exact: true }).evaluate((b: HTMLElement) => b.click());
  await expect.poll(saved).toEqual(["the beta"]);
  await expect(card.getByTestId("iv-step")).toHaveText("2/3");
  const opened = (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.open").length;
  await mock("mock.emit", { events: [{ event: "chat.resync", bot: "kami" }] });
  await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.open").length).toBeGreaterThan(opened);
  await page.waitForTimeout(500);
  await expect(card.getByTestId("iv-step")).toHaveText("2/3");
  await page.goBack();
  await page.getByTestId("phone-tab-needs").tap();
  await expect(page.getByTestId("phone-need").getByTestId("iv-step")).toHaveText("2/3");
  await page.setViewportSize({ width: 844, height: 390 }); // turned sideways
  await expect(page.getByTestId("phone-need").getByTestId("iv-step")).toHaveText("2/3");
  await expect(page.getByTestId("phone-need").getByTestId("iv-question")).toHaveCount(1);
  expect(await saved()).toEqual(["the beta"]);
  await page.context().close();
});

for (const [width, lang, theme] of [[320, "ko", "light"], [390, "en", "dark"], [390, "ja", "light"], [320, "zh", "dark"]] as const)
  test(`every step of a question card fits a phone, ${width} ${lang} ${theme}`, async ({ browser }) => {
    const page = await open(browser, { width, height: 700, lang, theme });
    await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
    await page.getByTestId("phone-bot-kami").tap();
    const card = page.locator(".thread").getByTestId("card-interview");
    for (const step of ["1", "2", "3", "answers"]) {
      if (step === "answers") await expect(card.getByTestId("iv-review")).toBeVisible();
      else await expect(card.getByTestId("iv-step")).toHaveText(`${step}/3`);
      if (step === "2") await card.getByRole("checkbox").first().tap();
      await fits(page, `question step ${step}`);
      const nav = card.locator(".iv-nav > .card-btn");
      const boxes = await nav.evaluateAll((all) => all.map((e) => e.getBoundingClientRect()).map((b) => [Math.round(b.top), b.height]));
      expect(new Set(boxes.map((b) => b[0])).size, `one row on step ${step}`).toBe(1);
      for (const b of boxes) expect(b[1]).toBeGreaterThanOrEqual(44);
      await shot(page, `question-step-${step}-${width}-${lang}-${theme}-mock`);
      if (step !== "answers") await card.locator(".iv-fwd").tap();
    }
    await page.context().close();
  });

test("picks on a phone's question card are back after a reload, every row takes a finger, and only new answers go late", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 14_000 });
  await page.getByTestId("phone-tab-needs").tap();
  const card = page.getByTestId("phone-need").getByTestId("card-interview");
  await expect(card).toContainText("Answers you picked or finished typing go to the bot when time runs out.");
  await card.getByRole("radio", { name: "Users" }).tap();
  await next(card);
  await card.getByRole("checkbox", { name: "Fixes" }).tap();
  const saves = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save").length;
  await expect.poll(saves).toBe(2);
  for (const h of await card.locator(".iv-chip").evaluateAll((rows) => rows.map((r) => r.getBoundingClientRect().height))) expect(h).toBeGreaterThanOrEqual(44);
  await fits(page, "question card in Needs you");
  await shot(page, "question-needs-mock");
  await page.reload();
  await page.getByTestId("phone-bot-kami").tap();
  const again = page.locator(".thread").getByTestId("card-interview");
  await expect(again.getByTestId("iv-step")).toHaveText("3/3"); // the first one still without an answer
  await back(again);
  await expect(again.getByRole("checkbox", { name: "Fixes" })).toBeChecked();
  await back(again);
  await expect(again.getByRole("radio", { name: "Users" })).toBeChecked();
  for (const h of await again.locator(".iv-chip").evaluateAll((rows) => rows.map((r) => r.getBoundingClientRect().height))) expect(h).toBeGreaterThanOrEqual(44);
  await shot(page, "question-chat-mock");
  const late = page.getByRole("button", { name: "Answer anyway" });
  await expect(late).toBeVisible({ timeout: 20_000 });
  expect((await late.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await expect(page.getByTestId("card-line")).toContainText("the bot got 2 of 3 answers");
  expect(await saves()).toBe(2);
  await late.tap();
  const form = page.getByTestId("card-late-form");
  for (const h of await form.locator(".iv-chip, .card-in").evaluateAll((all) => all.map((r) => r.getBoundingClientRect().height))) expect(h).toBeGreaterThanOrEqual(44);
  // the button is drawn smaller than the area that takes the tap
  expect(await form.locator(".card-btn").evaluate((el) => {
    el.scrollIntoView({ block: "center" });
    const r = el.getBoundingClientRect();
    return [-21, 0, 21].every((dy) => el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2 + dy)));
  })).toBe(true);
  await shot(page, "question-late-mock");
  await form.locator("input.card-in").last().fill("the beta");
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await form.getByRole("button", { name: "Send as a message" }).tap();
  await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.send").at(-1)?.params.text).toMatch(/^My answers to your questions:\n- .+\n  → the beta$/);
  expect([...page.ops].filter((op) => !OPS.includes(op))).toEqual([]);
  await page.context().close();
});

test("the phone's Back leaves an answer's text field: its text is kept, and the end takes no focus later", async ({ browser }) => {
  const page = await open(browser);
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 9_000 });
  await page.getByTestId("phone-bot-kami").tap();
  const card = page.locator(".thread").getByTestId("card-interview");
  await next(card);
  await next(card);
  await card.locator("input.card-in").fill("the beta");
  await page.goBack();
  await expect(page.getByTestId("phone")).toHaveAttribute("data-view", "home");
  await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save").map((c: any) => c.params.answer)).toEqual(["the beta"]);
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("card-line")).toContainText("the bot got 1 of 3 answers", { timeout: 12_000 });
  await expect(page.getByTestId("card-late-form")).toHaveCount(0);
  await page.context().close();
});

for (const how of ["the link drops", "the bridge asks for the chat to be read again", "the person goes Back"])
  test(`half-typed text on a phone does not replace the computer's newer answer when ${how}`, async ({ browser }) => {
    const links: (() => void)[] = [];
    const page = await open(browser);
    await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
      ws.connectToServer();
      links.push(() => void ws.close());
    });
    await page.reload();
    await mock("mock.ask", { bot: "kami", kind: "interview" });
    await page.getByTestId("phone-bot-kami").tap();
    const card = page.locator(".thread").getByTestId("card-interview");
    const field = card.locator("input.card-in");
    await next(card);
    await next(card);
    await field.tap();
    await page.keyboard.type("old words");
    const ask = (await mock("mock.asked", { bot: "kami" })).asks.at(-1);
    expect(await mock("clarify.save", { bot: "kami", request_id: ask.request_id, question_id: "q3", answer: "newer words", rev: 0 })).toEqual({ saved: true, rev: 1 });
    const opened = (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.open").length;
    if (how === "the link drops") {
      links.forEach((f) => f());
      await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.open").length, { timeout: 20_000 }).toBeGreaterThan(opened);
    } else if (how === "the person goes Back") await page.goBack();
    else {
      await mock("mock.emit", { events: [{ event: "chat.resync", bot: "kami" }] });
      await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.open").length).toBeGreaterThan(opened);
      await page.waitForTimeout(1500);
      expect((await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save")).toHaveLength(1);
      await field.evaluate((e: HTMLElement) => e.blur());
    }
    await page.waitForTimeout(2000);
    expect((await mock("mock.asked", { bot: "kami" })).asks.at(-1).answers).toEqual({ q3: "newer words" });
    if (how === "the person goes Back") await page.getByTestId("phone-bot-kami").tap();
    await expect(card.getByTestId("ask-saved")).toHaveText("Saved so far: Anything to leave out? → newer words", { timeout: 20_000 });
    await expect(field).toHaveValue("old words");
    await shot(page, "question-two-pages-mock");
    await page.context().close();
  });

test("a pick the bridge refuses from a phone is said to be not saved", async ({ browser }) => {
  const page = await open(browser, { slow: [], refuse: { "clarify.save": { ok: false, error: { code: "forbidden", message: "clarify.save is not available from a phone" } } } });
  page.late.letGo();
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  await page.getByTestId("phone-tab-needs").tap();
  const card = page.getByTestId("phone-need").getByTestId("card-interview");
  await card.getByRole("radio", { name: "Users" }).tap();
  await expect(card).toContainText("Some answers here are not saved. They go to the bot only when you press Submit.");
  await expect(card).not.toContainText("go to the bot when time runs out");
  await fits(page, "a pick that is not saved");
  await shot(page, "question-not-saved-mock");
  await page.context().close();
});

/** A slow link: the bridge's answers to these ops wait until let go, and `refuse` gives an op an answer of its own.
 *  `cut` drops it for good. */
async function slow(page: Page, ops: string[], refuse: Record<string, object> = {}) {
  const kept: (() => void)[] = [];
  const links = new Set<() => Promise<void>>();
  const asked: string[] = [];
  let open = false, down = false;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    if (down) return void ws.close();
    const server = ws.connectToServer();
    const waiting = new Set<string>();
    links.add(async () => { await ws.close(); await server.close(); });
    ws.onMessage((m) => {
      const f = JSON.parse(String(m));
      if (refuse[f.op]) {
        const answer = () => ws.send(JSON.stringify({ id: f.id, ...refuse[f.op] }));
        return void (open ? answer() : kept.push(answer));
      }
      if (ops.includes(f.op)) {
        waiting.add(f.id);
        asked.push(`${f.op} ${f.bot}`);
      }
      server.send(m);
    });
    server.onMessage((m) => {
      const id = JSON.parse(String(m)).id;
      if (!open && id && waiting.delete(id)) kept.push(() => ws.send(m));
      else ws.send(m);
    });
  });
  return {
    kept,
    asked,
    letGo: () => { open = true; kept.splice(0).forEach((f) => f()); },
    cut: async () => { down = true; for (const f of links) await f(); },
  };
}
const SIDE = ["elsewhere.list", "routines.list", "models.options", "projects.list", "chat.open"];
const sentTo = async (text: string) => (await mock("mock.calls")).calls.filter((c: any) => c.op === "chat.send" && c.params.text === text).map((c: any) => [c.params.bot, c.params.session ?? "main"]);

test("a thread opens at the tap on a slow link, and what is typed right after goes to it", async ({ browser }) => {
  await mock("thread.create", { bot: "kami", title: "Release notes" });
  const { thread } = (await mock("thread.list", { bot: "kami" })).threads[0];
  const page = await open(browser, { slow: SIDE });
  await page.getByTestId("phone-bot-kami").tap();
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  await expect(page.getByTestId("thread-chat")).toBeVisible({ timeout: 1500 });
  await page.getByTestId("composer").fill("only for the thread");
  await page.getByRole("button", { name: /^Send/ }).tap();
  await expect.poll(() => sentTo("only for the thread")).toEqual([["kami", thread]]);
  page.late.letGo();
  await page.waitForTimeout(300);
  await expect(page.getByTestId("thread-chat")).toContainText("only for the thread");
  expect(await sentTo("only for the thread")).toEqual([["kami", thread]]);
  await page.context().close();
});

test("a late answer does not bring back the chat the person left", async ({ browser }) => {
  await mock("thread.create", { bot: "kami", title: "Release notes" });
  const { thread } = (await mock("thread.list", { bot: "kami" })).threads[0];
  const page = await open(browser, { slow: [...SIDE, "thread.open"] });
  await page.getByTestId("phone-bot-kami").tap();
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  while (await page.getByTestId("phone-back").isVisible()) await page.getByTestId("phone-back").tap();
  await page.getByTestId("phone-bot-friren").tap();
  await expect(page.getByTestId("header")).toContainText(/friren/i);
  await page.getByTestId("composer").fill("for the second bot");
  page.late.letGo();
  await page.waitForTimeout(500);
  await expect(page.getByTestId("header")).toContainText(/friren/i);
  await expect(page.getByTestId("thread-chat")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("for the second bot");
  await page.getByRole("button", { name: /^Send/ }).tap();
  await expect.poll(() => sentTo("for the second bot")).toEqual([["friren", "main"]]);
  await page.context().close();
});

test("a notification waits for the thread list with no message box open, and its late answer leaves a person who moved on alone", async ({ browser }) => {
  await mock("thread.create", { bot: "friren", title: "Deploy" });
  const { thread } = (await mock("thread.list", { bot: "friren" })).threads[0];
  const page = await open(browser, { path: `/?omherBot=friren&omherFolder=${encodeURIComponent(thread)}`, slow: [...SIDE, "thread.list"] });
  await expect(page.getByTestId("phone-bot-friren")).toBeVisible();
  await expect.poll(() => page.late.kept.length).toBeGreaterThan(0);
  await expect(page.getByTestId("composer")).toHaveCount(0); // which chat it is is not known yet: nothing to type in
  page.late.letGo();
  await expect(page.getByTestId("thread-chat")).toBeVisible();
  await page.getByTestId("composer").fill("from the notification");
  await page.getByRole("button", { name: /^Send/ }).tap();
  await expect.poll(() => sentTo("from the notification")).toEqual([["friren", thread]]);
  await expect(page.getByTestId("thread-chat")).toContainText("from the notification");
  await page.context().close();

  const left = await open(browser, { path: "/?omherBot=kami&omherFolder=f1", slow: [...SIDE, "thread.list"] });
  while (await left.getByTestId("phone-back").isVisible()) await left.getByTestId("phone-back").tap();
  await left.getByTestId("phone-bot-friren").tap();
  await expect(left.getByTestId("header")).toContainText(/friren/i);
  left.late.letGo();
  await left.waitForTimeout(500);
  await expect(left.getByTestId("header")).toContainText(/friren/i);
  await left.context().close();
});

for (const [where, away] of [
  ["a room", async (p: Page, room: string) => { await p.getByTestId(`phone-room-${room}`).tap(); await expect(p.getByTestId("phone-room")).toBeVisible(); await p.getByTestId("phone-back").tap(); }],
  ["another tab", async (p: Page) => { await p.getByTestId("phone-tab-settings").tap(); await p.getByTestId("phone-tab-bots").tap(); }],
] as const)
  test(`a notification's late thread does not open for a person who went to ${where} and came back`, async ({ browser }) => {
    await mock("thread.create", { bot: "friren", title: "Deploy" });
    const { thread } = (await mock("thread.list", { bot: "friren" })).threads[0];
    const room = await roomOf();
    const page = await open(browser, { path: `/?omherBot=friren&omherFolder=${encodeURIComponent(thread)}`, slow: ["thread.list"] });
    await expect.poll(() => page.late.asked.includes("thread.list friren")).toBe(true);
    await away(page, room);
    await expect(page.getByTestId("phone-bot-friren")).toBeVisible();
    page.late.letGo();
    await page.waitForTimeout(500);
    await expect(page.getByTestId("phone-bot-friren")).toBeVisible();
    await expect(page.getByTestId("thread-chat")).toHaveCount(0);
    await page.context().close();
  });

test("a notification whose thread list fails says that the chat did not open", async ({ browser }) => {
  const no = { ok: false, error: { code: "gateway", message: "no answer" } };
  const page = await open(browser, { path: "/?omherBot=friren&omherFolder=t1", slow: [], refuse: { "thread.list": no } });
  await expect.poll(() => page.late.kept.length).toBeGreaterThan(0);
  page.late.letGo();
  await expect(page.getByTestId("phone-notice")).toContainText("Couldn’t load the conversation list", { timeout: 10_000 }); // after the page's own retries
  await expect(page.getByTestId("phone-bot-friren")).toBeVisible(); // not Needs you, which would say that nothing waits
  await page.waitForTimeout(5500);
  await expect(page.getByTestId("phone-notice")).toBeVisible(); // a failure stays until it is closed
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    const [line, row] = [(await page.getByTestId("phone-notice").boundingBox())!, (await page.locator(".ph-list .ph-row").first().boundingBox())!];
    expect(row.y, `the first bot at ${width}px`).toBeGreaterThanOrEqual(line.y + line.height);
  }
  await fits(page, "bots with a line");
  await shot(page, "failed-list");
  await page.getByTestId("phone-bot-friren").tap(); // it works now: the line is about an open that is past
  await expect(page.getByTestId("header")).toBeVisible();
  await expect(page.getByTestId("phone-notice")).toHaveCount(0);
  await page.context().close();
});

/** The page behind another app, or in front again. */
const front = (page: Page, on: boolean) => page.evaluate((v) => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (v ? "visible" : "hidden") });
  document.dispatchEvent(new Event("visibilitychange"));
}, on);

test("the app's icon counts what waits, and is cleared when nothing does", async ({ browser }) => {
  const page = await open(browser, { slow: [], init: () => {
    const w = window as any;
    w.__icon = null; // what a push left there is not known to the page
    Object.assign(navigator, { setAppBadge: async (n: number) => { w.__icon = n; }, clearAppBadge: async () => { w.__icon = 0; } });
  } });
  const icon = () => page.evaluate(() => (window as any).__icon);
  await expect.poll(icon).toBe(0); // a number that an answered push left goes
  await mock("mock.emit", { held: true, events: [
    { event: "approval.request", bot: "friren", request_id: "i1", title: "Run shell command", command: "ls", choices: ["once", "deny"] },
    { event: "turn.start", bot: "kami" }, { event: "message", bot: "kami", id: "i2", role: "assistant", ts: Date.now() / 1000, text: "Done." }, { event: "turn.end", bot: "kami", outcome: "done" },
  ] });
  await expect.poll(icon).toBe(2);
  await expect(page).toHaveTitle("(2) omher");
  await front(page, false);
  await page.evaluate(() => { (window as any).__icon = 7; }); // a push came while the page was behind
  await front(page, true);
  await expect.poll(icon).toBe(2);
  await page.getByTestId("phone-bot-kami").tap();
  await expect.poll(icon).toBe(1);
  await page.getByTestId("phone-back").tap();
  await page.getByTestId("phone-tab-needs").tap();
  await page.locator(".ph-needs").getByRole("button", { name: "Allow once" }).tap();
  await expect.poll(icon).toBe(0);
  await expect(page).toHaveTitle("omher");
  await page.late.cut(); // what waits is not known without the link: the number stays as it is
  await page.evaluate(() => { (window as any).__icon = 3; });
  await front(page, true);
  await page.waitForTimeout(200);
  expect(await icon()).toBe(3);
  await page.context().close();
});

test("the server hears which chat is on the screen, so no notification comes for it", async ({ browser }) => {
  await mock("thread.create", { bot: "kami", title: "Release notes" });
  const { thread } = (await mock("thread.list", { bot: "kami" })).threads[0];
  const page = await open(browser, { init: () => {
    const w = window as any;
    w.__seen = null;
    w.__OMHER_PUSH__ = { health: async () => ({}), supported: () => false, focus: async (at: object) => { w.__seen = at; } };
  } });
  const seen = () => page.evaluate(() => (window as any).__seen);
  await expect.poll(seen).toEqual({ bot: "", session: "", focused: true });
  await page.getByTestId("phone-bot-kami").tap();
  await expect.poll(seen).toEqual({ bot: "kami", session: "", focused: true });
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  await expect.poll(seen).toEqual({ bot: "kami", session: thread, focused: true });
  await front(page, false);
  await expect.poll(async () => (await seen()).focused).toBe(false);
  await front(page, true);
  await expect.poll(seen).toEqual({ bot: "kami", session: thread, focused: true });
  await page.context().close();
});

test("a room that cannot be read says why", async ({ browser }) => {
  const id = await roomOf(1);
  const page = await open(browser, { slow: [], refuse: { "rooms.log": { ok: false, error: { code: "gateway", message: "no answer" } } } });
  await page.getByTestId(`phone-room-${id}`).tap();
  await expect.poll(() => page.late.kept.length).toBeGreaterThan(0);
  page.late.letGo();
  await expect(page.locator(".ph-err")).toContainText("no answer");
  await page.context().close();
});

test("a card in Needs you opens its thread at the tap on a slow link", async ({ browser }) => {
  await mock("thread.create", { bot: "friren", title: "Deploy" });
  const { thread } = (await mock("thread.list", { bot: "friren" })).threads[0];
  const page = await open(browser, { slow: SIDE });
  await mock("mock.emit", { held: true, events: [{ event: "approval.request", bot: "friren", session: thread, request_id: "a8", title: "Run shell command", command: "ls", choices: ["once", "deny"] }] });
  await page.getByTestId("phone-tab-needs").tap();
  await page.locator("button.ph-need-who").tap();
  await expect(page.getByTestId("thread-chat")).toBeVisible({ timeout: 1500 });
  await page.context().close();
});

test("a web link opens in the phone's browser, and any other link says why it does not", async ({ browser }) => {
  const page = await open(browser);
  await page.context().route(/example\.(?:com|org)|github\.com/, (r) => r.fulfill({ contentType: "text/html", body: "<title>web</title>" }));
  await page.getByTestId("phone-bot-friren").tap();
  await expect(page.getByTestId("composer")).toBeVisible();
  const id = "abcdef2345";
  await mock("mock.emit", { events: [{ event: "turn.start", bot: "friren" }, { event: "message", bot: "friren", id: "links", role: "assistant", ts: Date.now() / 1000, text: [
    "[the guide](https://example.com/guide)", "https://example.org/plain", "https://github.com/acme/site/pull/7", "[mail](mailto:someone@example.com)",
    "[on the computer](http://localhost:3000/app)", "[loop](http://127.0.0.1:8080/)", "[with a name](https://user:pw@example.com/)", "[inside](/settings)", `omher://terminal/${id}`, "[no slashes](http:example.com/odd)",
  ].join("\n\n") }, { event: "turn.end", bot: "friren", outcome: "done" }] });
  const links = page.locator(".thread a");
  await expect(links).toHaveCount(10);
  for (const [i, url] of [[0, "https://example.com/guide"], [1, "https://example.org/plain"], [2, "https://github.com/acme/site/pull/7"], [9, "http://example.com/odd"]] as const) {
    const [tab] = await Promise.all([page.context().waitForEvent("page"), links.nth(i).tap()]);
    await tab.waitForLoadState();
    expect(tab.url()).toBe(url);
    expect(await tab.evaluate(() => [window.opener === null, document.referrer])).toEqual([true, ""]);
    await tab.close();
    await expect(page.getByTestId("phone-notice")).toHaveCount(0);
  }
  const before = page.url();
  for (const [i, why] of [[3, /Only plain web links/], [4, /only works on the computer/i], [5, /only works on the computer/i], [6, /Only plain web links/], [7, /Only plain web links/]] as const) {
    await links.nth(i).tap();
    await expect(page.getByTestId("phone-notice")).toContainText(why);
    await page.getByTestId("phone-notice").getByRole("button").tap();
    await expect(page.getByTestId("phone-notice")).toHaveCount(0);
  }
  await page.getByTestId("term-link").tap();
  await expect(page.getByTestId("phone-notice")).toContainText("Terminals");
  expect(page.context().pages()).toHaveLength(1);
  expect(page.url()).toBe(before);
  expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
  await page.context().close();
});

test("a picture opens on a phone, and another file says it is on the computer", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-default").tap();
  const media = page.getByTestId("media").first();
  await media.getByTestId("media-image").tap();
  await expect(page.getByTestId("lightbox")).toBeVisible();
  await page.getByTestId("lightbox").tap();
  await expect(page.getByTestId("lightbox")).toHaveCount(0);
  await expect(page.getByTestId("media-reveal")).toHaveCount(0); // no Finder here
  await page.getByTestId("media-file").first().getByRole("button").first().tap();
  await expect(page.getByTestId("phone-notice")).toContainText("Open this file in omher on the computer");
  await shot(page, "file-notice");
  expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
  await page.context().close();
});

test("the line that says why a tap did nothing leaves Back free and goes away by itself", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-default").tap();
  const row = page.getByTestId("media-file").first();
  await expect(row.getByTestId("media-file-name")).toBeVisible();
  await expect(row.getByRole("button")).toHaveCount(1); // its name: no side panel, Finder or path to copy here
  await row.getByRole("button").tap();
  const notice = page.getByTestId("phone-notice");
  await expect(notice).toBeVisible();
  const [line, head] = [(await notice.boundingBox())!, (await page.getByTestId("header").boundingBox())!];
  expect(line.y).toBeGreaterThanOrEqual(head.y + head.height);
  await expect(notice).toHaveCount(0, { timeout: 7000 });
  await row.getByRole("button").tap();
  await expect(notice).toBeVisible();
  await page.getByTestId("phone-back").tap(); // not under the line
  await expect(page.getByTestId("phone-bot-kami")).toBeVisible();
  await page.context().close();
});

const roomOf = async (lines = 0) => {
  const { room_id } = await mock("rooms.create", { name: "Launch", members: ["kami", "friren"] });
  for (let i = 1; i <= lines; i++) await mock("rooms.send", { room_id, text: `line ${i}` });
  return room_id as string;
};

test("words typed in a room while a message goes out stay, and a refused message comes back before them", async ({ browser }) => {
  const id = await roomOf();
  const page = await open(browser, { slow: ["rooms.send"] });
  await page.getByTestId(`phone-room-${id}`).tap();
  const box = page.getByTestId("phone-room-input");
  await box.fill("first");
  await page.getByTestId("phone-room-send").tap();
  await expect(box).toHaveValue("");
  await box.fill("second");
  await expect.poll(() => page.late.kept.length).toBe(1);
  page.late.letGo();
  await expect(page.getByTestId("phone-room")).toContainText("first");
  await expect(box).toHaveValue("second");
  await page.context().close();

  const no = [{ ok: false, error: { code: "bad_request", message: "refused" } }, { ok: true, result: { accepted: false, driver_started: false } }];
  for (const answer of no)
    for (const since of ["", "typed since"]) {
      const refused = await open(browser, { slow: ["rooms.send"], refuse: { "rooms.send": answer } });
      await refused.getByTestId(`phone-room-${id}`).tap();
      const again = refused.getByTestId("phone-room-input");
      await again.fill("third");
      await refused.getByTestId("phone-room-send").tap();
      await expect(again).toHaveValue("");
      if (since) await again.fill(since);
      await expect.poll(() => refused.late.kept.length).toBe(1);
      refused.late.letGo();
      await expect(refused.locator(".ph-err")).toContainText(/refused|was not sent/);
      await expect(again).toHaveValue(since ? `third\n${since}` : "third");
      await refused.context().close();
    }
});

test("a room message refused after the person left the room and came back is in the box, and a line says so", async ({ browser }) => {
  const id = await roomOf();
  for (const since of ["", "typed since"]) {
    const page = await open(browser, { slow: ["rooms.send"], refuse: { "rooms.send": { ok: false, error: { code: "bad_request", message: "refused" } } } });
    await page.getByTestId(`phone-room-${id}`).tap();
    const box = page.getByTestId("phone-room-input");
    await box.fill("third");
    await page.getByTestId("phone-room-send").tap();
    await expect.poll(() => page.late.kept.length).toBe(1);
    await page.getByTestId("phone-back").tap();
    await page.getByTestId(`phone-room-${id}`).tap();
    await expect(box).toHaveValue("");
    if (since) await box.fill(since);
    page.late.letGo();
    await expect(box).toHaveValue(since ? `third\n${since}` : "third");
    await expect(page.getByTestId("phone-notice")).toContainText("The message was not sent");
    await page.context().close();
  }
});

test("a new room message leaves a person who reads further up where they are", async ({ browser }) => {
  const id = await roomOf(40);
  const page = await open(browser);
  await page.getByTestId(`phone-room-${id}`).tap();
  const log = page.getByTestId("phone-room");
  const left = () => log.evaluate((e) => Math.round(e.scrollHeight - e.scrollTop - e.clientHeight));
  const arrives = async (text: string) => {
    await mock("rooms.send", { room_id: id, text });
    await mock("mock.emit", { events: [{ event: "rooms.changed", bot: "kami", room_ids: [id] }] });
    await expect(log).toContainText(text);
    await page.waitForTimeout(150);
  };
  await expect(log).toContainText("line 40");
  await expect.poll(left).toBeLessThan(5);
  await arrives("at the bottom");
  expect(await left()).toBeLessThan(5);
  await log.evaluate((e) => { e.scrollTop = 100; });
  await page.waitForTimeout(100);
  await arrives("while reading");
  expect(await log.evaluate((e) => e.scrollTop)).toBe(100);
  await page.getByTestId("phone-room-input").fill("my own");
  await page.getByTestId("phone-room-send").tap();
  await expect(log).toContainText("my own");
  await expect.poll(left).toBeLessThan(5);
  await page.context().close();
});

test("a room says when the link to the computer is down", async ({ browser }) => {
  const id = await roomOf(1);
  const page = await open(browser, { slow: [] });
  await page.getByTestId(`phone-room-${id}`).tap();
  await expect(page.getByTestId("phone-room")).toContainText("line 1");
  await expect(page.getByTestId("phone-connection")).toHaveCount(0);
  await page.late.cut();
  await expect(page.getByTestId("phone-connection")).toBeVisible();
  await page.context().close();
});

test("a phone starts no Persistent Mode and looks for no files", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-kami").tap();
  const box = page.getByTestId("composer");
  await box.fill("/persistent start fix the build");
  await page.getByRole("button", { name: /^Send/ }).tap();
  await expect(page.getByText("Persistent Mode is started and resumed in omher on the computer.")).toBeVisible();
  await expect(box).toHaveValue("/persistent start fix the build");
  expect(page.ops.has("chat.persistent")).toBe(false);
  await box.fill("look at @src");
  await page.waitForTimeout(500);
  expect([...page.ops].filter((op) => !OPS.includes(op))).toEqual([]);
  await page.context().close();
});

test("a new phone lists every bot, and those the computer joins over SSH, without asking for any link itself", async ({ browser }) => {
  const page = await open(browser);
  const all = (await mock("bots.list")).bots.map((b: { name: string }) => `phone-bot-${b.name}`).sort();
  const listed = () => page.locator("[data-testid^=phone-bot-]").evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.testid!).sort());
  expect(all.length).toBeGreaterThan(1);
  await expect.poll(listed).toEqual(all);
  const { bots } = await mock("peers.attach", { peer: "mini", label: "Mac mini", host: "demo@mini.example", url: `ws://127.0.0.1:${MOCK}/?token=${"0".repeat(32)}` });
  await expect.poll(listed).toEqual([...all, ...bots.map((b: { name: string }) => `phone-bot-${b.name}`)].sort());
  const row = page.getByTestId(`phone-bot-${bots[0].name}`);
  await expect(row.getByTestId("phone-ssh")).toContainText("Mac mini");
  await row.tap();
  await expect(page.locator(".thread")).toContainText("Did the nightly build pass?");
  expect([...page.ops].filter((op) => op.startsWith("peers."))).toEqual([]);
  expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
  await page.context().close();
});

test("the phone's Back leaves a thread, then the chat, then stays in omher's list", async ({ browser }) => {
  await mock("thread.create", { bot: "kami", title: "Release notes" });
  const { thread } = (await mock("thread.list", { bot: "kami" })).threads[0];
  const page = await open(browser);
  await page.getByTestId("phone-bot-kami").tap();
  await page.getByTestId("phone-threads").tap();
  await page.goBack(); // the sheet
  await expect(page.getByTestId("phone-thread-main")).toHaveCount(0);
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  await expect(page.getByTestId("thread-chat")).toBeVisible();
  await page.goBack();
  await expect(page.getByTestId("header")).toBeVisible();
  await page.goBack();
  await expect(page.getByTestId("phone-bot-kami")).toBeVisible();
  await page.context().close();
});

test("an answer in the chat just left, or in a thread, is marked on the list until it is opened", async ({ browser }) => {
  await mock("thread.create", { bot: "friren", title: "Deploy" });
  const { thread } = (await mock("thread.list", { bot: "friren" })).threads[0];
  const page = await open(browser);
  const row = page.getByTestId("phone-bot-friren");
  const tab = page.getByTestId("phone-tab-bots");
  const says = (bot: string, id: string) => mock("mock.emit", { held: true, events: [{ event: "turn.start", bot }, { event: "message", bot, id, role: "assistant", ts: Date.now() / 1000, text: "Done." }, { event: "turn.end", bot, outcome: "done" }] });
  await row.tap();
  await page.getByTestId("phone-back").tap();
  await says("friren", "l1");
  await expect(row).toContainText("1 unread");
  await expect(tab).toContainText("1");
  await expect(page).toHaveTitle("(1) omher");
  await row.tap();
  await expect(page).toHaveTitle("omher");
  await page.getByTestId("phone-back").tap();
  await expect(row).not.toContainText("unread");
  await says(`fold:friren:${thread}`, "l2");
  await expect(row).toContainText("1 unread");
  await expect(tab).toContainText("1");
  await row.tap(); // the thread's answer is in the thread: the chat says where, and the mark stays
  await expect(page.getByTestId("phone-threads")).toHaveAccessibleName(/1 unread/);
  await page.getByTestId("phone-threads").tap();
  await page.getByTestId(`phone-thread-${thread}`).tap();
  await expect(page).toHaveTitle("omher");
  await page.context().close();
});

test("text size, notices and sounds chosen on an older omher can be changed on the phone, and stay", async ({ browser }) => {
  const page = await open(browser, { storage: { "omher.look": JSON.stringify({ text: "large" }), "omher.notify": "off" } });
  const row = (id: string, name: string) => page.getByTestId(`phone-${id}`).getByRole("radio", { name, exact: true });
  const kept = () => page.evaluate(() => [JSON.parse(localStorage.getItem("omher.look") ?? "{}").text, localStorage.getItem("omher.notify"), localStorage.getItem("omher.sounds")]);
  await page.getByTestId("phone-tab-settings").tap();
  await expect(row("text", "Large")).toBeChecked();
  await expect(row("notify", "Off")).toBeChecked();
  await expect(page.getByTestId("phone-notify")).toContainText("while omher is in the background");
  await expect(row("sounds", "On")).toBeChecked();
  await row("text", "Medium").tap();
  await row("notify", "On").tap();
  await row("sounds", "Off").tap();
  await expect(page.locator("html")).toHaveAttribute("data-text", "medium");
  expect(await kept()).toEqual(["medium", "on", "off"]);
  await page.getByTestId("phone-tab-bots").tap();
  await page.getByTestId("phone-tab-settings").tap();
  await expect(row("text", "Medium")).toBeChecked();
  await expect(row("notify", "On")).toBeChecked();
  await expect(row("sounds", "Off")).toBeChecked();
  await page.context().close();
});

test("a phone with an older omher's saved state opens on the bot list and tells the computer nothing about its terminals", async ({ browser }) => {
  const row = { id: "s1", agent: "claude", cwd: "~/work", startedAt: 1, view: "terminal", open: "terminal", linkId: "abcdef2345", running: true };
  const resume = { v: 1, at: Date.now(), bot: "kami", view: "session", session: "s1", panelOpen: true, panelTab: "terminal", runsFull: false, runId: null, drafts: { kami: "half a thought" }, sessions: [row] };
  const typed = JSON.stringify([{ id: "1", session_id: "s1", text: "rm -rf build", created_at: 1 }, { id: "2", session_id: "s1", text: "export API_KEY=sk-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", created_at: 2 }]);
  const said = JSON.stringify([{ id: "3", kind: "bot", target: "kami", text: "tell me later", createdAt: 3 }]);
  const page = await open(browser, { path: "/?omherSession=abcdef2345", storage: { "omher.resume": JSON.stringify(resume), "omher.outbox.term": "1", "omher.term.queue.local.v1": typed, "omher.offline.outbox.v1": said } });
  await expect(page.getByTestId("phone-bot-kami")).toBeVisible();
  await expect(page.getByTestId("phone")).toHaveAttribute("data-view", "home");
  const kept = await page.evaluate(() => ({ resume: JSON.parse(localStorage.getItem("omher.resume") ?? "null"), url: location.search }));
  expect(kept.resume?.sessions ?? []).toEqual([]);
  expect(kept.url).toBe("");
  // what waited to be typed to a terminal is gone from the phone; what waited for a bot stays
  const stored = () => page.evaluate(() => new Promise<string>((done) => {
    const r = indexedDB.open("omher.outbox", 1);
    r.onsuccess = () => {
      const q = r.result.transaction("queue").objectStore("queue").get("outbox");
      q.onsuccess = () => { r.result.close(); done(JSON.stringify([q.result?.items ?? null, { ...localStorage }])); };
    };
  }));
  await expect.poll(stored).toContain("tell me later");
  expect(await stored()).not.toMatch(/rm -rf build|API_KEY|omher\.outbox\.term/);
  await page.getByTestId("phone-bot-kami").tap();
  await expect(page.getByTestId("composer")).toHaveText("half a thought");
  expect(await page.evaluate(() => (window as any).__refused)).toEqual([]);
  await page.context().close();
});

test("a tapped notification opens its bot's chat, and its thread", async ({ browser }) => {
  await mock("thread.create", { bot: "friren", title: "Deploy" });
  const { thread } = (await mock("thread.list", { bot: "friren" })).threads[0];
  const page = await open(browser, { path: "/?omherBot=friren" });
  await expect(page.getByTestId("header")).toContainText(/friren/i);
  await page.goto(`/?omherBot=friren&omherFolder=${encodeURIComponent(thread)}`);
  await expect(page.getByTestId("thread-chat")).toBeVisible();
  await page.context().close();
});

test("the message box stays above the on-screen keyboard", async ({ browser }) => {
  const page = await open(browser, { width: 320, height: 568 });
  await page.getByTestId("phone-bot-kami").tap();
  await page.setViewportSize({ width: 320, height: 300 }); // Android resizes the page for its keyboard
  const box = (await page.getByTestId("composer").boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(300);
  await page.context().close();
});

test("the open bot's computer is removed while the person types: the list, and the words wait for that bot", async ({ browser }) => {
  const link = { peer: "mac", label: "Mac mini", host: "demo@mini.local", url: `ws://127.0.0.1:5999/?token=${"0".repeat(32)}` };
  await mock("peers.attach", link);
  const page = await open(browser);
  const row = page.locator('[data-testid^="phone-bot-mac:"]').first();
  await row.tap();
  await page.getByTestId("composer").tap();
  await page.keyboard.type("private words");
  await mock("peers.detach", { peer: "mac" });
  await expect(page.getByTestId("phone")).toHaveAttribute("data-view", "home");
  await expect(row).toHaveCount(0);
  await expect(page.getByTestId("phone-computer-gone")).toContainText("Mac mini was removed from omher");
  await shot(page, "computer-removed");
  await mock("peers.attach", link);
  await row.tap();
  await expect(page.getByTestId("composer")).toHaveValue("private words");
  await mock("peers.detach", { peer: "mac" });
  await page.context().close();
});

test("the bridge does not know the open bot's computer for a moment: the chat and the words stay", async ({ browser }) => {
  const link = { peer: "mac", label: "Mac mini", host: "demo@mini.local", url: `ws://127.0.0.1:5999/?token=${"0".repeat(32)}` };
  await mock("peers.attach", link);
  const page = await open(browser);
  await page.locator('[data-testid^="phone-bot-mac:"]').first().tap();
  const box = page.getByTestId("composer");
  await box.tap();
  await page.keyboard.type("private words");
  await mock("mock.forgetPeer", { peer: "mac" });
  await expect(page.getByTestId("send")).toBeDisabled();
  await page.keyboard.type(" and more");
  await expect(box).toHaveValue("private words and more");
  await expect(page.getByTestId("header")).toContainText("Mac mini");
  await shot(page, "computer-not-attached");
  await mock("peers.attach", link);
  await expect(page.getByTestId("send")).toBeEnabled();
  await mock("peers.detach", { peer: "mac" });
  await page.context().close();
});

for (const width of [390, 320])
  test(`a chat and its thread keep the bot's name, its face and the last buttons clear, ${width}px`, async ({ browser }) => {
    const title = "Easy walk on Saturday with the dog, about two hours, along the lake or through the forest";
    await mock("thread.create", { bot: "kami", title });
    const { thread } = (await mock("thread.list", { bot: "kami" })).threads.find((r: { title: string }) => r.title === title);
    const page = await open(browser, { width, theme: "dark" });
    // longer than the screen, so its end lies on the message box
    const says = async (bot: string, where: string) => {
      const text = `The end of the ${where}.`;
      await mock("mock.emit", { held: true, events: [{ event: "turn.start", bot },
        ...[1, 2, 3, 4].map((n) => ({ event: "message", bot, id: `${where}${width}${n}`, role: "assistant", ts: Date.now() / 1000, text: n < 4 ? "A line of the answer.\n\n".repeat(6) : text })),
        { event: "turn.end", bot, outcome: "done" }] });
      await expect(page.getByText(text)).toBeInViewport();
      await expect(page.getByTestId("copy-answer").last()).toBeInViewport();
      await shot(page, `clear-${where}-${width}`);
      return page.evaluate(() => {
        const box = (e: Element) => e.getBoundingClientRect();
        const lowest = (sel: string, from: ParentNode) => Math.max(...[...from.querySelectorAll(sel)].map((e) => box(e).bottom));
        const row = [...document.querySelectorAll(".msg.a.face")].find((e) => e.querySelector(".msg-face:not(.blank)"))!;
        const head = document.querySelector(".head")!;
        const name = head.querySelector(".who-btn > .head-title")!;
        const last = [...document.querySelectorAll(".msg.a.face")].at(-1)!;
        return {
          nameCut: name.scrollWidth - name.clientWidth,
          pastScreen: Math.max(...[...head.querySelectorAll("*")].map((e) => box(e).right)) - innerWidth,
          underFace: box(row.querySelector(".msg-col")!).top - lowest(".msg-face, .msg-face *", row), // the picture, not only its box
          // an answer's buttons to the next answer
          underEach: Math.min(...[...document.querySelectorAll(".msg.a.face")].slice(-4, -1).map((e, i, all) => box((all[i + 1] ?? last).querySelector(".b")!).top - lowest(".copy-btn svg", e))),
          underButtons: box(document.querySelector(".composer")!).top - lowest(".copy-btn svg", last),
        };
      });
    };
    await page.getByTestId("phone-bot-kami").tap();
    const chat = await says("kami", "chat");
    await page.getByTestId("phone-threads").tap();
    await page.getByTestId(`phone-thread-${thread}`).tap();
    await expect(page.getByTestId("thread-title")).toHaveText(title);
    const inThread = await says(`fold:kami:${thread}`, "thread");
    for (const at of [chat, inThread]) {
      expect(at.nameCut).toBeLessThanOrEqual(0);
      expect(at.pastScreen).toBeLessThanOrEqual(0);
      expect(at.underFace).toBeGreaterThanOrEqual(2);
      expect(at.underEach).toBeGreaterThanOrEqual(4);
      expect(at.underButtons).toBeGreaterThanOrEqual(14); // the coloured line over the box is up to 10px high
    }
    // a name or a title is cut only when the two do not fit the line, and then no room on it is left. The runner's font
    // decides which ones fit, so the letters are also set wider
    for (const spacing of ["normal", "0.05em", "0.15em"])
      for (const [name, short] of [
        ["Kami", "Plan"],
        ["Weekend planner two", "Plan"],
        ["Kami", title],
        ["Weekend planner for the whole family and friends", title],
        ["Weekend planner for the whole family and friends", "Plan"],
      ]) {
        const got = await page.evaluate(([n, t, wide]) => {
          const head = document.querySelector<HTMLElement>(".head")!;
          const els = [head.querySelector(".who-btn > .head-title")!, head.querySelector(".th-head-title")!] as HTMLElement[];
          els.forEach((e, i) => {
            e.firstChild!.nodeValue = i ? t : n;
            e.style.letterSpacing = wide;
          });
          const box = (e: Element) => e.getBoundingClientRect();
          const end = box(head).right - parseFloat(getComputedStyle(head).paddingRight);
          return { cut: els.map((e) => e.scrollWidth > e.clientWidth + 1), need: els.map((e) => e.scrollWidth), free: end - box(els[1]).right, high: box(head).height };
        }, [name, short, spacing]);
        const what = `${name} / ${short}, letters ${spacing}: ${JSON.stringify(got)}`;
        expect(got.high, what).toBe(48);
        expect(got.free, what).toBeGreaterThanOrEqual(0);
        if (got.cut.includes(true)) expect(got.free, what).toBeLessThanOrEqual(5); // the header's gap at its end is 4px
        if (got.cut[0] !== got.cut[1]) expect(got.need[got.cut.indexOf(true)], what).toBeGreaterThan(got.need[got.cut.indexOf(false)]); // the longer one gives way
      }
    // the text being read stays where it is when the finished answer gets its buttons
    const bot = `fold:kami:${thread}`;
    const line = page.getByText("Still writing.");
    const over = async () => Math.round((await page.locator(".composer").boundingBox())!.y - (await line.boundingBox())!.y);
    await mock("mock.emit", { held: true, events: [{ event: "turn.start", bot }, { event: "delta", bot, text: "Still writing.\n" }] });
    await expect(line).toBeInViewport();
    await expect.poll(over).toBeGreaterThan(20);
    const writing = await over();
    await mock("mock.emit", { held: true, events: [{ event: "message", bot, id: `w${width}`, role: "assistant", ts: Date.now() / 1000, text: "Still writing." }, { event: "turn.end", bot, outcome: "done" }] });
    await expect(page.locator(".msg.a.face", { has: line }).getByTestId("copy-answer")).toBeVisible();
    await expect.poll(over).toBe(writing);
    await page.context().close();
  });

test("a message from another bot has no copy button and no room for one", async ({ browser }) => {
  const page = await open(browser);
  await page.getByTestId("phone-bot-omh-tui").tap();
  const { delivery_id } = await mock("mock.botAsk", { bot: "default", to: "omh-tui", message: "Is the build green?", expecting: "yes or no" });
  await mock("mock.botDeliver", { delivery_id });
  const text = page.getByTestId("bot-in-text").last();
  await expect(text).toBeVisible();
  const under = (await page.getByTestId("bot-in-expect").last().boundingBox())!.y;
  const box = (await text.boundingBox())!;
  expect(under - box.y - box.height).toBeLessThan(10);
  await page.context().close();
});
