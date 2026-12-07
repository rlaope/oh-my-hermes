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
  await expect(act.getByTestId("activity-text")).toHaveText(/^Worked for \d+s · 1 of 11 steps failed$/, { timeout: 10_000 });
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
  await expect(groups.nth(0).locator(".k")).toHaveText("Checking the environment — 3 commands");
  await expect(groups.nth(1).locator(".k")).toHaveText("Read 3 files");
  // no shell line on a closed row
  const det = act.getByTestId("activity-details");
  await expect(det).not.toContainText("W=/Users/me");
  await expect(det).not.toContainText("ffmpeg -version");

  // the failed command: its comment as the title, its reason's first line under it, and that the turn went on
  const failed = act.locator("[data-testid=activity-step][data-ok=false]");
  await expect(failed).toHaveCount(1);
  await expect(failed.locator(".k")).toHaveText("Making the new project folder");
  await expect(act.getByTestId("activity-step-why")).toHaveText("cp: /Users/me/work/videos/grid/capture/*.mjs: No such file or directory");
  await expect(act.getByTestId("activity-step-recovery")).toHaveText("↳ carried on in the next step");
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

  // "Show 5 raw commands": every folded or labelled command at once
  const tog = act.getByTestId("activity-raw-toggle");
  await expect(tog).toHaveText("Show 5 raw commands ›");
  await tog.click();
  // a labelled command shows its command under its label; a plain one in the group shows it in its own row
  await expect(act.getByTestId("activity-step-raw")).toHaveCount(3);
  await expect(act.getByTestId("activity-group-steps")).toHaveCount(2);
  await expect(det).toContainText("ffmpeg -version | head -1");
  await expect(det).toContainText("cp ~/work/videos/grid/capture/*.mjs ./new/");
  await expect(tog).toHaveText("Hide raw commands");
});

test("while it runs, the header, the sidebar row and the running step name the work, not the shell line", async ({ page }) => {
  await send(page, "/steps live");
  const live = page.locator("[data-testid=activity][data-state=live]");
  await expect(live.getByTestId("activity-now-text")).toHaveText("Trying the capture script", { timeout: 10_000 });
  await expect(live.getByTestId("activity-text")).toHaveText("Working");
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
  await expect(act.getByTestId("activity-text")).toHaveText(/^.+ 동안 작업 · 3단계 중 2단계 실패$/, { timeout: 10_000 });
  await act.getByTestId("activity-toggle").click();
  await expect(act.getByTestId("activity-step-why").last()).toHaveText("출력 없음");
  await expect(act.getByTestId("activity-step-recovery").last()).toHaveText("↳ 회복되지 않은 채 끝남");
  // under a second: "0.0초"-free, the unit in the language (no hard-coded "s")
  const times = await act.getByTestId("activity-step-time").allTextContents();
  expect(times.every((x) => /^(\d+\.\d초|\d+초)$/.test(x)), JSON.stringify(times)).toBe(true);
});
