// Files the person sends: the + at the composer's left edge (menu above the composer), drag-and-drop onto
// the chat, paste, chips with limits, and sending as `chat.attach` for each file, then `chat.send`.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
// screenshots stay in the app's own ignored test-results/, never under anyone's Hermes home
const SHOTS = process.env.OMHER_SHOTS || join(process.cwd(), "test-results", "shots", "omher-v02");
const PNG = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "media", "chart.png"));
const PDF = Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");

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
  return reply;
}

const sendOps = async () =>
  (await mock("mock.calls")).result.calls.filter((c: any) => c.op === "chat.attach" || c.op === "chat.send");

async function openFriren(page: Page) {
  await page.goto("/");
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("header").getByText("Friren", { exact: true })).toBeVisible();
  await expect(page.getByTestId("composer")).toBeEnabled();
}

/** Picks files through the + menu's one "Add photos and files" item and the system file chooser. */
async function pickFiles(page: Page, files: { name: string; mimeType: string; buffer: Buffer }[]) {
  await page.getByTestId("attach").click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByTestId("attach-files").click();
  await (await chooser).setFiles(files);
}

/** Drops files made in the page onto the chat area (a 101 MB one costs no transfer this way). */
async function dropFiles(page: Page, files: { name: string; type: string; size?: number; text?: string }[]) {
  const dt = await page.evaluateHandle((list) => {
    const d = new DataTransfer();
    for (const f of list) d.items.add(new File([f.size ? new Uint8Array(f.size) : (f.text ?? "x")], f.name, { type: f.type }));
    return d;
  }, files);
  const pane = page.locator(".pane");
  await pane.dispatchEvent("dragenter", { dataTransfer: dt });
  await pane.dispatchEvent("dragover", { dataTransfer: dt });
  await expect(page.getByTestId("attach-drop")).toHaveText("Drop to attach");
  await pane.dispatchEvent("drop", { dataTransfer: dt });
  await expect(page.getByTestId("attach-drop")).toHaveCount(0);
}

test.beforeEach(async () => {
  expect((await mock("mock.reset")).ok).toBe(true);
});

test("the + sits at the composer's left edge, level with Send, always there", async ({ page }) => {
  await openFriren(page);
  const plus = page.getByTestId("attach");
  await expect(plus).toBeVisible();
  await expect(page.getByTestId("attach-chips")).toHaveCount(0);
  const p = (await plus.boundingBox())!;
  const input = (await page.getByTestId("composer").boundingBox())!;
  const send = (await page.getByTestId("send").boundingBox())!;
  const box = (await page.getByTestId("composer-box").boundingBox())!;
  expect(Math.round(p.width)).toBe(26);
  expect(Math.round(p.height)).toBe(26);
  // Two-row composer: + sits on the bottom toolbar directly under the full-width textarea, level with Send.
  expect(p.y).toBeGreaterThanOrEqual(input.y + input.height - 2);
  expect(p.x - box.x).toBeLessThan(18); // at the far-left edge
  expect(Math.abs(p.y + p.height / 2 - (send.y + send.height / 2))).toBeLessThanOrEqual(2);
  const style = await plus.evaluate((e) => {
    const s = getComputedStyle(e);
    return { radius: s.borderRadius, border: s.borderTopStyle, bg: s.backgroundImage };
  });
  expect(style).toEqual({ radius: "6px", border: "solid", bg: "none" }); // gray outline, never the brand gradient
});

test("the + menu has one file item and Plugins ›, the plugins open beside it; the picker adds chips; × removes one; a drop adds one", async ({ page }) => {
  await openFriren(page);
  await pickFiles(page, [
    { name: "one.png", mimeType: "image/png", buffer: PNG },
    { name: "two.png", mimeType: "image/png", buffer: PNG },
    { name: "report.pdf", mimeType: "application/pdf", buffer: PDF },
  ]);
  const chips = page.getByTestId("attach-chip");
  await expect(chips).toHaveCount(3);
  await expect(chips.nth(0).locator("img.att-thumb")).toBeVisible();
  await expect(chips.nth(2).locator(".att-badge")).toHaveText("PDF");
  await expect(chips.nth(0).getByTestId("attach-chip-note")).toHaveText(`${(PNG.length / 1024).toFixed(1)} KB`);
  // a picture is a large square tile (Codex's composer): the picture fills it, its name and size are the tooltip,
  // and × shows on hover; a PDF stays a one-line chip
  const tile = chips.nth(0);
  await expect(tile).toHaveAttribute("data-tile", "true");
  await expect(tile).toHaveAttribute("title", `one.png · ${(PNG.length / 1024).toFixed(1)} KB`);
  const tb = (await tile.boundingBox())!;
  expect([Math.round(tb.width), Math.round(tb.height)]).toEqual([120, 120]);
  expect(Math.round((await tile.locator(".att-thumb").boundingBox())!.width)).toBeGreaterThanOrEqual(116);
  await expect(tile.locator(".att-name")).toHaveCSS("width", "1px");
  await page.getByTestId("composer").hover();
  await expect(tile.getByTestId("attach-remove")).toHaveCSS("opacity", "0");
  await tile.hover();
  await expect(tile.getByTestId("attach-remove")).toHaveCSS("opacity", "1");
  await expect(chips.nth(2)).not.toHaveAttribute("data-tile", "true");
  expect(Math.round((await chips.nth(2).locator(".att-thumb").boundingBox())!.width)).toBe(24);
  await expect(chips.nth(2).locator(".att-name")).toBeVisible();

  // the menu: two rows, ONE file item for every kind of file and "Plugins ›"; it opens entirely above the composer,
  // from its left edge
  await page.getByTestId("attach").click();
  const menu = page.getByTestId("attach-menu");
  await expect(menu).toBeVisible();
  await expect(menu.locator(":scope > [role=menuitem]")).toHaveText([/^Add photos and files.*O$/, /^Plugins›$/]);
  await expect(menu.getByText(/Photos & videos|Paste from clipboard/)).toHaveCount(0);
  expect(await page.getByTestId("attach-file-input").getAttribute("accept")).toBeNull(); // pictures, videos, documents alike
  // the menu slides in 3px: measure once it has settled
  const settled = () => page.waitForFunction(() => document.querySelector("[data-testid=attach-menu]")?.getAnimations().every((x) => x.playState !== "running"));
  await settled();
  const m = (await menu.boundingBox())!;
  const c = (await page.getByTestId("composer-box").boundingBox())!;
  expect(m.y + m.height).toBeLessThanOrEqual(c.y);
  expect(Math.abs(m.x - c.x)).toBeLessThanOrEqual(2);
  expect(Math.round(m.width)).toBe(224);
  await expect(page.getByTestId("attach-sub")).toHaveCount(0);
  // the plugins open beside it, bottom edges level, with no overlap: Friren's two enabled plugins (by name, the
  // description as the tooltip), a line, Manage plugins
  await page.getByTestId("attach-plugins").hover();
  const sub = page.getByTestId("attach-sub");
  await expect(sub).toBeVisible();
  await expect(page.getByTestId("attach-plugins")).toHaveAttribute("aria-expanded", "true");
  // "Plugins ›" stays lit while its submenu is open: its fill differs from the menu's
  const lit = await page.evaluate(() => {
    const bg = (sel: string) => getComputedStyle(document.querySelector(sel)!).backgroundColor;
    return [bg("[data-testid=attach-plugins]"), bg("[data-testid=attach-menu]")];
  });
  expect(lit[0]).not.toBe(lit[1]);
  expect(lit[0]).not.toBe("rgba(0, 0, 0, 0)");
  const plugins = sub.getByTestId("attach-plugin");
  await expect(plugins.locator(".att-n")).toHaveText(["Fal", "Holographic"]);
  await expect(plugins.first()).toHaveAttribute("title", "Image generation through fal.ai.");
  await expect(sub.getByTestId("attach-manage")).toHaveText("Manage plugins");
  await settled();
  const [sb, mb] = [(await sub.boundingBox())!, (await menu.boundingBox())!];
  expect(sb.x).toBeGreaterThanOrEqual(mb.x + mb.width);
  expect(Math.abs(sb.y + sb.height - (mb.y + mb.height))).toBeLessThanOrEqual(2);
  for (const row of await plugins.all()) expect(await row.evaluate((e) => e.getBoundingClientRect().height)).toBe(32);
  // back on the file row the submenu closes; Escape closes everything
  await page.getByTestId("attach-files").hover();
  await expect(sub).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  await chips.filter({ hasText: "two.png" }).getByTestId("attach-remove").click();
  await expect(chips).toHaveCount(2);
  await dropFiles(page, [{ name: "notes.txt", type: "text/plain", text: "hello" }]);
  await expect(chips).toHaveCount(3);
  await expect(chips.nth(2)).toHaveAttribute("data-name", "notes.txt");
  await expect(chips.nth(2).locator(".att-badge")).toHaveText("TXT");
  expect(await sendOps()).toEqual([]); // nothing goes until Send
});

test("a plugin picked in the + menu is named at the start of the message; Manage opens Plugins", async ({ page }) => {
  await openFriren(page);
  await page.getByTestId("composer").fill("make a cover image");
  await page.getByTestId("attach").click();
  await page.getByTestId("attach-plugins").click();
  await page.getByTestId("attach-plugin").filter({ hasText: "Fal" }).click();
  await expect(page.getByTestId("attach-menu")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("Use Fal: make a cover image");
  await expect(page.getByTestId("composer")).toBeFocused();
  expect(await sendOps()).toEqual([]); // nothing is sent by picking
  await page.getByTestId("attach").click();
  await page.getByTestId("attach-plugins").hover();
  await page.getByTestId("attach-manage").click();
  await expect(page.getByText("Friren's plugins")).toBeVisible();
});

test("the + menu works from the keyboard: → opens the plugins, ← comes back", async ({ page }) => {
  await openFriren(page);
  await page.getByTestId("attach").click();
  await page.getByTestId("attach-plugins").focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("attach-plugin").first()).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByTestId("attach-sub")).toHaveCount(0);
  await expect(page.getByTestId("attach-plugins")).toBeFocused();
});

test("send attaches each chip in order, then sends; the bubble shows the files", async ({ page }) => {
  await openFriren(page);
  await pickFiles(page, [
    { name: "one.png", mimeType: "image/png", buffer: PNG },
    { name: "two.png", mimeType: "image/png", buffer: PNG },
    { name: "report.pdf", mimeType: "application/pdf", buffer: PDF },
  ]);
  await dropFiles(page, [{ name: "notes.txt", type: "text/plain", text: "hello" }]);
  // paste of a file into the input adds a chip too
  await page.getByTestId("composer").evaluate((el) => {
    const d = new DataTransfer();
    d.items.add(new File(["clip"], "pasted.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  });
  await expect(page.getByTestId("attach-chip")).toHaveCount(5);
  await page.getByTestId("attach-chip").filter({ hasText: "pasted.png" }).getByTestId("attach-remove").click();

  await page.getByTestId("composer").fill("Look at these");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("attach-chip")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("");

  const ops = await sendOps();
  expect(ops.map((c: any) => [c.op, c.params.kind ?? null, c.params.name ?? null])).toEqual([
    ["chat.attach", "image", "one.png"],
    ["chat.attach", "image", "two.png"],
    ["chat.attach", "pdf", "report.pdf"],
    ["chat.attach", "file", "notes.txt"],
    ["chat.send", null, null],
  ]);
  expect(ops.every((c: any) => c.params.bot === "friren")).toBe(true);
  expect(Buffer.from(ops[0].params.data_base64, "base64").equals(PNG)).toBe(true);
  expect(ops[4].params.text).toBe("@file:.hermes/attachments/notes.txt\n\nLook at these");
  expect(ops[4].params.attachment_ids).toHaveLength(2);
  expect(ops[4].params.attachment_ids.every((id: unknown) => typeof id === "string" && id.startsWith("att-"))).toBe(true);

  const mine = page.getByTestId("timeline").getByTestId("bubble-user").last();
  await expect(mine.locator(".b")).toHaveText("Look at these"); // the @file ref is not shown
  await expect(mine.getByTestId("media-image")).toHaveCount(2);
  await expect(mine.getByTestId("sent-file")).toHaveCount(2);
  await expect.poll(() => mine.getByTestId("media-image").first().locator("img").evaluate((e: HTMLImageElement) => e.naturalWidth)).toBe(480);

  // the files sit under the person's bubble (6px), on its right edge: two pictures side by side, then one
  // compact row per file (icon, name, size)
  const box = (l: import("@playwright/test").Locator) => l.evaluate((e) => e.getBoundingClientRect().toJSON() as DOMRect);
  const bub = await box(mine.locator(".b"));
  const files = mine.getByTestId("sent-files");
  await expect(files).toHaveAttribute("data-grid", "2");
  const [a, b] = await Promise.all((await mine.getByTestId("media-image").all()).map(box));
  expect(Math.round(a.top - bub.bottom)).toBe(6);
  expect(Math.abs(a.top - b.top)).toBeLessThanOrEqual(1);
  expect(Math.abs(b.right - bub.right)).toBeLessThanOrEqual(1);
  for (const row of await mine.getByTestId("sent-file").all()) {
    const r = await box(row);
    expect(r.top).toBeGreaterThan(b.bottom);
    expect(Math.abs(r.right - bub.right)).toBeLessThanOrEqual(1);
    expect(r.height).toBeLessThanOrEqual(40);
    await expect(row.locator("svg.media-ic")).toHaveCount(1);
  }
  await expect(mine.getByTestId("sent-file").first().getByTestId("media-file-name")).toHaveText("report.pdf");
});

for (const scenario of ["Bot Chat", "thread", "refused thread send"] as const) {
  test(`${scenario} keeps the next draft through an attachment send`, async ({ page }) => {
    const refused = scenario === "refused thread send";
    const bot = scenario === "Bot Chat" ? "friren" : "kami";
    const session = scenario === "Bot Chat" ? undefined :
      (await mock("mock.threads", { bot, threads: [{ title: "Files" }] })).result.threads[0];
    const calls: Record<string, string>[] = [];
    let releaseUpload: (() => void) | undefined;
    await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
      const server = ws.connectToServer();
      let firstUpload: string | undefined;
      ws.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.op === "chat.attach" || msg.op === "chat.send") calls.push(msg);
        if (msg.op === "chat.attach") firstUpload ??= msg.id;
        if (refused && msg.op === "chat.send" && calls.length === 2) {
          ws.send(JSON.stringify({ id: msg.id, ok: false, error: { code: "bad_request", message: "send refused" } }));
          return;
        }
        server.send(raw);
      });
      server.onMessage((raw) => {
        if (firstUpload && JSON.parse(String(raw)).id === firstUpload) releaseUpload = () => ws.send(raw);
        else ws.send(raw);
      });
    });
    if (scenario !== "Bot Chat") {
      expect(session).toBeTruthy();
      await page.goto("/");
      await page.getByTestId(`thread-row-${session}`).click();
      await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", session);
    } else await openFriren(page);

    const input = page.getByTestId("composer");
    const chips = page.getByTestId("attach-chip");
    const first = "first message";
    const next = refused ? first : "next draft";
    const filename = refused ? "first.txt" : "next.txt";
    await dropFiles(page, [{ name: "first.txt", type: "text/plain", text: "original" }]);
    await input.fill(first);
    await input.press("Enter");
    await expect.poll(() => !!releaseUpload).toBe(true);
    await input.fill("");
    await input.fill(next);
    if (scenario === "Bot Chat") {
      await pickFiles(page, [{ name: filename, mimeType: "text/plain", buffer: Buffer.from("later") }]);
    } else await dropFiles(page, [{ name: filename, type: "text/plain", text: "later" }]);
    releaseUpload!();

    if (refused) await expect(page.locator(".msg-err")).toContainText("send refused");
    await expect(page.getByTestId("send")).toBeEnabled();
    await expect(input).toHaveValue(next);
    await expect(chips).toHaveCount(1);
    await expect(chips).toHaveAttribute("data-name", filename);
    expect(calls.map((c) => c.op)).toEqual(["chat.attach", "chat.send"]);
    await input.press("Enter");
    await expect.poll(() => calls.length).toBe(4);
    expect(calls.map((c) => [c.op, c.bot, c.session, c.name, c.data_base64, c.text])).toEqual([
      ["chat.attach", bot, session, "first.txt", Buffer.from("original").toString("base64"), undefined],
      ["chat.send", bot, session, undefined, undefined, `@file:.hermes/attachments/first.txt\n\n${first}`],
      ["chat.attach", bot, session, filename, Buffer.from("later").toString("base64"), undefined],
      ["chat.send", bot, session, undefined, undefined, `@file:.hermes/attachments/${filename}\n\n${next}`],
    ]);
    await expect(input).toHaveValue("");
    await expect(chips).toHaveCount(0);
  });
}

test("a sound file the person sends plays in their bubble, as a bot's audio does", async ({ page }) => {
  await openFriren(page);
  await pickFiles(page, [{ name: "memo.mp3", mimeType: "audio/mpeg", buffer: Buffer.from("ID3") }]);
  await page.getByTestId("composer").fill("Listen to this");
  await page.getByTestId("composer").press("Enter");
  const mine = page.getByTestId("timeline").getByTestId("bubble-user").last();
  await expect(mine.locator(".b")).toHaveText("Listen to this");
  const player = mine.getByTestId("sent-audio");
  await expect(player).toHaveCount(1);
  await expect(player).toHaveClass(/media-audio/);
  await expect(player).toHaveAttribute("src", /^blob:/);
  await expect(mine.getByTestId("sent-file")).toHaveCount(0);
});

test("over-limit files show a red chip and are not sent; a failed attach sends nothing", async ({ page }) => {
  await openFriren(page);
  await dropFiles(page, [
    { name: "huge.bin", type: "application/octet-stream", size: 100 * 1024 * 1024 + 1 },
    { name: "ok.txt", type: "text/plain", text: "ok" },
  ]);
  const huge = page.getByTestId("attach-chip").filter({ hasText: "huge.bin" });
  await expect(huge).toHaveClass(/bad/);
  await expect(huge.getByTestId("attach-chip-note")).toHaveText("Over 100 MB");
  await page.getByTestId("send").click();
  await expect(page.getByTestId("attach-chip")).toHaveCount(1); // the red chip stays
  let ops = await sendOps();
  expect(ops.map((c: any) => c.params.name ?? c.op)).toEqual(["ok.txt", "chat.send"]);

  await huge.getByTestId("attach-remove").click();
  // let that send's turn finish first: a message typed while a turn runs waits (steer queue) and attaches later
  await page.getByTestId("stop").click();
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await mock("mock.reset");
  await dropFiles(page, [
    { name: "good.png", type: "image/png", text: "png" },
    { name: "fail.png", type: "image/png", text: "png" },
  ]);
  await page.getByTestId("composer").fill("try this");
  await page.getByTestId("send").click();
  await expect(page.getByTestId("attach-error")).toContainText("Couldn't attach fail.png");
  await expect(page.getByTestId("attach-chip")).toHaveCount(2); // chips kept
  await expect(page.getByTestId("composer")).toHaveValue("try this"); // text kept
  ops = await sendOps();
  expect(ops.map((c: any) => c.op)).toEqual(["chat.attach", "chat.attach"]); // no chat.send
});

test("messenger-style dragged images (extensionless MIME or .jfif) attach as image and forward attachment_ids", async ({ page }) => {
  await openFriren(page);
  await dropFiles(page, [
    { name: "", type: "image/png", text: "png" },
    { name: "table.jfif", type: "image/jpeg", text: "jpg" },
  ]);
  const chips = page.getByTestId("attach-chip");
  await expect(chips).toHaveCount(2);
  await expect(chips.nth(0)).toHaveAttribute("data-tile", "true");
  await expect(chips.nth(1)).toHaveAttribute("data-tile", "true");
  await page.getByTestId("send").click();
  await expect(chips).toHaveCount(0);
  const ops = await sendOps();
  expect(ops.map((c: any) => [c.op, c.params.kind ?? null, c.params.name ?? null])).toEqual([
    ["chat.attach", "image", "pasted"],
    ["chat.attach", "image", "table.jfif"],
    ["chat.send", null, null],
  ]);
  expect(ops[2].params.attachment_ids).toHaveLength(2);
});

test("screenshots: chips and the + menu, dark and light", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript(() => localStorage.removeItem("omher.theme"));
  await openFriren(page);
  await page.screenshot({ path: join(SHOTS, "T2-composer-dark.png") });
  await pickFiles(page, [
    { name: "chart.png", mimeType: "image/png", buffer: PNG },
    { name: "quarterly-report-final.pdf", mimeType: "application/pdf", buffer: PDF },
  ]);
  await dropFiles(page, [{ name: "huge.mov", type: "video/quicktime", size: 100 * 1024 * 1024 + 1 }]);
  await page.getByTestId("composer").fill("What changed since last week?");
  await page.getByTestId("attach").click();
  await page.getByTestId("attach-plugins").hover();
  await expect(page.getByTestId("attach-plugin").first()).toBeVisible();
  await page.waitForTimeout(250); // the menu fades in
  await page.screenshot({ path: join(SHOTS, "T2-attach-dark.png") });
  await page.keyboard.press("Escape");
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByTestId("attach").click();
  await page.getByTestId("attach-plugins").hover();
  await page.waitForTimeout(400); // let the theme transition finish
  await page.screenshot({ path: join(SHOTS, "T2-attach-light.png") });
  await page.keyboard.press("Escape");
  await page.getByTestId("attach-chip").filter({ hasText: "huge.mov" }).getByTestId("attach-remove").click();
  await page.getByTestId("send").click();
  await expect(page.getByTestId("timeline").getByTestId("sent-files")).toBeVisible();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "T2-sent-light.png") });
});
