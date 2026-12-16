import { expect, test } from "@playwright/test";
import { mock, usePlatform } from "./term-find-helpers";

test("an interim-only final remains passive after settlement", async ({ page }) => {
  await mock("mock.reset");
  const requested: string[] = [];
  await page.route("https://example.invalid/**", (route) => {
    requested.push(route.request().url());
    return route.abort();
  });
  await page.goto("/");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await mock("mock.emit", { events: [
    { event: "turn.start", bot: "kami" },
    { event: "progress", bot: "kami", id: "preview", text: "All done.\n\n![example](https://example.invalid/pixel.png)", already_streamed: false },
    { event: "message", bot: "kami", id: "final", text: "", settles_progress: true },
    { event: "turn.end", bot: "kami", outcome: "done" },
  ] });
  const final = page.getByTestId("bubble-bot").filter({ hasText: "All done." });
  await expect(final).toHaveText("All done.");
  await expect(page.getByTestId("bubble-progress")).toHaveCount(0);
  await expect(final.locator("img[src*='example.invalid']")).toHaveCount(0);
  expect(requested).toEqual([]);
});

test("a long run keeps its log and the next reply on the answer's day", async ({ page }) => {
  await mock("mock.reset");
  const start = Date.now();
  await page.clock.setFixedTime(start);
  await page.goto("/");
  const timeline = page.getByTestId("timeline");
  await expect(timeline.getByTestId("bubble-user").first()).toBeVisible();
  await mock("mock.emit", { events: [
    { event: "turn.start", bot: "kami" },
    { event: "tool.start", bot: "kami", tool_id: "lint", name: "terminal", detail: "pnpm lint" },
  ] });
  await expect(timeline.locator(".row-activity.live-line")).toBeVisible();
  await page.clock.setFixedTime(start + 30 * 60 * 60_000);
  await mock("mock.emit", { events: [
    { event: "tool.end", bot: "kami", tool_id: "lint", name: "terminal", ok: true, ms: 20 },
    { event: "message", bot: "kami", id: "long-result", text: "Lint passed." },
    { event: "turn.end", bot: "kami", outcome: "done" },
    { event: "message", bot: "kami", id: "long-followup", text: "No changes needed." },
  ] });
  const followup = timeline.locator(".day + .row-assistant + .row-activity.after-answer + .row-assistant");
  await expect(followup.getByTestId("bubble-bot")).toHaveText("No changes needed.");
});

for (const inThread of [false, true]) {
  test(`Hermes progress is visible once and stays separate from the ${inThread ? "thread" : "main chat"} reply`, async ({ page }) => {
    await mock("mock.reset");
    await usePlatform(page);
    const bot = "kami";
    if (inThread) await mock("mock.threads", { bot, threads: [{ title: "Progress check" }] });
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("bubble-user").first()).toBeVisible();
    let session: string | null = null;
    if (inThread) {
      await page.getByText("Progress check", { exact: true }).click();
      await expect(page.getByTestId("thread-empty")).toBeVisible();
      session = await page.getByTestId("thread-chat").getAttribute("data-thread");
      expect(session).toBeTruthy();
    }
    const scope = { bot, ...(session ? { session } : {}) };
    const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events: events.map((e) => ({ ...scope, ...e })) });
    const timeline = page.getByTestId("timeline");
    const progress = timeline.getByTestId("bubble-progress");
    const live = timeline.getByTestId("bubble-streaming");
    const delta = { event: "delta", text: "I’m checking the build.\n", segment_id: "progress-build" };
    const seal = { event: "progress", id: "progress-build", text: "I’m checking the build.", already_streamed: true };
    await emit({ event: "turn.start" }, { event: "thinking" }, delta);
    await expect(live).toContainText(seal.text);
    await emit(seal, delta, seal, { event: "progress", id: "progress-tests", text: "I’m running the tests.\n\n![external image](https://example.invalid/pixel.png)", already_streamed: false });
    await expect(progress).toHaveText([seal.text, "I’m running the tests."]);
    await expect(progress.locator("img[src*='example.invalid']")).toHaveCount(0);
    await expect(live).toHaveCount(0);
    await expect(page.getByTestId("stop")).toBeVisible();

    if (inThread) {
      await mock("mock.emit", { events: [
        { bot, event: "turn.start" },
        { bot, event: "progress", id: "other-chat", text: "Main chat only.", already_streamed: false },
      ] });
    }
    await emit(
      { event: "tool.start", tool_id: "test", name: "terminal", detail: "pnpm test" },
      { event: "tool.end", tool_id: "test", name: "terminal", ok: true, ms: 53 },
      { event: "delta", text: "Both tests passed.\n" },
    );
    await expect(live).toHaveText("Both tests passed.");
    await emit({ event: "message", id: "final-progress-test", text: "Both tests passed." }, { event: "turn.end", outcome: "done" });
    await expect(page.getByTestId("stop")).toHaveCount(0);
    await expect(timeline.locator('[data-kind="progress"], [data-kind="assistant"]').filter({ hasText: /checking the build|running the tests|Both tests passed/ }))
      .toHaveText([seal.text, "I’m running the tests.", "Both tests passed."]);
    await expect(timeline.getByTestId("bubble-bot").filter({ hasText: "Both tests passed." })).toHaveCount(1);
    const log = timeline.locator('.row-assistant[data-kind="assistant"] + .row-activity.after-answer');
    await expect(log.getByTestId("activity-text")).toHaveText("Work log");
    await expect(log.getByTestId("activity-toggle")).toHaveAttribute("aria-expanded", "false");
    await expect(timeline.getByText("Main chat only.")).toHaveCount(0);
    await expect(timeline.getByTestId("thinking-text")).toHaveCount(0);
  });
}

test("live activity follows underneath interim progress notes with muted left-bar styling and one avatar per turn", async ({ page }) => {
  await mock("mock.reset");
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  const timeline = page.getByTestId("timeline");
  const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events: events.map((e) => ({ bot: "kami", ...e })) });

  await emit(
    { event: "turn.start" },
    { event: "tool.start", tool_id: "t-prog", name: "terminal", detail: "pnpm test", label: "Checking the build" },
    { event: "progress", id: "prog-1", text: "Rechecking the four crops first.", already_streamed: false },
    { event: "progress", id: "prog-2", text: "Next, preparing the dag-ulw plan.", already_streamed: false },
  );

  const progRows = timeline.getByTestId("bubble-progress");
  const liveAct = timeline.locator('[data-testid="activity"][data-state="live"]');
  await expect(progRows).toHaveCount(2);
  await expect(liveAct).toBeVisible();

  // Live activity row sits directly below the latest interim progress note
  const [p2Box, actBox] = await Promise.all([progRows.nth(1).boundingBox(), liveAct.boundingBox()]);
  expect(actBox!.y).toBeGreaterThan(p2Box!.y);

  // Interim progress notes render without a bubble fill and with a left vertical accent border
  const progStyle = await progRows.first().locator(".b").evaluate((el) => {
    const cs = getComputedStyle(el);
    return { bg: cs.backgroundColor, blw: parseFloat(cs.borderLeftWidth) };
  });
  expect(progStyle.bg).toBe("rgba(0, 0, 0, 0)");
  expect(progStyle.blw).toBeGreaterThanOrEqual(2);

  // Only one visible avatar in the live turn (the ringed face on the live activity row, none on interim progress notes)
  await expect(progRows.nth(0).locator(".msg-face.blank")).toHaveCount(1);
  await expect(progRows.nth(1).locator(".msg-face.blank")).toHaveCount(1);
  await expect(timeline.locator(".row-activity.live-line [data-testid=face-ring]")).toHaveCount(1);

  // A keyboard reader can leave both disclosures open as the same keyed log moves below the answer.
  await liveAct.getByTestId("activity-toggle").press("Enter");
  await liveAct.getByTestId("activity-step").press("Space");
  await expect(liveAct.getByTestId("activity-step-raw")).toHaveText("pnpm test");
  await emit(
    { event: "tool.end", tool_id: "t-prog", name: "terminal", ok: true, ms: 40 },
    { event: "message", id: "prog-final", text: "Crops fixed and plan ready." },
  );
  await expect(timeline.locator(".row-activity + .row-assistant")).toContainText("Crops fixed and plan ready.");
  await emit({ event: "turn.end", outcome: "done" });
  await expect(timeline.getByTestId("bubble-bot").last()).toHaveText("Crops fixed and plan ready.");
  await expect(timeline.getByTestId("bubble-bot").last().locator(".msg-face:not(.blank)")).toHaveCount(1);
  const log = timeline.locator('.row-assistant[data-kind="assistant"] + .row-activity.after-answer');
  await expect(log.getByTestId("activity-toggle")).toHaveAttribute("aria-expanded", "true");
  await expect(log.getByTestId("activity-step")).toBeFocused();
  await expect(log.getByTestId("activity-step-raw")).toHaveText("pnpm test");
});
