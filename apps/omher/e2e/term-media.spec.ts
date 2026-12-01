// Terminal inline media (Mode 3: hover preview + click in-app viewer; Mode 4: inline animated GIF
// via OSC 1337 and verified local image/GIF/video via `OSC 1337;OmherMedia=...`).
import { expect, test, type Page } from "@playwright/test";
import { feed, mock, modKey, newTerminal, openApp, pointAt } from "./term-find-helpers";

test.use({ colorScheme: "dark" });
test.beforeEach(async () => {
  await mock("mock.reset");
});

const DIR = "/home/you/code/web-app";
const PNG_1x1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==";
const GIF_1x1 = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
const MP4_DATA = "data:video/mp4;base64,AAAAIGZ0eXBtcDQyAAAAAG1wNDJpc29t";

async function setupMedia(page: Page) {
  await openApp(page);
  await newTerminal(page);
  await page.evaluate(
    ([dir, png, gif, mp4]) => {
      const w = window as unknown as Record<string, unknown>;
      w.__omherMockFiles = {
        [`${dir}/out/shot.png`]: "file",
        [`${dir}/out/loop.gif`]: "file",
        [`${dir}/out/demo.mp4`]: "file",
      };
      w.__omherMockMedia = {
        [`${dir}/out/shot.png`]: { kind: "image", mime: "image/png", base64: png, size: 70 },
        [`${dir}/out/loop.gif`]: { kind: "gif", mime: "image/gif", base64: gif, size: 42 },
        [`${dir}/out/demo.mp4`]: { kind: "video", mime: "video/mp4", dataUrl: mp4, size: 24 },
      };
    },
    [DIR, PNG_1x1, GIF_1x1, MP4_DATA] as const,
  );
}

async function hover(page: Page, text: string) {
  const p = await pointAt(page, text, 0, Math.min(text.length, 8));
  await page.mouse.move(p.x - 3, p.y);
  await page.mouse.move(p.x, p.y);
  return p;
}

async function modClick(page: Page, p: { x: number; y: number }) {
  const key = await modKey(page);
  await page.keyboard.down(key);
  await page.mouse.click(p.x, p.y);
  await page.keyboard.up(key);
}

test("hovering a confirmed media path previews it inline; Cmd/Ctrl+click opens the in-app viewer without external open", async ({ page }) => {
  await setupMedia(page);
  await feed(page, "\r\nsaved out/shot.png and out/demo.mp4 here\r\n");

  const p = await hover(page, "out/shot.png");
  const card = page.getByTestId("term-media-hover");
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute("data-kind", "image");
  await expect(card).toContainText("shot.png");

  await modClick(page, p);
  const viewer = page.getByTestId("term-media-viewer");
  await expect(viewer).toBeVisible();
  await expect(viewer.getByTestId("term-media-image")).toBeVisible();
  // Did not launch the OS external opener automatically
  const openCalls = await page.evaluate(() => ((window as unknown as { __omherFileLinkCalls?: { op: string }[] }).__omherFileLinkCalls ?? []).filter((c) => c.op === "open"));
  expect(openCalls).toHaveLength(0);

  // Explicit "Open in app" button still invokes the OS opener
  await viewer.getByTestId("term-media-open-ext").click();
  await expect
    .poll(() => page.evaluate(() => ((window as unknown as { __omherFileLinkCalls?: { op: string }[] }).__omherFileLinkCalls ?? []).filter((c) => c.op === "open").length))
    .toBe(1);

  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);

  // Video path opens video player inside Omher
  const vp = await hover(page, "out/demo.mp4");
  await expect(page.getByTestId("term-media-hover")).toHaveAttribute("data-kind", "video");
  await modClick(page, vp);
  await expect(page.getByTestId("term-media-viewer").getByTestId("term-media-video")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("term-media-viewer")).toHaveCount(0);
});

test("inline OSC 1337 animated GIF and OmherMedia video mount inside the terminal and clear when Show images turns off", async ({ page }) => {
  await setupMedia(page);
  // Wait for lazy image add-on + media overlay registration
  await expect
    .poll(() =>
      page.evaluate(() => {
        const host = document.querySelector('[data-testid="terminal"] .xterm');
        type T = { element?: HTMLElement; _addonManager?: { _addons?: { instance: { storageLimit?: number } }[] } };
        const t = [...((window as unknown as { __omherTerms?: Set<T> }).__omherTerms ?? [])].find((x) => x.element === host);
        return (t?._addonManager?._addons ?? []).some((a) => a.instance.storageLimit === 32);
      }),
    )
    .toBe(true);

  const gifSeq = `\x1b]1337;File=inline=1;width=24;height=8:${GIF_1x1}\x07`;
  const vidPathB64 = Buffer.from("out/demo.mp4", "utf8").toString("base64");
  const vidSeq = `\x1b]1337;OmherMedia=path=${vidPathB64};cols=36;rows=10;col=2\x07`;

  await feed(page, `\r\n${gifSeq}\r\n\r\n${vidSeq}\r\n`);

  const gifEl = page.locator('[data-testid="term-inline-media"][data-kind="gif"]');
  const vidEl = page.locator('[data-testid="term-inline-media"][data-kind="video"]');
  await expect(gifEl).toHaveCount(1);
  await expect(vidEl).toHaveCount(1);
  await expect(vidEl.locator("video")).toHaveCount(1);

  // Expand button opens the same in-app viewer
  await vidEl.getByTestId("term-inline-media-expand").click({ force: true });
  await expect(page.getByTestId("term-media-viewer").getByTestId("term-media-video")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("term-media-viewer")).toHaveCount(0);

  // Turning Show images off removes all inline media overlays
  await page.evaluate(async () => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings({ images: false });
  });
  await expect(page.getByTestId("term-inline-media")).toHaveCount(0);
});
