// Two hand-overs that used to cut in one frame: the sidebar's "Needs you" line leaving after the last ask is answered
// (every bot row jumped up a row at once), and the Plans panel closing (the graph vanished, then an empty panel shrank).
// Each test samples every animation frame and pins that the change is spread over several frames.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";
import { blobPlan, BLOB_BOT, BLOB_RUN } from "./blob-plan";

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
      if (msg.id === "m1") res(msg);
    };
    ws.send(JSON.stringify({ id: "m1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const mod = async (page: Page) => ((await page.evaluate(() => /Mac/.test(navigator.platform))) ? "Meta" : "Control");

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await page.addInitScript(() => {
    if (sessionStorage.getItem("motion-e2e")) return;
    sessionStorage.setItem("motion-e2e", "1");
    localStorage.removeItem("omher.pinned");
    localStorage.setItem("omher.roster", JSON.stringify(["kami", "friren", "default", "omh-tui"]));
  });
});

/** Samples, every frame for `ms`, the top of the bot row below the strip and how much of the strip is left. */
const sampleRows = (page: Page, ms: number) =>
  page.evaluate(
    (ms) =>
      new Promise<{ top: number; strip: number }[]>((res) => {
        const out: { top: number; strip: number }[] = [];
        const t0 = performance.now();
        const tick = () => {
          const row = document.querySelector('[data-testid="bot-kami"]');
          const w = document.querySelector(".needs-w");
          out.push({ top: row ? row.getBoundingClientRect().top : -1, strip: w ? w.getBoundingClientRect().height : 0 });
          if (performance.now() - t0 < ms) requestAnimationFrame(tick);
          else res(out);
        };
        requestAnimationFrame(tick);
      }),
    ms,
  );

async function askAndFocus(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bot-friren").getByTestId("bot-sub")).toContainText("updater");
  await mock("mock.ask", { bot: "friren", kind: "approval" });
  await expect(page.getByTestId("needs-strip")).toBeVisible();
  // answer it from the card in the timeline, the way a person presses Allow
  await page.getByTestId("bot-friren").click();
  const card = page.getByTestId("timeline").getByTestId("card-approval");
  await expect(card.getByRole("button", { name: "Allow once", exact: true })).toBeEnabled();
  await card.focus();
}

test("answering the last ask: the Needs you line folds away and the rows below glide up", async ({ page }) => {
  await askAndFocus(page);
  const before = await page.getByTestId("bot-kami").boundingBox();
  const sampling = sampleRows(page, 700);
  await page.keyboard.press("2");
  const frames = await sampling;
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  await expect(page.locator(".needs-w")).toHaveCount(0);
  const after = await page.getByTestId("bot-kami").boundingBox();
  expect(before!.y - after!.y, "the rows move up once the line is gone").toBeGreaterThan(20);
  // at least one frame shows the row part-way: neither at its old top nor at its new one
  const mid = frames.filter((f) => f.top > after!.y + 2 && f.top < before!.y - 2);
  expect(mid.length, JSON.stringify(frames.map((f) => Math.round(f.top)))).toBeGreaterThan(0);
  // the leftover copy is not a control: no strip button, nothing to tab to
  await expect(page.locator(".needs-w.leaving button")).toHaveCount(0);
});

test("with reduced motion the line goes at once and leaves nothing behind", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await askAndFocus(page);
  await page.keyboard.press("2");
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  await expect(page.locator(".needs-w")).toHaveCount(0, { timeout: 100 });
});

test("closing the Plans panel: the graph stays in the panel while it narrows, and fades with it", async ({ page }) => {
  await mock("mock.runSet", { bot: BLOB_BOT, run: blobPlan([]) });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId(`bot-${BLOB_BOT}`).click();
  await page.keyboard.press(`${await mod(page)}+Period`);
  await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
  await dockPanel(page);
  await page.getByTestId("panel-tab-runs").click();
  const graph = page.locator(`[data-testid="run-graph-box"][data-run="${BLOB_RUN}"]`);
  await expect(graph).toBeVisible();
  // the panel finished opening
  await expect.poll(() => page.getByTestId("details").evaluate((e) => e.getBoundingClientRect().width)).toBeGreaterThan(400);

  const sampling = page.evaluate(
    () =>
      new Promise<{ open: boolean; w: number; graph: number; op: number }[]>((res) => {
        const out: { open: boolean; w: number; graph: number; op: number }[] = [];
        const t0 = performance.now();
        const tick = () => {
          const win = document.querySelector('[data-testid="window"]')!;
          const d = document.querySelector('[data-testid="details"]')!;
          const inner = d.querySelector(".details-in");
          out.push({
            open: win.classList.contains("panel-open"),
            w: d.getBoundingClientRect().width,
            graph: d.querySelectorAll('[data-testid="run-graph-box"]').length,
            op: inner ? Number(getComputedStyle(inner).opacity) : -1,
          });
          if (performance.now() - t0 < 900) requestAnimationFrame(tick);
          else res(out);
        };
        requestAnimationFrame(tick);
      }),
  );
  await page.keyboard.press(`${await mod(page)}+Period`);
  const frames = await sampling;
  await expect(page.getByTestId("window")).not.toHaveClass(/\bpanel-open\b/);
  const closing = frames.filter((f) => !f.open && f.w > 8);
  expect(closing.length, "the panel narrows over several frames").toBeGreaterThan(1);
  // no frame of a closing, still-wide panel without its graph (the empty grey panel)
  const empty = closing.filter((f) => f.graph === 0);
  expect(empty, JSON.stringify(frames)).toEqual([]);
  // and the content fades with the panel rather than staying fully drawn to the last frame
  expect(closing.some((f) => f.op > 0 && f.op < 1), JSON.stringify(closing.map((f) => f.op))).toBe(true);
});
