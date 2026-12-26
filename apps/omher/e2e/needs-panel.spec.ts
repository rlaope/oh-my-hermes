// Right panel › Needs you: a bot's clarify questions answered with one click. The panel and the chat card share one
// answer state (answering in one folds both, both at once sends once), several questions step one line at a time
// and fold to "✓ question → answer" with Change, a withdrawn ask leaves the panel, and an open panel turns to this
// view on a new question while a closed one stays closed. Screenshots go to OMHER_SHOTS_DIR (else e2e/__shots__,
// git-ignored).
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS_DIR || join(dirname(fileURLToPath(import.meta.url)), "__shots__");
const CONTEXT = "Staging matches production since Friday.\nThe migration is reversible there.";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "np1") res(msg);
    };
    ws.send(JSON.stringify({ id: "np1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

const responds = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.respond");

async function open(page: Page, theme: "dark" | "light" = "dark") {
  await page.emulateMedia({ colorScheme: theme });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

async function openPanel(page: Page) {
  if (!/\bpanel-open\b/.test((await page.getByTestId("window").getAttribute("class")) ?? "")) await page.getByTestId("places").click();
  await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
  await dockPanel(page);
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("one question: the open panel turns to Needs you, option 1 is Recommended, a click answers and the chat card folds", async ({ page }) => {
  await open(page);
  await openPanel(page);
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-tab", "details");
  // no question yet: no Needs you tab
  await expect(page.getByTestId("panel-tab-needs")).toHaveCount(0);
  await mock("mock.ask", { bot: "kami", kind: "clarify", context: CONTEXT });
  // a new question turns the open panel to Needs you
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-tab", "needs");
  const card = page.getByTestId("needs-card");
  await expect(card).toHaveCount(1);
  await expect(card.getByTestId("needs-context")).toHaveText(CONTEXT);
  await expect(card.getByTestId("needs-question")).toHaveText("Which environment should I deploy to?");
  await expect(card.locator(".nd-name")).toHaveText("Kami");
  const rows = card.locator(".iv-chip:not(.iv-more)");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0).locator(".iv-badge")).toHaveText("Recommended");
  await expect(rows.nth(1).locator(".iv-badge")).toHaveCount(0);
  // the question is a bold line
  expect(Number(await card.getByTestId("needs-question").evaluate((e) => getComputedStyle(e).fontWeight))).toBeGreaterThanOrEqual(700);
  // the chat card is the same ask, still open
  const tl = page.getByTestId("timeline");
  await expect(tl.getByTestId("card-clarify")).toBeVisible();
  await card.getByTestId("needs-question").click();
  await page.screenshot({ path: join(SHOTS, "needs-panel-one-dark.png"), animations: "disabled" });

  // 1 on the focused card answers with the first row
  await card.focus();
  await page.keyboard.press("1");
  await expect(tl.getByTestId("card-line")).toHaveText("✓Which environment should I deploy to?→staging");
  await expect(tl.getByTestId("card-clarify")).toHaveCount(0);
  // the panel keeps it, folded to the same line as the chat card
  await expect(page.getByTestId("needs-card")).toHaveCount(0);
  await expect(page.getByTestId("needs-panel-empty")).toHaveCount(0);
  const folded = page.getByTestId("needs-answered");
  await expect(folded).toHaveCount(1);
  await expect(folded.getByTestId("needs-answered-line")).toHaveText(["✓Which environment should I deploy to? → staging"]);
  expect((await responds()).map((c: any) => c.params)).toEqual([{ bot: "kami", request_id: expect.stringMatching(/^clarify-/), answer: "staging" }]);
  // a click on the panel's fold takes the focus to the chat's folded card
  await folded.click();
  await expect(tl.getByTestId("card-line")).toBeFocused();
  // the folded line opens the full card on a click
  await tl.getByTestId("card-line").click();
  await expect(tl.getByTestId("card-answered")).toBeVisible();
  await expect(tl.getByTestId("card-answered").locator(".iv-chip.on")).toContainText("staging");
  await page.screenshot({ path: join(SHOTS, "needs-chat-folded-dark.png"), animations: "disabled" });
});

test("answering in the chat card folds the panel copy; clicks in both places send once", async ({ page }) => {
  await open(page);
  await openPanel(page);
  await mock("mock.ask", { bot: "kami", kind: "clarify" });
  await expect(page.getByTestId("needs-card")).toHaveCount(1);
  const tl = page.getByTestId("timeline");
  // the chat card, the panel and the chat card again, in one tick (before any reply): one clarify.respond
  await expect(tl.getByTestId("card-clarify")).toBeVisible();
  await page.evaluate(() => {
    const row = (sel: string) =>
      [...document.querySelectorAll<HTMLButtonElement>(`${sel} .iv-chip`)].find((b) => b.textContent?.includes("production"))!;
    const chat = row('[data-testid="timeline"] [data-testid="card-clarify"]');
    const panel = row('[data-testid="needs-card"]');
    chat.click();
    panel.click();
    chat.click();
    panel.click();
  });
  await expect(tl.getByTestId("card-line")).toHaveText("✓Which environment should I deploy to?→production");
  await expect(page.getByTestId("needs-card")).toHaveCount(0);
  await expect(page.getByTestId("needs-answered").getByTestId("needs-answered-line")).toHaveText(["✓Which environment should I deploy to? → production"]);
  expect(await responds()).toHaveLength(1);
});

test("a question that asks for a secret says in the panel too that this is not the place for it", async ({ page }) => {
  const said = page.getByTestId("needs-card").getByTestId("ask-secret");
  for (const [question, times] of [["Which environment should I deploy to?", 0], ["What is the API key?", 1]] as const) {
    await mock("mock.reset");
    await open(page);
    await openPanel(page);
    await mock("mock.ask", { bot: "kami", kind: "clarify", question });
    await expect(page.getByTestId("needs-question")).toHaveText(question);
    await expect(said).toHaveCount(times);
  }
  await expect(said).toHaveText("Do not type a password or code here: the answer goes into the chat. Ask the bot to use a secure card.");
});

test("three questions step one line at a time; Change reopens one; the last answer sends all at once", async ({ page }) => {
  await open(page);
  await openPanel(page);
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  const card = page.getByTestId("needs-card");
  await expect(card).toHaveCount(1);
  // one open line, the others not reached yet
  await expect(card.getByTestId("needs-open")).toHaveCount(1);
  await expect(card.getByTestId("needs-question")).toHaveText("Who is the release note for?");
  await expect(card.getByTestId("needs-later")).toHaveCount(2);
  await expect(card.locator(".iv-chip").first().locator(".iv-badge")).toHaveText("Recommended");
  await card.getByRole("button", { name: /^1 Both|Both/ }).click();
  // q1 folds; q2 (pick any) is open
  await expect(card.getByTestId("needs-done")).toHaveText(/✓Who is the release note for\? → Both/);
  await expect(card.getByTestId("needs-question")).toHaveText("Which sections should it have?");
  await card.getByRole("checkbox", { name: /Highlights/ }).click();
  await card.getByRole("checkbox", { name: /Fixes/ }).click();
  await card.getByTestId("needs-next").click();
  await expect(card.getByTestId("needs-done")).toHaveCount(2);
  await expect(card.getByTestId("needs-done").nth(1)).toContainText("Which sections should it have? → Highlights, Fixes");
  // the chat card shows the same picks (one state)
  const iv = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(iv.getByRole("radio", { name: "Both" })).toHaveAttribute("aria-checked", "true");
  await expect(iv.getByRole("checkbox", { name: "Fixes" })).toHaveAttribute("aria-checked", "true");
  // Change on q1 reopens it, with Both still picked; picking Users folds it again
  await card.getByTestId("needs-change").first().click();
  await expect(card.getByTestId("needs-question")).toHaveText("Who is the release note for?");
  // the panel and the chat card count alike: a reopened line keeps its pick
  await expect(card.getByTestId("needs-count")).toHaveText("2 of 3 answered · 1 will be skipped");
  await expect(iv.getByTestId("iv-count")).toHaveText("2 of 3 answered · 1 will be skipped");
  await expect(card.locator('.iv-chip[aria-pressed="true"]')).toHaveText(/Both/);
  await expect(card.locator(".iv-box.one")).toHaveCount(1); // only the pick is marked: a press on a row answers at once
  await card.getByTestId("needs-question").click();
  await page.screenshot({ path: join(SHOTS, "needs-panel-steps-dark.png"), animations: "disabled" });
  await page.emulateMedia({ colorScheme: "light" });
  await page.screenshot({ path: join(SHOTS, "needs-panel-change-light.png"), animations: "disabled" });
  await card.getByRole("button", { name: /Users/ }).click();
  await expect(card.getByTestId("needs-done").first()).toContainText("→ Users");
  // q3 is free text: Enter sends every answer in one call
  await expect(card.getByTestId("needs-question")).toHaveText("Anything to leave out?");
  expect(await responds()).toEqual([]);
  const field = card.getByLabel("Answer 3");
  await field.fill("the old icons");
  await field.press("Enter");
  await expect(page.getByTestId("needs-card")).toHaveCount(0);
  const sent = await responds();
  expect(sent).toHaveLength(1);
  expect(sent[0].params).toEqual({
    bot: "kami",
    request_id: expect.stringMatching(/^interview-/),
    answers: { q1: "Users", q2: JSON.stringify(["Highlights", "Fixes"]), q3: "the old icons" },
  });
  // the chat card folds to one line per question
  const qa = page.getByTestId("timeline").getByTestId("card-qa");
  await expect(qa).toHaveText(["✓Who is the release note for?→Users", "✓Which sections should it have?→Highlights, Fixes", "✓Anything to leave out?→the old icons"]);
  await page.screenshot({ path: join(SHOTS, "needs-chat-folded-steps-dark.png"), animations: "disabled" });
});

test("Send now sends the answered lines and the open ones as no answer", async ({ page }) => {
  await open(page, "light");
  await openPanel(page);
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  const card = page.getByTestId("needs-card");
  await card.getByRole("button", { name: /Developers/ }).click();
  await expect(card.getByTestId("needs-count")).toHaveText("1 of 3 answered · 2 will be skipped");
  await card.getByTestId("needs-question").click();
  await page.screenshot({ path: join(SHOTS, "needs-panel-steps-light.png"), animations: "disabled" });
  await card.getByTestId("needs-send-now").click();
  await expect(page.getByTestId("needs-card")).toHaveCount(0);
  const sent = await responds();
  expect(sent.map((c: any) => c.params.answers)).toEqual([{ q1: "Developers", q2: null, q3: null }]);
  await expect(page.getByTestId("timeline").getByTestId("card-qa")).toHaveText([
    "✓Who is the release note for?→Developers",
    "–Which sections should it have?→no answer",
    "–Anything to leave out?→no answer",
  ]);
  // the panel folds it the same way, one muted line per question
  await expect(page.getByTestId("needs-answered").getByTestId("needs-answered-line")).toHaveText([
    "✓Who is the release note for? → Developers",
    "–Which sections should it have? → no answer",
    "–Anything to leave out? → no answer",
  ]);
});

test("a withdrawn ask leaves the panel and the chat card says so; nothing is sent", async ({ page }) => {
  await open(page);
  await openPanel(page);
  await mock("mock.ask", { bot: "kami", kind: "clarify", timeout_ms: 1500 });
  await expect(page.getByTestId("needs-card")).toHaveCount(1);
  await expect(page.getByTestId("needs-card")).toHaveCount(0, { timeout: 6_000 });
  await expect(page.getByTestId("timeline").getByTestId("card-line")).toHaveText(/Timed out/);
  // nothing was answered: no folded copy, the panel says nothing waits
  await expect(page.getByTestId("needs-answered")).toHaveCount(0);
  await expect(page.getByTestId("needs-panel-empty")).toBeVisible();
  expect(await responds()).toEqual([]);
});

test("a closed panel stays closed when a question arrives", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("window")).not.toHaveClass(/\bpanel-open\b/);
  await mock("mock.ask", { bot: "kami", kind: "clarify" });
  await expect(page.getByTestId("timeline").getByTestId("card-clarify")).toBeVisible();
  await page.waitForTimeout(300);
  await expect(page.getByTestId("window")).not.toHaveClass(/\bpanel-open\b/);
  // opened by the person, the tab is there to pick
  await openPanel(page);
  await page.getByTestId("panel-tab-needs").click();
  await expect(page.getByTestId("needs-card")).toHaveCount(1);
});
