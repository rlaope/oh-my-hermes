// A peer bot's localhost link (BOUNDARY rule 63), against the mock bridge and the page's mock forward host, which
// plays the shell: it starts nothing, opens the rewritten link in a tab, refuses port 4999 as ssh would, and gives
// port 3000 another local port.
// 1. a click asks first, naming the computer and the port; Cancel opens nothing;
// 2. Open here instead opens the link as written; Open opens it on the forwarded port with its path, query and fragment;
// 3. a refused port says why in one line and opens nothing;
// 4. Settings › Remote machines lists the open forward under its computer, and Stop takes it away;
// 5. "Don't ask again" keeps Open for that computer for this run only;
// 6. a bot on this computer: its localhost link opens as written, with no question.
// A real peer cannot be reached from a test: the shell's forward is covered by forward.rs's tests against a stand-in.
import { expect, test, type Page } from "@playwright/test";
import { modKey } from "./term-find-helpers";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const KEY = "mac-mini:mini";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "fw1") res(msg);
    };
    ws.send(JSON.stringify({ id: "fw1", op, ...params }));
  });
  ws.close();
  return reply;
}

/** What the app asked the opener to open (window.open in the browser build). */
async function catchOpens(page: Page): Promise<string[]> {
  const opened: string[] = [];
  await page.exposeFunction("__omherOpened", (u: string) => opened.push(u));
  await page.addInitScript(() => {
    window.open = ((u: string) => {
      (window as unknown as { __omherOpened: (u: string) => void }).__omherOpened(String(u));
      return null;
    }) as typeof window.open;
  });
  return opened;
}

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.evaluate(() => localStorage.removeItem("omher.mockPeers"));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** Connect the Mac mini through the sidebar `+`; its bot is then the one shown. */
async function attachMini(page: Page) {
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await card.getByTestId("peer-connect").click();
  await expect(card).toHaveCount(0);
  await page.locator(`button.bot[data-testid$=":mini"]`).click();
}

const LINKS = "The dev server is up: http://localhost:5173/app?x=1#top and the API docs: http://127.0.0.1:4999/docs and http://localhost:3000/ok";

async function reply(page: Page, bot: string, text = LINKS) {
  await mock("mock.emit", { events: [{ event: "turn.start", bot }, { event: "message", bot, id: `fw-${Date.now()}`, text }, { event: "turn.end", bot, outcome: "done" }] });
  const bubble = page.getByTestId("bubble-bot").filter({ hasText: "The dev server is up" }).last();
  await expect(bubble).toBeVisible();
  return bubble;
}

const link = (bubble: ReturnType<Page["getByTestId"]>, href: string) => bubble.locator(`a[href="${href}"]`);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a peer bot's localhost link asks first; Cancel opens nothing, Open here instead opens it as written", async ({ page }) => {
  const opened = await catchOpens(page);
  await open(page);
  await attachMini(page);
  const bubble = await reply(page, KEY);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  const ask = page.getByTestId("fwd-ask");
  await expect(ask).toBeVisible();
  await expect(ask).toContainText("Open port 5173 on Mac mini through SSH?");
  await expect(ask.getByTestId("fwd-cancel")).toBeFocused();
  await ask.getByTestId("fwd-cancel").click();
  await expect(ask).toHaveCount(0);
  // Escape is Cancel too
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await expect(ask).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(ask).toHaveCount(0);
  expect(opened).toEqual([]);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await ask.getByTestId("fwd-here").click();
  await expect(ask).toHaveCount(0);
  await expect.poll(() => opened).toEqual(["http://localhost:5173/app?x=1#top"]);
});

test("Open forwards the port and opens the link on it; Settings lists it under the computer and Stop ends it", async ({ page }) => {
  const opened = await catchOpens(page);
  await open(page);
  await attachMini(page);
  const bubble = await reply(page, KEY);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await page.getByTestId("fwd-ask").getByTestId("fwd-open").click();
  await expect(page.getByTestId("fwd-ask")).toHaveCount(0);
  await expect.poll(() => opened).toEqual(["http://localhost:5173/app?x=1#top"]);
  // a port taken here: the forward uses another local port, the path kept
  await link(bubble, "http://localhost:3000/ok").click();
  await page.getByTestId("fwd-ask").getByTestId("fwd-open").click();
  await expect.poll(() => opened.at(-1)).toBe("http://localhost:49231/ok");
  await page.keyboard.press(`${await modKey(page)}+,`);
  await page.getByTestId("settings-nav-general").click();
  const list = page.getByTestId("remote-machines").getByTestId("remote-forwards-mac-mini");
  await expect(list.getByTestId("remote-forward-mac-mini-5173")).toContainText("port 5173 → localhost:5173");
  await expect(list.getByTestId("remote-forward-mac-mini-5173")).toContainText(/stops in (29|30)m/);
  await expect(list.getByTestId("remote-forward-mac-mini-3000")).toContainText("port 3000 → localhost:49231");
  await list.getByTestId("remote-forward-stop-mac-mini-5173").click();
  await expect(list.getByTestId("remote-forward-mac-mini-5173")).toHaveCount(0);
  await expect(list.getByTestId("remote-forward-mac-mini-3000")).toBeVisible();
});

test("a refused port says why in one line and opens nothing", async ({ page }) => {
  const opened = await catchOpens(page);
  await open(page);
  await attachMini(page);
  const bubble = await reply(page, KEY);
  await link(bubble, "http://127.0.0.1:4999/docs").click();
  const ask = page.getByTestId("fwd-ask");
  await ask.getByTestId("fwd-open").click();
  await expect(ask.getByTestId("fwd-error")).toHaveText(
    "Could not open port 4999 on Mac mini: channel 2: open failed: connect failed: Connection refused",
  );
  await expect(ask).toBeVisible();
  expect(opened).toEqual([]);
  await ask.getByTestId("fwd-cancel").click();
  expect(opened).toEqual([]);
});

test("Don't ask again keeps Open for that computer until a reload", async ({ page }) => {
  const opened = await catchOpens(page);
  await open(page);
  await attachMini(page);
  let bubble = await reply(page, KEY);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  const ask = page.getByTestId("fwd-ask");
  await ask.getByTestId("fwd-keep").check();
  await ask.getByTestId("fwd-open").click();
  await expect.poll(() => opened.length).toBe(1);
  await link(bubble, "http://localhost:3000/ok").click();
  await expect.poll(() => opened.at(-1)).toBe("http://localhost:49231/ok");
  await expect(ask).toHaveCount(0);
  await expect(page.getByTestId("fwd-opening")).toHaveCount(0);
  // a second click while one Open of that port runs starts nothing more
  await link(bubble, "http://localhost:5173/app?x=1#top").dblclick();
  await expect.poll(() => opened.length).toBe(3);
  await page.waitForTimeout(300);
  expect(opened.length).toBe(3);
  // a remembered Open that fails shows the card with why, and opens nothing
  await link(bubble, "http://127.0.0.1:4999/docs").click();
  await expect(ask.getByTestId("fwd-error")).toContainText("Could not open port 4999 on Mac mini: channel 2: open failed");
  expect(opened.length).toBe(3);
  await ask.getByTestId("fwd-cancel").click();
  // a restart asks again (the page's memory only)
  await page.reload();
  await page.locator(`button.bot[data-testid$=":mini"]`).click();
  bubble = await reply(page, KEY);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await expect(page.getByTestId("fwd-ask")).toBeVisible();
});

test("a bot on this computer: its localhost link opens as written, with no question", async ({ page }) => {
  const opened = await catchOpens(page);
  await open(page);
  const bubble = await reply(page, "kami");
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await expect.poll(() => opened).toEqual(["http://localhost:5173/app?x=1#top"]);
  await expect(page.getByTestId("fwd-ask")).toHaveCount(0);
});

test("ko: the question reads in Korean", async ({ page }) => {
  await open(page);
  await page.evaluate(() => localStorage.setItem("omher.lang", "ko"));
  await page.reload();
  await page.getByRole("button", { name: "봇 추가" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await card.getByTestId("peer-connect").click();
  await page.locator(`button.bot[data-testid$=":mini"]`).click();
  const bubble = await reply(page, KEY);
  await link(bubble, "http://localhost:5173/app?x=1#top").click();
  await expect(page.getByTestId("fwd-ask")).toContainText("Mac mini 컴퓨터의 5173 포트를 SSH로 열까요?");
  await expect(page.getByTestId("fwd-here")).toHaveText("이 컴퓨터에서 그대로 열기");
});
