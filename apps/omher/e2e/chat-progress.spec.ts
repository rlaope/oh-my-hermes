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
    await emit({ event: "delta", text: "Both tests passed.\n" });
    await expect(live).toHaveText("Both tests passed.");
    await emit({ event: "message", id: "final-progress-test", text: "Both tests passed." }, { event: "turn.end", outcome: "done" });
    await expect(page.getByTestId("stop")).toHaveCount(0);
    await expect(timeline.locator('[data-kind="progress"], [data-kind="assistant"]').filter({ hasText: /checking the build|running the tests|Both tests passed/ }))
      .toHaveText([seal.text, "I’m running the tests.", "Both tests passed."]);
    await expect(timeline.getByTestId("bubble-bot").filter({ hasText: "Both tests passed." })).toHaveCount(1);
    await expect(timeline.getByText("Main chat only.")).toHaveCount(0);
    await expect(timeline.getByTestId("thinking-text")).toHaveCount(0);
  });
}
