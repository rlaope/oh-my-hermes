// Files the bot sends: `MEDIA:/path` lines in an answer become an image tile (with a lightbox), a video
// player and a file card, read through the read-only `media.read` op. The line itself is never shown.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
// screenshots stay in the app's own ignored test-results/, never under anyone's Hermes home
const SHOTS = process.env.OMHER_SHOTS || join(process.cwd(), "test-results", "shots", "omher-v02");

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

async function openHermes(page: Page) {
  await page.goto("/");
  await page.getByTestId("bot-default").click();
  await expect(page.getByTestId("header").getByText("Hermes", { exact: true })).toBeVisible();
  return page.getByTestId("timeline");
}

test.beforeEach(async () => {
  expect((await mock("mock.reset")).ok).toBe(true);
});

test("MEDIA lines become an image tile, a video and a file card, never literal text", async ({ page }) => {
  const tl = await openHermes(page);
  const bubble = tl.getByTestId("bubble-bot").filter({ hasText: "Here they are." });
  await expect(bubble).toBeVisible();
  await expect(tl).not.toContainText("MEDIA:");
  await expect(page.getByTestId("bot-default")).toContainText("Before and after:");

  const media = bubble.getByTestId("media");
  // in the order the lines came: image, video, file
  await expect(media.locator(":scope > *")).toHaveCount(3);
  const img = media.getByTestId("media-image").locator("img");
  await expect(img).toBeVisible();
  await expect.poll(() => img.evaluate((e: HTMLImageElement) => e.naturalWidth)).toBe(480);
  // one picture and one video: each keeps its own shape (480×300 → 420×262.5), no crop
  const box = (await img.boundingBox())!;
  expect(box.width).toBeLessThanOrEqual(420);
  expect(Math.abs(box.width / box.height - 480 / 300)).toBeLessThan(0.02);
  expect(await media.getByTestId("media-image").evaluate((e) => getComputedStyle(e).borderRadius)).toBe("8px");

  const video = media.getByTestId("media-video");
  await expect(video).toHaveAttribute("preload", "metadata");
  await expect(video).toHaveAttribute("controls", "");
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 10_000 }).toBeGreaterThanOrEqual(1);
  expect((await video.boundingBox())!.width).toBeLessThanOrEqual(420);

  // a file is one compact row: icon, name, size, Open, all on one line
  const card = media.getByTestId("media-file");
  await expect(card.getByTestId("media-file-name")).toHaveText("report.zip");
  await expect(card.getByTestId("media-file-size")).toHaveText("136 B");
  await expect(card.getByTestId("media-open")).toBeVisible();
  await expect(card.getByTestId("media-reveal")).toHaveCount(0); // desktop app only
  // The icon stays visible at rest and reaches full contrast on hover.
  const acts = card.locator(".media-acts");
  await page.mouse.move(1, 1);
  await expect(card.getByRole("button", { name: "Open", exact: true })).toBeVisible();
  await expect.poll(() => acts.evaluate((e) => getComputedStyle(e).opacity)).toBe("0.66");
  await card.hover();
  await expect.poll(() => acts.evaluate((e) => getComputedStyle(e).opacity)).toBe("1");
  const parts = await Promise.all(
    [card.locator("svg.media-ic"), card.getByTestId("media-file-name"), card.getByTestId("media-file-size"), card.getByTestId("media-open")].map(
      async (l) => (await l.boundingBox())!,
    ),
  );
  const cardBox = (await card.boundingBox())!;
  expect(cardBox.height).toBeLessThanOrEqual(40);
  for (let i = 1; i < parts.length; i++) expect(parts[i].x).toBeGreaterThan(parts[i - 1].x + parts[i - 1].width - 1);
  for (const b of parts) expect(Math.abs(b.y + b.height / 2 - (cardBox.y + cardBox.height / 2))).toBeLessThanOrEqual(2);

  // the file card asked for name and size only; image and video got their bytes, each file once even where two
  // answers show it (the second tile reuses the first read)
  await expect(tl.getByTestId("media-image")).toHaveCount(4);
  await expect.poll(() => tl.getByTestId("media-loading").count()).toBe(0);
  const reads = (await mock("mock.calls")).result.calls.filter((c: any) => c.op === "media.read");
  expect(reads.map((c: any) => [c.params.path, c.params.info === true]).sort()).toEqual([
    ["/w/media/chart-after.png", false],
    ["/w/media/chart.png", false],
    ["/w/media/clip.mp4", false],
    ["/w/media/report.zip", true],
  ]);
});

/** Left/top/right/bottom of an element, rounded to 0.5px. */
const rect = (l: import("@playwright/test").Locator) =>
  l.evaluate((e) => {
    const r = e.getBoundingClientRect();
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width };
  });

test("files stack under the caption in the bubble column: same left edge, 6px below, one face per run", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const tl = await openHermes(page);
  await expect(tl.getByTestId("media-image")).toHaveCount(4);
  await expect.poll(() => tl.getByTestId("media-loading").count()).toBe(0);

  // the caption bubble and its files: tile left == bubble left (±1px), tile top below the bubble
  const msg = tl.getByTestId("bubble-bot").filter({ hasText: "Here they are." });
  const bub = await rect(msg.locator(".b"));
  const first = await rect(msg.getByTestId("media").locator(":scope > *").first());
  expect(Math.abs(first.left - bub.left)).toBeLessThanOrEqual(1);
  expect(first.top).toBeGreaterThan(bub.bottom);
  expect(Math.round(first.top - bub.bottom)).toBe(6);
  // every file in the message starts on that same edge, and the caption is one line (not squeezed beside a tile)
  for (const el of await msg.getByTestId("media").locator(":scope > *").all()) expect(Math.abs((await rect(el)).left - bub.left)).toBeLessThanOrEqual(1);
  expect(await msg.locator(".b").evaluate((e) => e.getClientRects().length)).toBe(1);
  const face = await rect(msg.locator(".msg-face"));
  expect(bub.left - face.right).toBe(10);

  // a files-only answer still gets the face (first of its run) and the same column
  const only = tl.getByTestId("bubble-bot").filter({ has: page.locator('img[alt="chart-after.png"]') }).first();
  await expect(only.locator(".b")).toHaveCount(0);
  await expect(only.locator(".msg-face:not(.blank)")).toHaveCount(1);
  expect(Math.abs((await rect(only.getByTestId("media-image"))).left - bub.left)).toBeLessThanOrEqual(1);
  // one picture: at most min(420px, column), its own shape
  const one = await rect(only.getByTestId("media-image"));
  expect(one.width).toBeLessThanOrEqual(420);
  expect(Math.abs(one.width / (one.bottom - one.top) - 480 / 300)).toBeLessThan(0.02);

  // the next answer in the run hides its face but keeps the column; its two pictures sit side by side
  const two = tl.getByTestId("bubble-bot").filter({ hasText: "Before and after:" });
  await expect(two.locator(".msg-face.blank")).toHaveCount(1);
  const twoBub = await rect(two.locator(".b"));
  const [a, b] = await Promise.all(
    (await two.getByTestId("media-image").all()).map((l) => rect(l)),
  );
  expect(Math.abs(a.left - twoBub.left)).toBeLessThanOrEqual(1);
  expect(a.top).toBeGreaterThan(twoBub.bottom);
  expect(Math.abs(a.top - b.top)).toBeLessThanOrEqual(1);
  expect(b.left).toBeGreaterThan(a.right);
  expect(b.right - a.left).toBeLessThanOrEqual(421);
  expect(await two.getByTestId("media").getAttribute("data-grid")).toBe("2");

  // the face column of that run holds exactly one face
  const run = tl.locator(".row-assistant").filter({ has: page.getByTestId("media") });
  await expect(run).toHaveCount(3);
  await expect(run.locator(".msg-face:not(.blank)")).toHaveCount(2); // the "Here they are." run, then the files-only run
  const runFaces = await run.evaluateAll((rows) =>
    rows.map((r) => r.querySelectorAll(".msg-face:not(.blank)").length),
  );
  expect(runFaces).toEqual([1, 1, 0]);

  // style: radius ≤10px, 12-13px type, no gradient
  for (const sel of ['[data-testid="media-image"]', '[data-testid="media-file"]', ".media-video"]) {
    const st = await tl.locator(sel).first().evaluate((e) => {
      const cs = getComputedStyle(e);
      return { r: parseFloat(cs.borderTopLeftRadius), img: cs.backgroundImage };
    });
    expect(st.r).toBeLessThanOrEqual(10);
    expect(st.img).toBe("none");
  }
  const sizes = await tl.getByTestId("media-file").first().evaluate((e) =>
    [".media-name", ".media-size", "button"].map((s) => parseFloat(getComputedStyle(e.querySelector(s)!).fontSize)),
  );
  for (const px of sizes) expect(px >= 12 && px <= 13).toBe(true);
});

test("the image opens in a lightbox; Escape and a click close it", async ({ page }) => {
  const tl = await openHermes(page);
  const tile = tl.getByTestId("media-image").first();
  await tile.click();
  const box = page.getByTestId("lightbox");
  await expect(box).toBeVisible();
  const full = await box.boundingBox();
  const vp = page.viewportSize()!;
  expect(Math.round(full!.width)).toBe(vp.width);
  expect(Math.round(full!.height)).toBe(vp.height);
  await page.keyboard.press("Escape");
  await expect(box).toHaveCount(0);
  await tile.click();
  await expect(box).toBeVisible();
  await box.click({ position: { x: 10, y: 10 } });
  await expect(box).toHaveCount(0);
});

test("media.read serves only files the bot named; anything else says it couldn't load", async ({ page }) => {
  const denied = await mock("media.read", { bot: "default", path: "/etc/hosts" });
  expect(denied.ok).toBe(false);
  expect(denied.error.code).toBe("not_found");
  const otherBot = await mock("media.read", { bot: "kami", path: "/w/media/chart.png" });
  expect(otherBot.error.code).toBe("not_found");

  const tl = await openHermes(page);
  await expect(tl.getByTestId("media-file").first()).toBeVisible();
  await mock("mock.emit", {
    events: [{ event: "message", bot: "default", id: "m-missing", text: "Sorry:\nMEDIA:/w/media/gone.png" }],
  });
  await expect(tl.getByTestId("media-error")).toContainText("Couldn't load file");
  await expect(tl).not.toContainText("MEDIA:");
});

test("a file the bot sent that could not be read has Retry, which reads it again", async ({ page }) => {
  const tl = await openHermes(page);
  await expect(tl.getByTestId("media-file").first()).toBeVisible();
  await mock("mock.mediaFail", { n: 1 });
  // a file not shown yet (one already read comes from the app's own copy and never reaches the bridge)
  await mock("mock.mediaNamed", { bot: "default", path: "/w/media/chart-retry.png" });
  await mock("mock.emit", { events: [{ event: "message", bot: "default", id: "m-retry", text: "The chart again:\nMEDIA:/w/media/chart-retry.png" }] });
  const answer = tl.getByTestId("bubble-bot").filter({ hasText: "The chart again:" });
  await expect(answer.getByTestId("media-error")).toContainText("Couldn't load file");
  await answer.getByTestId("media-retry").click();
  await expect(answer.getByTestId("media-error")).toHaveCount(0);
  await expect(answer.getByTestId("media-image")).toBeVisible();
});

test("a file the bot sends in a thread plays in that thread, read as the bot's own", async ({ page }) => {
  const { result } = await mock("mock.threads", { bot: "default", threads: [{ title: "Render the clip", ago: 60 }] });
  const thread = result.threads[0];
  await mock("mock.threadAnswer", { bot: "default", thread, text: "Rendered.\n\nMEDIA:/w/media/clip.mp4" });
  await page.goto("/");
  await page.getByText("Render the clip", { exact: true }).click();
  const pane = page.getByTestId("thread-chat");
  await expect(pane).toHaveAttribute("data-thread", thread);
  const video = pane.getByTestId("media-video");
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 10_000 }).toBeGreaterThanOrEqual(1);
  await expect(pane).not.toContainText("MEDIA:");
  // asked as the bot, never as the thread's chat key
  const reads = (await mock("mock.calls")).result.calls.filter((c: any) => c.op === "media.read" && c.params.path === "/w/media/clip.mp4");
  expect(reads.length).toBeGreaterThan(0);
  for (const c of reads) expect(c.params.bot).toBe("default");
  // The browser build has no Finder but still opens the player in the panel.
  await expect(pane.getByTestId("media-actions")).toHaveCount(0);
  await pane.getByTestId("media-video-view").click();
  const preview = page.getByTestId("chat-preview").locator("video");
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(1);
});

test("an image the bot sends in a thread shows as a picture there, never as the MEDIA line", async ({ page }) => {
  const { result } = await mock("mock.threads", { bot: "default", threads: [{ title: "Draw the chart", ago: 60 }] });
  const thread = result.threads[0];
  await mock("mock.threadAnswer", { bot: "default", thread, text: "Here it is.\n\nMEDIA:/w/media/chart.png" });
  await page.goto("/");
  await page.getByText("Draw the chart", { exact: true }).click();
  const pane = page.getByTestId("thread-chat");
  await expect(pane).toHaveAttribute("data-thread", thread);
  const img = pane.getByTestId("media-image");
  await expect(img).toBeVisible();
  await expect.poll(() => img.locator("img").first().evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0);
  await expect(pane).not.toContainText("MEDIA:");
  const reads = (await mock("mock.calls")).result.calls.filter((c: any) => c.op === "media.read" && c.params.path === "/w/media/chart.png");
  expect(reads.length).toBeGreaterThan(0);
  for (const c of reads) expect(c.params.bot).toBe("default");
});

test("screenshots: media in the chat, dark and light", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript(() => localStorage.removeItem("omher.theme"));
  const tl = await openHermes(page);
  await expect.poll(() => tl.getByTestId("media-video").evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(1);
  await expect.poll(() => tl.getByTestId("media-loading").count()).toBe(0);
  const caption = tl.getByTestId("bubble-bot").filter({ hasText: "Here they are." });
  // two frames per theme: the image, video and file answer; then the files-only answer and the two pictures
  const shoot = async (theme: string) => {
    await caption.evaluate((e) => e.scrollIntoView({ block: "start" }));
    await page.mouse.move(1400, 880);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `T1-media-${theme}.png`) });
    await tl.evaluate((e) => (e.scrollTop = e.scrollHeight));
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `T1-media-grid-${theme}.png`) });
  };
  await shoot("dark");
  await tl.getByTestId("media-image").first().click();
  await expect(page.getByTestId("lightbox")).toBeVisible();
  await page.screenshot({ path: join(SHOTS, "T1-lightbox-dark.png") });
  await page.keyboard.press("Escape");
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.waitForTimeout(400); // let the theme transition finish
  await shoot("light");
});

test("file name and Open share a sidebar with a file-specific Changes view and isolated web links", async ({ page }) => {
  const requests: string[] = [];
  await page.route("https://example.org/**", (route) => {
    requests.push(route.request().url());
    return route.fulfill({ contentType: "text/html", body: "<h1>Documentation</h1>" });
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const path = "/w/gateway/README.md";
  await mock("mock.mediaNamed", { bot: "kami", path });
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "m-doc", text: "Release notes\nMEDIA:" + path }] });
  const card = page.getByTestId("media-file").filter({ hasText: "README.md" });
  const panel = page.getByTestId("details").getByTestId("chat-preview");
  await card.getByTestId("media-file-name").click();
  await expect(panel.getByRole("heading")).toHaveText("Gateway notes");
  await expect(panel.locator("strong").last()).toHaveText("60s");
  await expect(panel.locator("img")).toHaveCount(0);
  expect(requests).toEqual([]);
  await panel.getByTestId("preview-changes").click();
  await expect(panel.getByTestId("file-changes")).toContainText("+Upstream closes idle connections after 60s.");
  await expect(panel.getByTestId("file-changes")).not.toContainText("upstream.py");
  await panel.getByRole("button", { name: "Preview", exact: true }).click();
  await panel.getByRole("link").click();
  await expect(panel.frameLocator("iframe").getByRole("heading")).toHaveText("Documentation");
  expect(requests).toEqual(["https://example.org/docs"]);
  await expect(panel.locator("iframe")).toHaveAttribute("sandbox", "allow-scripts");
  // The native child uses this same host rectangle and would intercept drags even under a higher DOM z-index.
  const handle = page.getByTestId("panel-resizer");
  await expect(handle).toBeVisible();
  const leftInset = () => panel.locator("iframe").evaluate((site) =>
    site.getBoundingClientRect().left - site.parentElement!.getBoundingClientRect().left,
  );
  expect(await leftInset()).toBeGreaterThanOrEqual((await handle.boundingBox())!.width);
  await panel.getByTestId("panel-max").click();
  await expect(handle).toHaveCount(0);
  expect(await leftInset()).toBe(0);
  await panel.getByTestId("panel-max").click();
  await panel.getByRole("button", { name: "Back", exact: true }).click();
  await expect(panel.getByRole("heading")).toHaveText("Gateway notes");
  await panel.getByRole("button", { name: /Close/ }).click();
  await expect(panel).toHaveCount(0);
  await expect(page.getByTestId("composer")).toBeFocused();
  await card.hover();
  await card.getByTestId("media-open").click();
  await expect(panel.getByRole("heading")).toHaveText("Gateway notes");
  await panel.getByRole("button", { name: /Close/ }).click();
  await page.getByTestId("places").click();
  await page.getByTestId("overview-artifact-row").filter({ hasText: "README.md" }).click();
  await expect(panel.getByRole("heading")).toHaveText("Gateway notes");
  await page.getByTestId("bot-default").click();
  await expect(panel).toHaveCount(0);
});

test("archives and files outside Git show honest fallback states", async ({ page }) => {
  const tl = await openHermes(page);
  await tl.getByTestId("media-file").first().getByTestId("media-file-name").click();
  const panel = page.getByTestId("chat-preview");
  await expect(panel).toContainText("No preview for this file type");
  await panel.getByTestId("preview-changes").click();
  await expect(panel).toContainText("outside the bot");
});
