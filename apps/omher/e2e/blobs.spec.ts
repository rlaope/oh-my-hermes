// The Plans panel's blobs (runs/PanelBlobs.tsx, runs/blobScene.ts): small creatures in the empty room under a short
// plan, tied to its nodes' states. They show only with room, never take a click or move the content, go with the
// Settings switch, stand still under reduced motion, and act out a node failing, being retried and finishing as the
// mock's plan steps through those states.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";
import { blobPlan, BLOB_BOT, BLOB_RUN, type PlanNode } from "./blob-plan";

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
      if (msg.id === "b1") res(msg);
    };
    ws.send(JSON.stringify({ id: "b1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const setPlan = (nodes: PlanNode[]) => mock("mock.runSet", { bot: BLOB_BOT, run: blobPlan(nodes) });

async function mod(page: Page) {
  return (await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta" : "Control";
}
/** Friren's chat with the panel open on Plans, showing the blob plan. */
async function openPlans(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId(`bot-${BLOB_BOT}`).click();
  await page.keyboard.press(`${await mod(page)}+Period`);
  await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
  await dockPanel(page);
  await page.getByTestId("panel-tab-runs").click();
  await expect(page.locator(`[data-testid="run-graph-box"][data-run="${BLOB_RUN}"]`)).toBeVisible();
}
/** Reads the plan again now (the panel's Refresh), instead of waiting for the 3 s poll. */
const reread = (page: Page) => page.locator(".pn-ref").click();
const scene = (page: Page) => page.getByTestId("panel-blobs");

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("with room under a short plan: blobs, and with one node running an aura; never over the content, never scrolling it", async ({ page }) => {
  await setPlan([["draft", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-tier", "aura");
  await expect(scene(page)).toHaveAttribute("data-acts", /n:draft/);
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  await expect.poll(async () => Number(await scene(page).getAttribute("data-aura"))).toBeGreaterThan(0);
  const m = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>('[data-testid="panel-blobs"]')!;
    const scroll = el.closest<HTMLElement>(".pn-scroll")!;
    const body = el.closest<HTMLElement>(".pn-body")!;
    const kids = [...body.querySelectorAll<HTMLElement>("*")].filter((e) => !el.contains(e) && e.getBoundingClientRect().height > 0);
    return {
      top: el.getBoundingClientRect().top,
      bottom: el.getBoundingClientRect().bottom,
      contentBottom: Math.max(...kids.map((e) => e.getBoundingClientRect().bottom)),
      scrollBottom: scroll.getBoundingClientRect().bottom,
      overflow: scroll.scrollHeight - scroll.clientHeight,
      events: getComputedStyle(el).pointerEvents,
      hidden: el.getAttribute("aria-hidden"),
    };
  });
  expect(m.top - m.contentBottom, JSON.stringify(m)).toBeGreaterThanOrEqual(64);
  expect(Math.abs(m.bottom - m.scrollBottom)).toBeLessThanOrEqual(1);
  expect(m.overflow).toBe(0);
  expect(m.events).toBe("none");
  expect(m.hidden).toBe("true");
});

test("a plan that fills the panel has no scene, and the aura goes first as it fills", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-tier", "aura");
  const many = (n: number): PlanNode[] => Array.from({ length: n }, (_, i) => [`n${i}`, i === 0 ? "running" : "waiting"]);
  const tiers: string[] = [];
  // one node at a time: a row of boxes takes about as much room as the band where the blobs show without the aura
  for (let n = 2; n <= 15; n++) {
    await setPlan(many(n));
    await reread(page);
    await expect(page.getByTestId("run-node")).toHaveCount(n);
    tiers.push((await scene(page).getAttribute("data-tier"))!);
  }
  expect(tiers.at(-1)).toBe("none");
  // aura, then blobs alone, then nothing: never back up as the plan grows
  const rank = { aura: 2, blobs: 1, none: 0 } as Record<string, number>;
  for (let i = 1; i < tiers.length; i++) expect(rank[tiers[i]], tiers.join(" ")).toBeLessThanOrEqual(rank[tiers[i - 1]]);
  expect(tiers).toContain("blobs");
  await expect(scene(page)).toBeHidden();
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
});

test("the scene takes no click: the point under it is the panel's own", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-tier", "aura");
  const hit = await page.evaluate(() => {
    const r = document.querySelector('[data-testid="panel-blobs"]')!.getBoundingClientRect();
    const el = document.elementFromPoint(r.left + r.width / 2, r.bottom - 12)!;
    return { inScene: !!el.closest('[data-testid="panel-blobs"]'), panel: !!el.closest(".pn-scroll") };
  });
  expect(hit).toEqual({ inScene: false, panel: true });
  // a node above it still answers a click
  await page.getByTestId("run-node").first().click();
  await expect(page.getByTestId("run-node").first()).toHaveAttribute("aria-pressed", "true");
});

test("Settings › General › Blobs in Plans turns it off, remembered with the rest of Appearance", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveCount(1);
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  const sw = page.getByTestId("look-blobs");
  await expect(sw).toHaveAttribute("aria-checked", "true");
  await sw.click();
  await expect(sw).toHaveAttribute("aria-checked", "false");
  // one key, the one Appearance already writes
  const look = await page.evaluate(() => JSON.parse(localStorage.getItem("omher.look") ?? "{}"));
  expect(look).toMatchObject({ blobs: false });
  await page.reload();
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("look-blobs")).toHaveAttribute("aria-checked", "false");
  await page.goto("/");
  await page.getByTestId(`bot-${BLOB_BOT}`).click();
  if (!/\bpanel-open\b/.test((await page.getByTestId("window").getAttribute("class")) ?? "")) await page.keyboard.press(`${await mod(page)}+Period`);
  await dockPanel(page);
  await page.getByTestId("panel-tab-runs").click();
  await expect(page.locator(`[data-testid="run-graph-box"][data-run="${BLOB_RUN}"]`)).toBeVisible();
  await expect(scene(page)).toHaveCount(0);
});

test("Settings search finds the switch", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-search").fill("blobs");
  await page.getByTestId("settings-result").filter({ hasText: "Blobs in Plans" }).click();
  await expect(page.getByTestId("look-blobs")).toBeVisible();
});

test("reduced motion: one still frame, no loop, the state shown by pose", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await setPlan([
    ["a", "running"],
    ["b", "failed"],
  ]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-tier", "aura");
  await expect(scene(page)).toHaveAttribute("data-acts", /down:n:b/);
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
  const shot = () => page.evaluate(() => document.querySelector<HTMLCanvasElement>('[data-testid="panel-blobs"] canvas')!.toDataURL());
  const a = await shot();
  await page.waitForTimeout(1200);
  expect(await shot()).toBe(a);
  await expect(scene(page)).toHaveAttribute("data-motes", "0");
});

test("a hidden window stops the loop, and it starts again when the window comes back", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  const vis = (state: "hidden" | "visible") =>
    page.evaluate((s) => {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => s });
      document.dispatchEvent(new Event("visibilitychange"));
    }, state);
  await vis("hidden");
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
  await expect(scene(page)).toHaveClass(/\bparked\b/);
  // a plan read while hidden steps the scene once; its CSS layers stay paused until the window comes back. (The
  // scene writes what it does at most four times a second while it moves: the wait lets that one step write.)
  await page.waitForTimeout(300);
  await setPlan([["a", "running"], ["b", "running"]]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /n:b/);
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
  await expect(scene(page)).toHaveClass(/\bparked\b/);
  await vis("visible");
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  await expect(scene(page)).not.toHaveClass(/\bparked\b/);
});

test("a node fails (it trips and lies there), is retried (another blob helps it up), and finishes (it blushes)", async ({ page }) => {
  await setPlan([
    ["write", "running"],
    ["check", "running"],
  ]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /n:write/);
  // attempt 1 settles as a retry and attempt 2 opens, as a dag retry is written: the node never leaves running
  await setPlan([
    ["write", "running", { retried: 1 }],
    ["check", "running"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /(trip|down):n:write/);
  await expect(scene(page)).toHaveAttribute("data-acts", /(notice|assist|push):n:check/, { timeout: 8000 });
  await expect(scene(page)).toHaveAttribute("data-acts", /rise:n:write/, { timeout: 10_000 });
  await expect(scene(page)).toHaveAttribute("data-acts", /(walk|pause):n:write/, { timeout: 8000 });
  await setPlan([
    ["write", "done", { retried: 1 }],
    ["check", "running"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /blush:n:write/);
  await expect(scene(page)).toHaveAttribute("data-acts", /rest:n:write/, { timeout: 6000 });
});

/** The canvas's painted pixels, read at the moment a resize is observed (after the scene's own observer). */
const paintedOnResize = (page: Page) =>
  page.evaluate(() => {
    const cv = document.querySelector<HTMLCanvasElement>('[data-testid="panel-blobs"] canvas')!;
    const seen: number[] = [];
    (window as unknown as { __painted: number[] }).__painted = seen;
    new ResizeObserver(() => {
      const d = cv.getContext("2d")!.getImageData(0, 0, cv.width, cv.height).data;
      let n = 0;
      for (let i = 3; i < d.length; i += 4) if (d[i]) n++;
      seen.push(n);
    }).observe(cv.closest(".pn-scroll")!);
  });
const canvasNow = (page: Page) => page.evaluate(() => document.querySelector<HTMLCanvasElement>('[data-testid="panel-blobs"] canvas')!.toDataURL());

test("out of view: the loop stops and nothing is drawn; back in view it starts again", async ({ page }) => {
  await setPlan([["a", "running"], ["b", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  // the panel moved off the window (as a scroll or a slide would): the scene is not in view
  await page.evaluate(() => (document.querySelector<HTMLElement>('[data-testid="details-panel"]')!.style.transform = "translateY(2000px)"));
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
  const a = await canvasNow(page);
  await page.waitForTimeout(1200);
  expect(await canvasNow(page)).toBe(a);
  await page.evaluate(() => (document.querySelector<HTMLElement>('[data-testid="details-panel"]')!.style.transform = ""));
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
});

test("no scene in the maximised panel (the full view); it comes back when the panel is restored", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveCount(1);
  await page.getByTestId("graph-expand").click();
  await expect(page.getByTestId("graph-expand")).toHaveAttribute("aria-pressed", "true");
  await expect(scene(page)).toHaveCount(0);
  await page.getByTestId("graph-expand").click();
  await expect(scene(page)).toHaveAttribute("data-tier", /aura|blobs/);
});

test("a window resize keeps the scene: the same blobs, and the canvas never blank at the moment it resizes", async ({ page }) => {
  await setPlan([["a", "running"], ["b", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-blobs", "2");
  await paintedOnResize(page);
  for (const [w, h] of [
    [1280, 780],
    [1360, 800],
    [1280, 820],
  ]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
  }
  const painted = await page.evaluate(() => (window as unknown as { __painted: number[] }).__painted);
  expect(painted.length).toBeGreaterThan(1);
  for (const n of painted) expect(n, JSON.stringify(painted)).toBeGreaterThan(0);
  await expect(scene(page)).toHaveAttribute("data-blobs", "2");
  await expect(scene(page)).toHaveAttribute("data-acts", /n:a/);
});

test("a stored look from before the switch (no blobs field) means on", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.look", JSON.stringify({ palette: "ocean", bubbles: "soft", text: "small" })));
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-tier", /aura|blobs/);
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("look-blobs")).toHaveAttribute("aria-checked", "true");
});

test("turning the switch off while the scene shows stops it at once, with no reload", async ({ page }) => {
  await setPlan([["a", "running"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  await page.evaluate(() => ((window as unknown as { __loaded: boolean }).__loaded = true));
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  await page.getByTestId("look-blobs").click();
  await expect(page.getByTestId("look-blobs")).toHaveAttribute("aria-checked", "false");
  await expect(scene(page)).toHaveCount(0);
  await page.getByRole("button", { name: "Close settings" }).click();
  await expect(page.locator(`[data-testid="run-graph-box"][data-run="${BLOB_RUN}"]`)).toBeVisible();
  await expect(scene(page)).toHaveCount(0);
  // the same page all along
  expect(await page.evaluate(() => (window as unknown as { __loaded?: boolean }).__loaded)).toBe(true);
});

test("reduced motion turned on while the scene moves: it stands still at once", async ({ page }) => {
  await setPlan([["a", "running"], ["b", "failed"]]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(scene(page)).toHaveAttribute("data-loop", "off");
  await expect(scene(page)).toHaveAttribute("data-acts", /down:n:b/);
  const a = await canvasNow(page);
  await page.waitForTimeout(1000);
  expect(await canvasNow(page)).toBe(a);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(scene(page)).toHaveAttribute("data-loop", "frame");
});

test("lights: one per done node, resting at once on a plan opened half done; one more rises when a node finishes", async ({ page }) => {
  await setPlan([
    ["write", "done"],
    ["check", "done"],
    ["draft", "running"],
  ]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-lights", "2");
  await expect(scene(page).locator(".bl-light")).toHaveCount(2);
  await setPlan([
    ["write", "done"],
    ["check", "done"],
    ["draft", "done"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-lights", "3", { timeout: 6000 });
  // every light rests in the upper room, inside the scene (wait for the newly finished node's LIGHT_RISE to complete)
  await expect
    .poll(
      () =>
        page.evaluate(() => {
          const box = document.querySelector('[data-testid="panel-blobs"]')!.getBoundingClientRect();
          const lights = [...document.querySelectorAll(".bl-light")].map((e) => {
            const r = e.getBoundingClientRect();
            return { top: r.top - box.top, bottom: r.bottom - box.top, left: r.left - box.left, right: r.right - box.left, h: box.height, w: box.width };
          });
          return lights.length === 3 && lights.every((l) => l.top >= -1 && l.bottom <= l.h * 0.75 && l.left >= -1 && l.right <= l.w + 1);
        }),
      { timeout: 6000 },
    )
    .toBe(true);
  // a node that runs again loses its light
  await setPlan([
    ["write", "done"],
    ["check", "running", { retried: 1 }],
    ["draft", "done"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-lights", "2");
  await expect(scene(page).locator(".bl-light")).toHaveCount(2, { timeout: 4000 });
});

test("the plan's end: seen finishing, the blobs gather and hop once together; opened finished, nothing plays", async ({ page }) => {
  await setPlan([
    ["write", "done"],
    ["check", "running"],
  ]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /n:check/);
  await setPlan([
    ["write", "done"],
    ["check", "done"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-ending", /^done:/, { timeout: 6000 });
  await expect(scene(page)).toHaveAttribute("data-acts", /cheer:/, { timeout: 10_000 });
  // the aura swells with the hop, then rests low
  await expect(scene(page)).toHaveAttribute("data-swell", "on", { timeout: 2000 });
  await expect(scene(page)).toHaveAttribute("data-ending", "", { timeout: 6000 });
  await expect(scene(page)).toHaveAttribute("data-swell", "", { timeout: 8000 });
  await expect(scene(page)).toHaveAttribute("data-mood", "rest");
  // the same finished plan opened again: no ending
  await page.reload();
  await page.getByTestId("panel-tab-runs").click();
  await expect(scene(page)).toHaveAttribute("data-lights", "2");
  await page.waitForTimeout(3000);
  await expect(scene(page)).toHaveAttribute("data-ending", "");
  await expect(scene(page)).toHaveAttribute("data-swell", "");
  await expect(scene(page)).not.toHaveAttribute("data-acts", /cheer|gather/);
});

test("the plan's end with a failure: no celebration, the others look at the one that fell", async ({ page }) => {
  await setPlan([
    ["write", "done"],
    ["check", "running"],
    ["draft", "running"],
  ]);
  await openPlans(page);
  await expect(scene(page)).toHaveAttribute("data-acts", /n:check/);
  await setPlan([
    ["write", "done"],
    ["check", "failed"],
    ["draft", "done"],
  ]);
  await reread(page);
  await expect(scene(page)).toHaveAttribute("data-ending", /^failed:/, { timeout: 6000 });
  await expect(scene(page)).toHaveAttribute("data-ending", "failed:look", { timeout: 8000 });
  await expect(scene(page)).not.toHaveAttribute("data-acts", /cheer|gather/);
  // no swell; the aura cools
  await expect(scene(page)).toHaveAttribute("data-mood", "fail");
  await expect(scene(page)).toHaveAttribute("data-swell", "");
  await expect(scene(page).locator(".bl-aura")).toHaveClass(/\bcool\b/);
  await expect(scene(page)).toHaveAttribute("data-ending", "", { timeout: 6000 });
});
