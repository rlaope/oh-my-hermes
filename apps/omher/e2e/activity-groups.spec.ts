// The activity details read as what the bot did (P0-1, P0-2, P1-3): consecutive steps of one tool fold into one row,
// a terminal command's `# comment` is its title with the command one click away, a failed step says why in one line
// and whether the turn went on, and a parallel batch's steps keep their own times. `/steps` is a long working turn.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

test.use({ colorScheme: "dark" });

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
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function send(page: Page, text: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a finished turn folds runs of one tool, names commands by their comment, and says what failed", async ({ page }) => {
  await send(page, "/steps make the capture script");
  const act = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(act.getByTestId("activity-text")).toHaveText(/^1 of 11 steps failed · \d+s$/, { timeout: 10_000 });
  await expect(act.getByTestId("activity-icon")).toHaveText("!");
  // One count pill opens the full name; no individual skill-name chips.
  await expect(act.getByTestId("activity-skill")).toHaveCount(0);
  await expect(act.getByTestId("activity-skills")).toHaveText("Skills 1");
  await act.getByTestId("activity-skills").hover();
  await expect(page.getByTestId("activity-skills-item").locator("code")).toHaveText("/vg-code-reel");
  await page.keyboard.press("Escape");
  await act.getByTestId("activity-toggle").click();

  // three labelled-or-plain commands in a row are one row; three reads of one batch another
  const groups = act.getByTestId("activity-group");
  await expect(groups).toHaveCount(2);
  await expect(groups.nth(0).locator(".k")).toHaveText("Checking the environment");
  await expect(groups.nth(1).locator(".k")).toHaveText("Read files");
  // no shell line on a closed row
  const det = act.getByTestId("activity-details");
  await expect(det).not.toContainText("W=/Users/me");
  await expect(det).not.toContainText("ffmpeg -version");

  // the failed command: its comment as the title, its reason's first line under it, and that the turn went on
  const failed = act.locator("[data-testid=activity-step][data-ok=false]");
  await expect(failed).toHaveCount(1);
  await expect(failed.locator(".k")).toHaveText("Making the new project folder");
  await expect(act.getByTestId("activity-step-why")).toHaveText("cp: /Users/me/work/videos/grid/capture/*.mjs: No such file or directory");
  await expect(act.getByTestId("activity-step-recovery")).toHaveText("↳ Work continued");
  await expect(act.getByTestId("activity-step-error-chip")).toHaveCount(0);
  // a known tool reads in words, not its raw name
  await expect(det.locator("[data-testid=activity-step] .k", { hasText: "Analyzed image" })).toHaveCount(1);
  await expect(det).not.toContainText("vision_analyze");
  await expect(det).not.toContainText("vision analyze");

  // a group opens to its steps, each with its command
  await groups.nth(0).click();
  const inner = act.getByTestId("activity-group-steps");
  await expect(inner.getByTestId("activity-step")).toHaveCount(3);
  await expect(inner.getByTestId("activity-step-raw").first()).toContainText("W=/Users/me/.hermes/environments/7f3a/workspace");
  await groups.nth(0).click();
  await expect(inner).toHaveCount(0);

  // a parallel batch: each read keeps Hermes' own time, not the batch's 0.6 s
  await groups.nth(1).click();
  await expect(act.getByTestId("activity-group-steps").getByTestId("activity-step-time")).toHaveText(["0.2s", "0.3s", "0.1s"]);
  await groups.nth(1).click();

  // Expand commands only. A group remains independently operable with the keyboard.
  const tog = act.getByTestId("activity-raw-toggle");
  await expect(tog).toHaveText("Expand all commands");
  await tog.click();
  // a labelled command shows its command under its label; a plain one in the group shows it in its own row
  await expect(act.getByTestId("activity-step-raw")).toHaveCount(3);
  await expect(act.getByTestId("activity-group-steps")).toHaveCount(1);
  await expect(det).toContainText("ffmpeg -version | head -1");
  await expect(det).toContainText("cp ~/work/videos/grid/capture/*.mjs ./new/");
  await expect(tog).toHaveText("Collapse all commands");
  await expect(act.getByTestId("activity-step-error")).toHaveCount(0);
  await expect(groups.first().locator(".act-chev")).toHaveCSS("transform", /^matrix\([^,]+, 1, -1,/);
  await expect(groups.nth(1).locator(".act-chev")).toHaveCSS("transform", "none");
  await groups.first().press("Space");
  await expect(groups.first()).toHaveAttribute("aria-expanded", "false");
  await expect(tog).toHaveAttribute("aria-pressed", "false");
  await expect(det).not.toContainText("ffmpeg -version");
  await groups.nth(1).press("Enter");
  await failed.press("Enter");
  await act.getByTestId("activity-toggle").click();
  await act.getByTestId("activity-toggle").click();
  await expect(groups.nth(1)).toHaveAttribute("aria-expanded", "true");
  await expect(groups.first()).toHaveAttribute("aria-expanded", "false");
  await tog.click();
  await tog.click();
  await expect(groups.nth(1)).toHaveAttribute("aria-expanded", "true");
  await expect(act.getByTestId("activity-step-error")).toBeVisible();
  await expect(act.getByTestId("activity-step-raw")).toHaveCount(0);
});

test("while it runs, the header, the sidebar row and the running step name the work, not the shell line", async ({ page }) => {
  await send(page, "/steps live");
  const live = page.locator("[data-testid=activity][data-state=live]");
  await expect(live.getByTestId("activity-text")).toHaveText("Trying the capture script", { timeout: 10_000 });
  await expect(live.getByTestId("activity-now")).toHaveCount(0);
  await expect(page.getByTestId("bot-kami").getByTestId("tick-text")).toHaveText("Trying the capture script");
  await expect(page.getByTestId("bot-kami")).not.toContainText("node capture/director2.mjs");
  // One count pill on the live line; no individual skill-name chips.
  await expect(live.getByTestId("activity-skill")).toHaveCount(0);
  await expect(live.getByTestId("activity-skills")).toHaveText("Skills 1");
  // opened, the running step has the breathing dot; the failed one is not "carried on" yet decided by the end
  await live.getByTestId("activity-toggle").click();
  await expect(live.getByTestId("activity-step-now")).toHaveCount(1);
  expect(await live.getByTestId("activity-step-now").evaluate((el) => getComputedStyle(el).animationName)).toBe("act-pulse");
  await mock("mock.emit", { events: [{ event: "turn.end", bot: "kami", outcome: "done" }] });
  await expect(page.locator("[data-testid=activity]").last()).toHaveAttribute("data-state", "done");
});

test("Korean: the summary counts failures and times read in seconds", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  await send(page, "/fail 빌드 확인해 줘");
  const act = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(act.getByTestId("activity-text")).toHaveText(/^단계 실패 2건 · 총 3단계 · .+초( 미만)?$/, { timeout: 10_000 });
  await act.getByTestId("activity-jump-failure").press("Enter");
  await expect(act.getByTestId("activity-step").first()).toBeFocused();
  await expect(act.getByTestId("activity-step-why").last()).toHaveText("출력 없음");
  await expect(act.getByTestId("activity-step-recovery").last()).toHaveText("↳ 이후 단계 없음");
  // under a second: "0.0초"-free, the unit in the language (no hard-coded "s")
  const times = await act.getByTestId("activity-step-time").allTextContents();
  expect(times.every((x) => /^(\d+\.\d초|\d+초)$/.test(x)), JSON.stringify(times)).toBe(true);
});

test("a labelled step keeps keyboard focus when it becomes a group, with only bounded, masked previews", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events: events.map((e) => ({ ...e, bot: "kami" })) });
  await emit(
    { event: "turn.start" },
    { event: "tool.start", name: "terminal", tool_id: "a", detail: "token=sample-private\n" + "x".repeat(180), label: "Checking the build" },
  );
  const activity = page.locator("[data-testid=activity][data-state=live]");
  const title = activity.getByTestId("activity-toggle");
  await expect(title).toContainText("Checking the build");
  await title.press("Enter");
  await activity.getByTestId("activity-step").press("Space");
  const raw = activity.getByTestId("activity-step-raw");
  await expect(raw).toContainText("token=••••");
  expect(await raw.evaluate((el) => Array.from(el.textContent ?? "").length)).toBe(160);
  await expect(raw).toHaveAttribute("title", /…$/);
  expect(await activity.innerHTML()).not.toContain("sample-private");
  await emit(
    { event: "tool.end", name: "terminal", tool_id: "a", ok: true },
    { event: "tool.start", name: "terminal", tool_id: "b", detail: "pnpm test" },
    { event: "tool.end", name: "terminal", tool_id: "b", ok: true },
  );
  const group = activity.getByTestId("activity-group");
  await expect(group).toBeFocused();
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(activity.getByTestId("activity-group-steps")).toContainText("pnpm test");
  await group.press("Enter");
  await expect(group).toHaveAttribute("aria-expanded", "false");
  await emit({ event: "turn.end", outcome: "done" });
  const finished = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(finished.getByTestId("activity-text")).toHaveText("Checking the build");
  await expect(finished.getByTestId("activity-group")).toHaveAttribute("aria-expanded", "false");
});

test("the live trail is bounded, stable on expansion and still under reduced motion", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const events: Record<string, unknown>[] = [{ event: "turn.start" }];
  for (const [i, name] of ["web_search", "read_file", "read_file", "patch"].entries()) {
    events.push({ event: "tool.start", tool_id: String(i), name, detail: "private-argument" },
      { event: "tool.end", tool_id: String(i), name, ok: true });
  }
  events.push({ event: "tool.start", tool_id: "live", name: "terminal", label: "Checking the layout", detail: "pnpm test" });
  await mock("mock.emit", { events: events.map((e) => ({ ...e, bot: "kami" })) });
  const act = page.locator('[data-testid="activity"][data-state="live"]');
  const title = act.getByTestId("activity-toggle");
  await expect(act.getByTestId("activity-recent")).toHaveText(["Read files", "Edit files"]);
  await expect(act).not.toContainText("private-argument");
  await expect(act.locator(".act-scan")).toHaveCSS("animation-name", "act-sweep");
  const faceAligned = () => expect.poll(() => title.evaluate((el) => {
    const face = el.closest(".row-activity")!.querySelector("[data-testid=face-ring]")!.getBoundingClientRect();
    const heading = el.getBoundingClientRect();
    return Math.abs(face.y + face.height / 2 - (heading.y + heading.height / 2));
  })).toBeLessThan(1);
  await faceAligned();
  const cursor = act.getByTestId("activity-glyph").locator(".act-cursor");
  await expect(cursor).toHaveCSS("animation-name", "act-cursor");
  const y = (await title.boundingBox())!.y;
  const gap = await title.evaluate((el) => el.closest(".thread")!.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom);
  expect(gap).toBeGreaterThanOrEqual(64);
  await title.click();
  await expect(act.getByTestId("activity-details")).toContainText("private-argument");
  await expect(act.getByTestId("activity-recent")).toHaveText(["Read files", "Edit files"]);
  await expect.poll(async () => Math.abs((await title.boundingBox())!.y - y)).toBeLessThanOrEqual(2);
  await faceAligned();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(act.locator(".act-scan")).toHaveCSS("animation-name", "none");
  await expect(cursor).toHaveCSS("animation-name", "none");
  await expect(title).toContainText("Checking the layout");
  await title.click();
  await expect(act.getByTestId("activity-recent")).toHaveText(["Read files", "Edit files"]);
  await faceAligned();
});
