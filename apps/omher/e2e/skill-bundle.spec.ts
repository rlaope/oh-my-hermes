import { expect, test, type Page } from "@playwright/test";
const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((resolve, reject) => { ws.onopen = () => resolve(); ws.onerror = () => reject(new Error("mock websocket")); });
  const response = await new Promise<any>((resolve) => {
    ws.onmessage = (m) => { const v = JSON.parse(String(m.data)); if (v.id === "skills-test") resolve(v); };
    ws.send(JSON.stringify({ id: "skills-test", op, ...params }));
  });
  ws.close();
  expect(response.ok, JSON.stringify(response)).toBe(true);
  return response.result;
}
const emit = (events: Record<string, unknown>[]) => mock("mock.emit", { events: events.map((e) => ({ bot: "kami", ...e })) });
const lists = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "skills.list");
const NAMES = ["oh-my-hermes-contribution", "omh-frontend", "omh-visual-qa"];
const DESC = ["Follow the actual contribution rules.", "Build and refine the UI.", "Review rendered screens, <b>not HTML</b>."];
async function scene(page: Page, names = NAMES) {
  await mock("mock.skills", { add: names.map((name, i) => ({ name, description: DESC[i % 3] })) });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await emit([{ event: "turn.start" }, ...names.flatMap((name, i) => [
    { event: "tool.start", tool_id: `s${i}`, name: "skill_view", detail: name },
    { event: "skill", name },
    { event: "tool.end", tool_id: `s${i}`, name: "skill_view", ok: true, ms: 10 },
  ]), { event: "tool.start", tool_id: "run", name: "terminal", detail: "pnpm test", label: "Checking tests" }]);
  const act = page.locator("[data-testid=activity][data-state=live]");
  await expect(act.getByTestId("activity-text")).toHaveText("Checking tests");
  await expect(act.getByTestId("activity-toggle")).not.toContainText("pnpm test");
  await page.getByTestId("timeline").evaluate((el) => { el.scrollTop = el.scrollHeight; });
  // Let the chat's initial stick-to-bottom / font layout settle before starting pointer-transfer assertions.
  await page.waitForTimeout(200);
  return act;
}
async function withinViewport(page: Page) {
  const pop = page.getByRole("dialog", { name: "Skills used in this task" });
  await expect(pop).toBeVisible();
  const b = (await pop.boundingBox())!;
  const v = page.viewportSize()!;
  expect(b.x).toBeGreaterThanOrEqual(7);
  expect(b.y).toBeGreaterThanOrEqual(7);
  expect(b.x + b.width).toBeLessThanOrEqual(v.width - 7);
  expect(b.y + b.height).toBeLessThanOrEqual(v.height - 7);
  expect(b.height).toBeLessThanOrEqual(321);
}
test.beforeEach(async () => { await mock("mock.reset"); });

test("one count, lazy real descriptions, hover transfer, cache, finished line and readable skill groups", async ({ page }) => {
  const act = await scene(page);
  const pill = act.getByTestId("activity-skills");
  await expect(pill).toHaveText("Skills 3");
  await expect(act.getByTestId("activity-toggle")).toHaveText(/^Checking tests\d+s$/);
  await expect(act.locator("button button")).toHaveCount(0);
  await expect(page.locator(".row-activity.live-line .ui-ring")).toHaveCount(1);
  await expect(act.locator(".ui-spin")).toHaveCount(0);
  expect(await lists()).toHaveLength(0);
  await pill.hover();
  await expect(page.getByTestId("activity-skills-item").locator("code")).toHaveText(NAMES.map((n) => `/${n}`));
  await expect(page.getByTestId("activity-skills-item").locator("span")).toHaveText(DESC);
  await expect(page.getByTestId("activity-skills-list").locator("b")).toHaveCount(0);
  await page.getByTestId("activity-skills-list").hover();
  await page.waitForTimeout(180);
  await expect(pill).toHaveAttribute("aria-expanded", "true");
  expect(await lists()).toHaveLength(1);
  expect((await lists())[0].params).toEqual({ bot: "kami" });
  await page.mouse.move(5, 5);
  await expect(pill).toHaveAttribute("aria-expanded", "false");
  await pill.hover();
  await expect(page.getByTestId("activity-skills-list")).toBeVisible();
  expect(await lists()).toHaveLength(1);
  await page.keyboard.press("Escape");
  await expect(pill).toBeFocused();
  await expect(page.getByTestId("activity-skills-list")).toHaveCount(0);
  await emit([{ event: "tool.end", tool_id: "run", name: "terminal", ok: true }, { event: "turn.end", outcome: "done" }]);
  const done = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(done.getByTestId("activity-skills")).toHaveText("Skills 3");
  await done.getByTestId("activity-toggle").click();
  await expect(done.getByTestId("activity-group")).toHaveAttribute("aria-expanded", "true");
  await expect(done.getByTestId("activity-group-steps").locator("code")).toHaveText(NAMES);
  await done.getByTestId("activity-group").press("Space");
  await expect(done.getByTestId("activity-group")).toHaveAttribute("aria-expanded", "false");
  await expect(done.getByTestId("activity-group-steps")).toHaveCount(0);
  await done.getByTestId("activity-group").press("Enter");
  await expect(done.getByTestId("activity-group-steps").locator("code")).toHaveText(NAMES);
  await done.getByTestId("activity-skills").click();
  await expect(page.getByTestId("activity-skills-list")).toBeVisible();
  expect(await lists()).toHaveLength(1);
});

test("zero skills have no pill or reserved wrapper", async ({ page }) => {
  const act = await scene(page, []);
  await expect(act.getByTestId("activity-skills")).toHaveCount(0);
  await expect(act.locator(".act-skills")).toHaveCount(0);
  expect(await lists()).toHaveLength(0);
});

test("keyboard focus opens, Tab reaches the scroll list, Escape restores, click toggles and outside closes", async ({ page }) => {
  const act = await scene(page, ["oh-my-hermes-contribution"]);
  const pill = act.getByTestId("activity-skills");
  await act.getByTestId("activity-toggle").focus();
  await page.keyboard.press("Tab");
  await expect(pill).toBeFocused();
  await expect(page.getByTestId("activity-skills-list")).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("activity-skills-list")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(pill).toBeFocused();
  await expect(page.getByTestId("activity-skills-list")).toHaveCount(0);
  await expect(act).toHaveAttribute("data-state", "live");
  expect((await mock("mock.calls")).calls.filter((call: any) => call.op === "chat.stop")).toHaveLength(0);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("activity-skills-list")).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("activity-skills-list")).toHaveCount(0);
  await pill.click();
  await page.mouse.click(5, 5);
  await expect(page.getByTestId("activity-skills-list")).toHaveCount(0);
});

for (const width of [1440, 1024, 768, 375]) {
  test(`long CJK names and 14 skills wrap and scroll inside ${width}px viewport`, async ({ page }) => {
    await page.setViewportSize({ width, height: 820 });
    const names = Array.from({ length: 14 }, (_, i) => `skill-${i}-` + "전체이름-日本語-中文-very-long-name-".repeat(4));
    const act = await scene(page, names);
    // Desktop compact diagnostic, not a mobile layout: hide the existing sidebar at 375px.
    if (width === 375) {
      await page.keyboard.press(process.platform === "darwin" ? "Meta+b" : "Control+Shift+b");
      await expect(page.locator(".window")).toHaveAttribute("data-sidebar-hidden", "true");
    }
    const pill = act.getByTestId("activity-skills");
    await expect(pill).toHaveText("Skills 14");
    // Sidebar collapse animates the grid: wait for the actual control to arrive inside the viewport, not just
    // for the state attribute that starts the transition. Keep the pixel boundary assertion.
    await expect.poll(async () => {
      const b = (await pill.boundingBox())!;
      return b.x + b.width;
    }).toBeLessThanOrEqual(width);
    await pill.hover();
    await expect(page.getByTestId("activity-skills-item").locator("code")).toHaveText(names.map((n) => `/${n}`));
    await withinViewport(page);
    const dimensions = await page.getByRole("dialog", { name: "Skills used in this task" }).evaluate((e) => ({ w: e.clientWidth, sw: e.scrollWidth, h: e.clientHeight, sh: e.scrollHeight }));
    expect(dimensions.sw).toBeLessThanOrEqual(dimensions.w + 1);
    expect(dimensions.sh).toBeGreaterThan(dimensions.h);
    await page.getByTestId("activity-skills-list").hover();
    await page.mouse.wheel(0, 1200);
    await expect(page.getByTestId("activity-skills-item").last()).toBeAttached();
    await withinViewport(page);
  });
}

test("missing catalogue and failed read preserve names without placeholder, and do not retry", async ({ page }) => {
  let reads = 0;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((message) => {
      const v = JSON.parse(String(message));
      if (v.op === "skills.list") {
        reads++;
        ws.send(JSON.stringify({ id: v.id, ok: false, error: { code: "unavailable", message: "read failed" } }));
      }
      else server.send(message);
    });
  });
  const act = await scene(page, ["unknown-full-name"]);
  await act.getByTestId("activity-skills").hover();
  await expect(page.getByTestId("activity-skills-item").locator("code")).toHaveText("/unknown-full-name");
  await expect(page.getByTestId("activity-skills-item").locator("span")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await act.getByTestId("activity-skills").click();
  await expect(page.getByTestId("activity-skills-list")).toBeVisible();
  expect(reads).toBe(1);
});

test("touch opens the same list and reduced motion stays still", async ({ page, browser }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const act = await scene(page);
  await act.getByTestId("activity-skills").dispatchEvent("pointerdown", { pointerType: "touch" });
  await act.getByTestId("activity-skills").click();
  const dialog = page.getByRole("dialog", { name: "Skills used in this task" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveCSS("animation-name", "none");
  await expect(act.getByTestId("activity-skills")).toHaveCSS("animation-name", "none");
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 1024, height: 820 }, baseURL: new URL(page.url()).origin, storageState: await page.context().storageState() });
  const touch = await context.newPage();
  try {
    await mock("mock.reset");
    const row = await scene(touch, ["plan"]);
    await row.getByTestId("activity-skills").tap();
    await expect(touch.getByTestId("activity-skills-list")).toBeVisible();
    await touch.locator("body").tap({ position: { x: 5, y: 5 } });
    await expect(touch.getByTestId("activity-skills-list")).toHaveCount(0);
  } finally { await context.close(); }
});

test("timeline top and bottom placement stays unclipped, scroll list accepts keyboard navigation", async ({ page }) => {
  // Leave enough room to scroll even on systems where every name fits on one line.
  const names = Array.from({ length: 30 }, (_, i) => `skill-${i}-` + "full-name-日本語-".repeat(8));
  const act = await scene(page, names);
  const pill = act.getByTestId("activity-skills");
  const pop = page.getByRole("dialog", { name: "Skills used in this task" });
  await pill.click();
  await withinViewport(page);
  const bottom = (await pill.boundingBox())!;
  await expect.poll(() => pop.evaluate((el) => el.getBoundingClientRect().bottom)).toBeLessThanOrEqual(bottom.y);
  await page.keyboard.press("Escape");
  await page.mouse.move(5, 5);
  await expect(pop).toBeHidden();
  const toggle = act.getByTestId("activity-toggle");
  await toggle.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(act.getByTestId("activity-group-steps").locator("code")).toHaveText(names);
  // Establish the trigger's position in the real timeline before testing which way the dialog opens.
  await pill.evaluate((el) => {
    const timeline = el.closest("[data-testid=timeline]")!;
    timeline.scrollTop += el.getBoundingClientRect().top - timeline.getBoundingClientRect().top - 25;
  });
  await expect.poll(() => pill.evaluate((el) => {
    const timeline = el.closest("[data-testid=timeline]")!;
    return Math.abs(el.getBoundingClientRect().top - timeline.getBoundingClientRect().top - 25);
  })).toBeLessThanOrEqual(2);
  await pill.focus();
  await pill.hover();
  await withinViewport(page);
  const top = (await pill.boundingBox())!;
  await expect.poll(() => pop.evaluate((el) => el.getBoundingClientRect().top)).toBeGreaterThanOrEqual(top.y + top.height);
  await expect(pill).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("activity-skills-list")).toBeFocused();
  // Focus itself can scroll the oversized content into view. Reset first so End must actually navigate the list.
  await pop.evaluate((el) => { el.scrollTop = 0; });
  await expect.poll(() => pop.evaluate((el) => el.scrollTop)).toBe(0);
  const timelineTop = await page.getByTestId("timeline").evaluate((el) => el.scrollTop);
  await page.keyboard.press("End");
  // Chromium scrolls smoothly on Linux and drops a Home pressed while End is still moving: wait for the very end.
  await expect.poll(() => pop.evaluate((el) => el.scrollTop > 0 && el.scrollHeight - el.clientHeight - el.scrollTop <= 1)).toBe(true);
  expect(await page.getByTestId("timeline").evaluate((el) => el.scrollTop)).toBeCloseTo(timelineTop, 0);
  await page.keyboard.press("Home");
  await expect.poll(() => pop.evaluate((el) => el.scrollTop)).toBe(0);
  expect(await page.getByTestId("timeline").evaluate((el) => el.scrollTop)).toBeCloseTo(timelineTop, 0);
  await page.keyboard.press("Escape");
  await expect(pill).toBeFocused();
});

test("single and nonconsecutive skill steps keep their full long names in expanded details", async ({ page }) => {
  const names = ["single-skill-" + "이름-日本語-full-name-".repeat(18)];
  const act = await scene(page, names);
  // An intervening command keeps the next skill out of a consecutive group.
  await emit([
    { event: "tool.end", tool_id: "run", name: "terminal", ok: true, ms: 10 },
    { event: "tool.start", tool_id: "isolated", name: "skill_use", detail: names[0] },
    { event: "tool.end", tool_id: "isolated", name: "skill_use", ok: true, ms: 10 },
  ]);
  await act.getByTestId("activity-toggle").click();
  const rows = act.getByTestId("activity-step").filter({ hasText: names[0] });
  await expect(rows).toHaveCount(2);
  for (const row of await rows.all()) {
    const name = row.locator(".v");
    await expect(name).toHaveText(names[0]);
    const layout = await name.evaluate((el) => ({
      whiteSpace: getComputedStyle(el).whiteSpace,
      width: el.clientWidth, contentWidth: el.scrollWidth,
    }));
    expect(layout.whiteSpace).not.toBe("nowrap");
    expect(layout.contentWidth).toBeLessThanOrEqual(layout.width + 1);
  }
});

for (const [lang, count, title] of [["ko", "스킬 3", "이번 작업에 사용한 스킬"], ["ja", "スキル 3", "この作業で使用したスキル"], ["zh", "技能 3", "本次任务使用的技能"]]) {
  test(`${lang} count and task-used title are translated`, async ({ page }) => {
    await page.addInitScript((lang) => localStorage.setItem("omher.lang", lang), lang);
    // scene's English headline assertion is deliberately separate from the translated skill controls.
    await mock("mock.skills", { add: NAMES.map((name, i) => ({ name, description: DESC[i] })) });
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toBeVisible();
    await emit([{ event: "turn.start" }, ...NAMES.map((name) => ({ event: "skill", name }))]);
    await expect(page.getByTestId("activity-skills")).toHaveText(count);
    await page.getByTestId("activity-skills").focus();
    await expect(page.getByRole("dialog", { name: title })).toBeVisible();
  });
}
