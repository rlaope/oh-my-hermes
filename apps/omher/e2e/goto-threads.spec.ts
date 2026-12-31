// The Goto picker names a thread the way the rest of the app does: by its title, bot and folder, never by its chat key.
import { expect, test, type Page } from "@playwright/test";
import { mockPort, mockReply, mockResetHook } from "./bridge-client";

const mock = mockReply(mockPort(), "g2", "checked-result");
test.beforeEach(mockResetHook(mock));

const TITLE = "결제 모듈 점검";
const rows = (page: Page) => page.getByTestId("goto-row");

const ask = (bot: string, request_id: string, session?: string) => [
  { event: "turn.start", bot, session },
  { event: "approval.request", bot, session, request_id, title: "Review input", command: "demo", choices: ["once", "deny"] },
];

/** Kami's titled and untitled threads, the titled one opened and then left for the main chat; answers their ids. */
async function seed(page: Page, cwd = "/work/pay", noTitle = "") {
  await mock("mock.manual", { bot: "kami" });
  const { threads } = await mock("mock.threads", {
    bot: "kami",
    threads: [{ title: TITLE, cwd, ago: 60, messages: [["user", "UI test only"]] }, { title: noTitle, cwd: "/work/other", ago: 90 }],
  });
  await page.goto("/");
  for (const thread of threads) {
    await page.getByTestId(`thread-row-${thread}`).click();
    await expect(page.getByTestId("thread-chat")).toBeVisible();
  }
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("thread-chat")).toHaveCount(0);
  return threads as [string, string];
}

async function openGoto(page: Page, query = "") {
  await page.mouse.move(2, 2);
  const mac = await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform));
  await page.keyboard.press(mac ? "Meta+p" : "Control+Shift+P");
  await expect(page.getByTestId("goto-input")).toBeFocused();
  if (query) await page.getByTestId("goto-input").fill(query);
}

test("a recent thread is found by title, folder and id, and Enter opens that thread", async ({ page }) => {
  const [thread, untitled] = await seed(page);
  await openGoto(page);
  for (const query of [TITLE, TITLE.normalize("NFD"), "/work/pay", thread]) {
    await page.getByTestId("goto-input").fill(query);
    await expect(rows(page), query).toHaveCount(1);
    await expect(rows(page).locator(".goto-title")).toHaveText(TITLE);
    await expect(rows(page).locator(".goto-sub")).toHaveText("Kami · /work/pay");
  }
  await page.getByTestId("goto-input").fill(untitled);
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).locator(".goto-sub")).toHaveText("Kami · /work/other");
  await expect(rows(page).locator(".goto-title")).not.toContainText(untitled);

  await page.getByTestId("goto-input").fill(TITLE);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(page.getByTestId("thread-chat")).toContainText("UI test only");
});

test("an approval of a thread reads as its title, bot and folder; a main chat's as its bot", async ({ page }) => {
  const [thread] = await seed(page);
  await mock("mock.emit", { events: [...ask("kami", "in-thread", thread), ...ask("friren", "in-main")] });
  await openGoto(page);
  const inThread = page.locator(`[data-goto-id^="needs:ask:fold:kami:${thread}:"]`);
  await expect(inThread.locator(".goto-title")).toHaveText(TITLE);
  await expect(inThread.locator(".goto-sub")).toHaveText("Kami · /work/pay");
  await expect(page.locator('[data-goto-id^="needs:ask:friren:"] .goto-title')).toHaveText("Friren");
  await expect(page.getByTestId("goto-list")).not.toContainText("fold:");

  await page.getByTestId("goto-input").fill(thread);
  await expect(inThread).toBeVisible();
  await inThread.click();
  await expect(page.getByTestId("thread-chat")).toContainText("UI test only");
});

test("a home thread's approval and recent row are both found by its full and its ~ path", async ({ page }) => {
  const [thread] = await seed(page, "/home/you/pay");
  await mock("mock.emit", { events: ask("kami", "in-thread", thread) });
  await openGoto(page);
  for (const query of ["/home/you/pay", "~/pay", TITLE, thread]) {
    await page.getByTestId("goto-input").fill(query);
    await expect(rows(page), query).toHaveCount(2);
    await expect(rows(page).nth(0), query).toHaveAttribute("data-goto-id", new RegExp(`^needs:ask:fold:kami:${thread}:`));
    await expect(rows(page).nth(1), query).toHaveAttribute("data-goto-id", `recent:bot:kami:${thread}`);
    await expect(rows(page).locator(".goto-sub"), query).toHaveText(["Kami · ~/pay", "Kami · ~/pay"]);
  }

  await page.getByTestId("goto-input").fill("/home/you/pay");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(page.getByTestId("thread-chat")).toContainText("UI test only");
});

for (const [name, title, lang, shown] of [["an empty", "", "en", "New thread"], ["a blank", " \t ", "ko", "새 스레드"]]) {
  test(`${name} thread title reads as untitled in the UI's language (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
    const [, untitled] = await seed(page, "/work/pay", title);
    await mock("mock.emit", { events: ask("kami", "in-untitled", untitled) });
    await openGoto(page, "/work/other");
    await expect(rows(page)).toHaveCount(2);
    await expect(rows(page).locator(".goto-title")).toHaveText([shown, shown]);
  });
}
