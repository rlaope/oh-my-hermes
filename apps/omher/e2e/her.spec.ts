// oh-my-her: the right panel's own tab (src/her): the character on top, a small chat with the open bot under her. She
// takes no clicks and follows what the bot does. Her model is a file shipped beside the page (public/her/nous.vrm); a
// model of the person's own that cannot load leaves the shipped one, and no model at all leaves a quiet line.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";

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
      if (msg.id === "her1") res(msg);
    };
    ws.send(JSON.stringify({ id: "her1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

async function openHer(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-her").click();
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-tab", "her");
  await expect(page.getByTestId("her-dock")).toBeVisible();
}

/** After a reload: the panel open on her tab again. */
async function reopenHer(page: Page) {
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  if (!(await page.getByTestId("window").getAttribute("class"))?.includes("panel-open")) await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-her").click();
  await expect(page.getByTestId("her-dock")).toBeVisible();
}

/** The shipped model's bytes, to add as a file of the person's own under another name. */
const NOUS_BYTES = readFileSync(fileURLToPath(new URL("../public/her/nous.vrm", import.meta.url)));
const gpu = (page: Page) =>
  page.evaluate(() => (window as unknown as { __omherHer?: () => { geometries: number; textures: number } }).__omherHer?.() ?? { geometries: -1, textures: -1 });

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("her tab has its own icon in the panel's row: the character on top, the small chat under her, filling the tab", async ({ page }) => {
  await openHer(page);
  const tab = (await page.getByTestId("her-tab").boundingBox())!;
  const dock = (await page.getByTestId("her-dock").boundingBox())!;
  const chat = (await page.getByTestId("her-chat").boundingBox())!;
  const panel = (await page.getByTestId("details").boundingBox())!;
  expect(Math.round(tab.y + tab.height)).toBe(Math.round(panel.y + panel.height));
  expect(Math.round(dock.y + dock.height)).toBe(Math.round(chat.y));
  expect(dock.height).toBeGreaterThanOrEqual(210);
  expect(chat.height).toBeGreaterThan(200);
  // oh-my-her has its own separate KakaoTalk chat room: default greeting bubble, does not mirror the open bot's main chat history
  await expect(page.getByTestId("her-msg")).toHaveCount(0);
  await expect(page.getByTestId("her-greeting")).toBeVisible();
  // another tab and back: she is still there
  await page.getByTestId("panel-tab-details").click();
  await expect(page.getByTestId("her-tab")).toHaveCount(0);
  await page.getByTestId("panel-tab-her").click();
  await expect(page.getByTestId("her-dock")).toBeVisible();
});

test("an IME commit in oh-my-her keeps the draft until a separate Enter", async ({ page }) => {
  await openHer(page);
  const input = page.getByTestId("her-input");
  await input.fill("반가워요");
  await input.evaluate((el) => {
    el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true }));
    // WebKit reports 229 with isComposing already false in the same task.
    const event = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    Object.defineProperty(event, "keyCode", { value: 229 });
    el.dispatchEvent(event);
  });
  await expect(input).toHaveValue("반가워요");
  await input.press("Shift+Enter");
  await expect(input).toHaveValue("반가워요\n");
  await input.press("Enter");
  await expect(input).toHaveValue("");
  await expect(page.locator('[data-testid="her-msg"][data-role="user"]').last()).toHaveText("반가워요");
});

test("a line said in oh-my-her stays in its own separate chat and never goes to the bot's main chat", async ({ page }) => {
  await openHer(page);
  const dock = page.getByTestId("her-dock");
  await expect(dock).toHaveAttribute("data-state", "idle");
  await page.getByTestId("her-input").pressSequentially("what changed today?", { delay: 20 });
  await expect(dock).toHaveAttribute("data-state", "typing");
  await page.getByTestId("her-input").press("Enter");
  await expect(page.getByTestId("her-input")).toHaveValue("");
  await expect(page.locator('[data-testid="her-msg"][data-role="user"]').last()).toHaveText("what changed today?");
  await expect(dock).toHaveAttribute("data-state", "working", { timeout: 10_000 });
  await expect(dock).toHaveAttribute("data-state", "done", { timeout: 20_000 });
  const answer = (await page.locator('[data-testid="her-msg"][data-role="assistant"]').last().textContent()) ?? "";
  expect(answer.length).toBeGreaterThan(0);
  // separate from the bot's main chat: neither the prompt nor the reply appears in main.main
  await expect(page.locator("main.main").getByText("what changed today?")).toHaveCount(0);
  const sends = ((await mock("mock.calls")).calls as { op: string; params: { text?: string; session?: string } }[]).filter(
    (c) => c.op === "chat.send" && c.params.text === "what changed today?",
  );
  expect(sends).toHaveLength(1);
  expect(sends[0].params.session).toMatch(/^her-/);
  await expect(dock).toHaveAttribute("data-state", "idle", { timeout: 8_000 });
});

test("a model of the person's own that cannot load leaves the shipped one; no model at all leaves a quiet line and a working app", async ({ page }) => {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("her-seeded")) localStorage.setItem("omher.her", JSON.stringify({ model: "/her/not-there.vrm" }));
    sessionStorage.setItem("her-seeded", "1");
  });
  const asked: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith(".vrm")) asked.push(new URL(r.url()).pathname);
  });
  await page.route("**/her/not-there.vrm", (r) => r.fulfill({ status: 404, body: "" }));
  await openHer(page);
  await expect(page.getByTestId("her-dock")).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
  await expect(page.getByTestId("her-note")).toHaveCount(0);
  expect(asked).toEqual(["/her/not-there.vrm", "/her/nous.vrm"]);
  // now the shipped file is gone too
  await page.route("**/her/*.vrm", (r) => r.fulfill({ status: 404, body: "" }));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  if (!(await page.getByTestId("window").getAttribute("class"))?.includes("panel-open")) await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-her").click();
  await expect(page.getByTestId("her-dock")).toHaveAttribute("data-status", "failed", { timeout: 15_000 });
  await expect(page.getByTestId("her-note")).toBeVisible();
  await page.getByTestId("her-input").fill("still here");
  await expect(page.getByTestId("her-input")).toHaveValue("still here");
  await page.getByTestId("composer").fill("and here");
  await expect(page.getByTestId("composer")).toHaveValue("and here");
});

test("fold and the options are remembered; hide takes the tab away and Settings brings it back", async ({ page }) => {
  await openHer(page);
  await page.getByTestId("her-fold").click();
  await expect(page.getByTestId("her-dock")).toHaveClass(/folded/);
  await expect(page.getByTestId("her-view")).toHaveCount(0);
  await expect(page.getByTestId("her-chat")).toBeVisible();
  await page.getByTestId("her-fold").click();
  await expect(page.getByTestId("her-view")).toBeVisible();
  await page.getByTestId("her-menu").click();
  await page.getByTestId("her-gaze").click();
  await expect(page.getByTestId("her-gaze")).toHaveAttribute("aria-checked", "false");
  await page.getByTestId("her-calm").click();
  await expect(page.getByTestId("her-calm")).toHaveAttribute("aria-checked", "true");
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.her") || "{}"))).toMatchObject({ gaze: false, calm: true, hidden: false });
  await page.getByTestId("her-hide").click();
  await expect(page.getByTestId("panel-tab-her")).toHaveCount(0);
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-tab", "details");
  await page.evaluate(() => localStorage.setItem("omher.her", JSON.stringify({ hidden: false })));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  if (!(await page.getByTestId("window").getAttribute("class"))?.includes("panel-open")) await page.getByTestId("places").click();
  await dockPanel(page);
  await expect(page.getByTestId("panel-tab-her")).toBeVisible();
});

test.describe("the drawing", () => {
  test("draws on a transparent canvas that takes no clicks, at the screen's density, also after the panel is resized", async ({ page }) => {
    await openHer(page);
    const dock = page.getByTestId("her-dock");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    const canvas = page.locator('[data-testid="her-view"] canvas');
    await expect(canvas).toHaveCount(1);
    await expect(canvas).toHaveCSS("pointer-events", "none");
    const size = () => canvas.evaluate((c) => [(c as HTMLCanvasElement).width, (c as HTMLCanvasElement).clientWidth, window.devicePixelRatio]);
    const [w0, cw0, dpr] = await size();
    expect(w0).toBe(Math.round(cw0 * Math.min(dpr, 1.5)));
    const h = (await page.getByTestId("panel-resizer").boundingBox())!;
    await page.mouse.move(h.x + h.width / 2, h.y + 200);
    await page.mouse.down();
    await page.mouse.move(h.x + h.width / 2 - 120, h.y + 200, { steps: 6 });
    await page.mouse.up();
    await expect.poll(async () => (await size())[1]).toBeGreaterThan(cw0 + 100);
    // the drawing takes its new size on its next frame, which at rest is up to a fifteenth of a second away
    await expect.poll(async () => { const [w1, cw1] = await size(); return w1 - Math.round(cw1 * Math.min(dpr, 1.5)); }).toBe(0);
  });

  test("draws nothing while she is folded away or another tab is open", async ({ page }) => {
    await openHer(page);
    await expect(page.getByTestId("her-dock")).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    const frames = () => page.evaluate(() => (window as unknown as { __omherHer?: () => { frames: number } }).__omherHer?.().frames ?? -1);
    const a = await frames();
    await page.waitForTimeout(700);
    expect(await frames()).toBeGreaterThan(a);
    await page.getByTestId("her-fold").click();
    await page.waitForTimeout(150);
    const b = await frames();
    await page.waitForTimeout(700);
    expect(await frames()).toBe(b);
    await page.getByTestId("her-fold").click();
    await page.getByTestId("panel-tab-details").click();
    await page.waitForTimeout(150);
    const c = await frames();
    await page.waitForTimeout(700);
    expect(await frames()).toBe(c);
  });
});

test.describe("the character picker", () => {
  test("every shipped character is drawn when picked, none in place of another", async ({ page }) => {
    await openHer(page);
    const dock = page.getByTestId("her-dock");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(dock).toHaveAttribute("data-character", "nous");
    const button = page.getByTestId("her-pick");
    await button.click();
    const panel = page.getByTestId("her-pick-panel");
    await expect(panel).toBeVisible();
    const items = page.getByTestId("her-pick-item");
    const ids = await items.evaluateAll((all) => all.map((e) => e.getAttribute("data-id")!).reverse());
    expect(ids.length).toBeGreaterThanOrEqual(2);
    for (const id of ids) {
      if (!(await panel.isVisible())) await button.click();
      await page.locator(`[data-testid="her-pick-item"][data-id="${id}"]`).click();
      await expect(dock).toHaveAttribute("data-character", id);
      await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
      await expect(dock).not.toHaveAttribute("data-fallback");
    }
  });

  async function openWithMina(page: Page) {
    await openHer(page);
    const dock = page.getByTestId("her-dock");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(dock).toHaveAttribute("data-character", "nous");
    const button = page.getByTestId("her-pick");
    await expect(button).toBeVisible();
    await expect(button).toHaveText("Nous");
    await button.click();
    const panel = page.getByTestId("her-pick-panel");
    await expect(panel).toBeVisible();
    await expect(page.getByTestId("her-pick-search")).toBeFocused();
    const items = page.getByTestId("her-pick-item");
    await expect(items.first()).toHaveAttribute("aria-selected", "true");
    const shipped = await items.count();

    // add the shipped model's own bytes under another name: it is picked and drawn without a reload
    await page.getByTestId("her-pick-file").setInputFiles({ name: "Mina.vrm", mimeType: "application/octet-stream", buffer: NOUS_BYTES });
    await expect(dock).toHaveAttribute("data-character", /^own:\d+$/, { timeout: 15_000 });
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(dock).not.toHaveAttribute("data-fallback");
    await expect(panel).toHaveCount(0);
    await expect(button).toHaveText("Mina");
    const mina = (await dock.getAttribute("data-character"))!;
    return { dock, button, panel, items, shipped, mina };
  }

  test("search narrows the list; an added VRM file is drawn at once, kept over a reload, and removing it brings Nous back", async ({ page }) => {
    test.slow();
    const { dock, button, panel, items, shipped, mina } = await openWithMina(page);

    // search: by part of the name, any case; nothing found says so
    await button.click();
    await expect(items).toHaveCount(shipped + 1);
    await expect(page.locator(`[data-testid="her-pick-item"][data-id="${mina}"]`)).toHaveAttribute("aria-selected", "true");
    const search = page.getByTestId("her-pick-search");
    await search.fill("MIN");
    await expect(items).toHaveCount(1);
    await expect(items.first()).toContainText("Mina");
    await search.fill("zzz");
    await expect(items).toHaveCount(0);
    await expect(page.getByTestId("her-pick-none")).toBeVisible();
    await search.fill("");
    await expect(items).toHaveCount(shipped + 1);

    // the keyboard: Enter picks the active line, the arrows move it, Escape closes and gives the focus back
    await search.press("Enter");
    await expect(dock).toHaveAttribute("data-character", "nous");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(button).toBeFocused();
    await button.click();
    await search.press("ArrowUp");
    await search.press("Enter");
    await expect(dock).toHaveAttribute("data-character", mina);
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await button.click();
    await expect(panel).toBeVisible();
    await search.press("Escape");
    await expect(panel).toHaveCount(0);
    await expect(button).toBeFocused();

    // a restart: the file and the choice are still there
    await page.reload();
    await reopenHer(page);
    await expect(dock).toHaveAttribute("data-character", mina);
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(button).toHaveText("Mina");

    // removing the one drawn brings Nous back, also after a restart
    await button.click();
    await page.locator(`[data-testid="her-pick-item"][data-id="${mina}"]`).getByTestId("her-pick-remove").click();
    await expect(dock).toHaveAttribute("data-character", "nous");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(items).toHaveCount(shipped);
    await expect(button).toHaveText("Nous");
    await page.reload();
    await reopenHer(page);
    await expect(dock).toHaveAttribute("data-character", "nous");
    await button.click();
    await expect(items).toHaveCount(shipped);
  });

  test("four switches between Nous and the added VRM retain only one character on the GPU", async ({ page }) => {
    test.slow();
    const { dock, button, mina } = await openWithMina(page);

    // Start with a fresh renderer holding only the saved character.
    await page.reload();
    await reopenHer(page);
    await expect(dock).toHaveAttribute("data-character", mina);
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(dock).not.toHaveAttribute("data-fallback");
    await expect.poll(async () => (await gpu(page)).textures).toBeGreaterThan(0);
    const one = await gpu(page);
    expect(one.geometries).toBeGreaterThan(0);
    for (const id of ["nous", mina, "nous", mina]) {
      await button.click();
      await page.locator(`[data-testid="her-pick-item"][data-id="${id}"]`).click();
      await expect(dock).toHaveAttribute("data-character", id);
      await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
      await expect(dock).not.toHaveAttribute("data-fallback");
    }
    await expect.poll(async () => (await gpu(page)).textures).toBe(one.textures);
    expect((await gpu(page)).geometries).toBe(one.geometries);
  });

  test("a file that is not a VRM is refused; a kept file that does not load leaves Nous and says so", async ({ page }) => {
    await openHer(page);
    const dock = page.getByTestId("her-dock");
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await page.getByTestId("her-pick").click();
    const shipped = await page.getByTestId("her-pick-item").count();
    await page.getByTestId("her-pick-file").setInputFiles({ name: "notes.vrm", mimeType: "text/plain", buffer: Buffer.from("not a model") });
    await expect(page.getByTestId("her-pick-error")).toBeVisible();
    await expect(page.getByTestId("her-pick-item")).toHaveCount(shipped);
    await expect(dock).toHaveAttribute("data-character", "nous");
    // a binary glTF header with nothing behind it: kept, picked, and it does not load
    await page.getByTestId("her-pick-file").setInputFiles({ name: "Broken.vrm", mimeType: "application/octet-stream", buffer: Buffer.concat([Buffer.from("glTF"), Buffer.alloc(16)]) });
    await expect(dock).toHaveAttribute("data-character", /^own:\d+$/, { timeout: 15_000 });
    await expect(dock).toHaveAttribute("data-status", "ready", { timeout: 30_000 });
    await expect(dock).toHaveAttribute("data-fallback", "true");
    await expect(page.getByTestId("her-pick-fallback")).toBeVisible();
    await expect(page.getByTestId("her-note")).toHaveCount(0);
    await expect(page.getByTestId("her-pick")).toHaveText("Broken");
    // the tab still works
    await page.getByTestId("her-input").fill("still here");
    await expect(page.getByTestId("her-input")).toHaveValue("still here");
  });
});
