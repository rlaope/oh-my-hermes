// The official next-prompt suggestion (BOUNDARY rule 96) in the real composer: only a standalone event for an
// admitted, normally completed turn shows ghost text; Tab or ArrowRight fills the box and sends nothing (Enter stays the
// person's); Esc or typing drops it; a key during an IME composition fills nothing; a new turn drops it.
import { expect, test, type Page } from "@playwright/test";

const port = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
  await new Promise<void>((resolve, reject) => { ws.onopen = () => resolve(); ws.onerror = reject; });
  const reply = await new Promise<any>((resolve) => {
    ws.onmessage = (e) => { const r = JSON.parse(String(e.data)); if (r.id === "np") resolve(r); };
    ws.send(JSON.stringify({ id: "np", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const calls = async () => (await mock("mock.calls")).calls as { op: string; params: Record<string, unknown> }[];
const sent = async () => (await calls()).filter((c) =>
  ["chat.send", "chat.steer", "chat.interrupt", "chat.command", "chat.reset", "chat.btw", "thread.create"].includes(c.op));
const skillReads = async () => (await calls()).filter((c) => c.op === "skills.list").length;
const NEXT = "Run the linter next";

type Wire = { event: string; bot: string } & Record<string, unknown>;
const emit = (...events: Wire[]) => mock("mock.emit", { events });
let sequence = 0;
function turn(text = NEXT) {
  const id = `np-${++sequence}`;
  return {
    start: { bot: "kami", event: "turn.start", admission_key: `${id}-admission` },
    answer: { bot: "kami", event: "message", id: `${id}-answer`, text: `Done: the tests pass (${id}).` },
    end: { bot: "kami", event: "turn.end", outcome: "done" },
    official: { bot: "kami", event: "prompt.suggestion", text, turn_id: `${id}-screen-turn`, admission_key: `${id}-admission` },
  };
}

async function offer(page: Page, text = NEXT) {
  const t = turn(text);
  await emit(t.start, t.answer, t.end, t.official);
  await expect(page.getByTestId("composer-suggestion")).toHaveText(text);
  return t;
}

// An independent visible frame after a rejected/replayed event proves the page drained that part of the socket trace.
async function observe(page: Page, ...events: Wire[]) {
  const id = `np-observed-${++sequence}`;
  const text = `Observed ${id}.`;
  await emit(...events, { bot: "kami", event: "message", id, text });
  await expect(page.getByTestId("timeline").getByText(text, { exact: true })).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
});

test("Tab fills the empty composer with the suggestion and sends nothing", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  await expect(box).toHaveValue("");
  await expect(box).toHaveAttribute("placeholder", "");
  await box.press("Enter");
  await expect(box).toHaveValue("");
  await expect(page.getByTestId("composer-suggestion")).toHaveText(NEXT);
  expect(await sent()).toEqual([]);
  await box.press("Tab");
  await expect(box).toHaveValue(NEXT);
  await expect(box).toBeFocused();
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  expect(await sent()).toEqual([]);
  // the person's Enter is what sends it
  await box.press("Enter");
  await expect.poll(async () => (await sent()).map((c) => c.op)).toEqual(["chat.send"]);
  expect((await sent())[0].params).toMatchObject({ bot: "kami", text: NEXT });
});

test("ArrowRight fills it too; Esc and typing drop it", async ({ page }) => {
  const taken = await offer(page);
  const box = page.getByTestId("composer");
  await box.press("ArrowRight");
  await expect(box).toHaveValue(NEXT);
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await box.fill("");
  await observe(page, taken.official);
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await box.press("ArrowRight");
  await expect(box).toHaveValue("");
  await offer(page);
  await box.press("Escape");
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await box.press("Tab");
  await expect(box).toHaveValue("");
  await offer(page);
  await box.pressSequentially("x");
  await expect(box).toHaveValue("x");
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  expect(await sent()).toEqual([]);
});

test("a Tab while an input method composes fills nothing", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  await box.focus();
  const filled = await box.evaluate((el: HTMLTextAreaElement) => {
    el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true, isComposing: true }));
    el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true }));
    return el.value;
  });
  expect(filled).toBe("");
  await expect(box).toHaveValue("");
  expect(await sent()).toEqual([]);
});

test("a new turn drops the last turn's suggestion", async ({ page }) => {
  await offer(page);
  const next = turn();
  await emit(next.start);
  await expect(page.getByTestId("composer-box")).toHaveClass(/\brunning\b/);
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await observe(page, { ...next.end, outcome: "interrupted" }, next.official);
  await expect(page.getByTestId("composer-box")).not.toHaveClass(/\brunning\b/);
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  expect(await sent()).toEqual([]);
});

test("completion is independent of legacy, premature, or foreign candidates", async ({ page }) => {
  const t = turn();
  const ghost = page.getByTestId("composer-suggestion");
  await emit(t.start);
  await expect(page.getByTestId("composer-box")).toHaveClass(/\brunning\b/);
  await emit(t.official, t.answer, { ...t.end, suggestion: { text: "Legacy must stay hidden", source: "hermes" } });
  await expect(page.getByTestId("timeline").getByText(t.answer.text, { exact: true })).toBeVisible();
  await expect(page.getByTestId("composer-box")).not.toHaveClass(/\brunning\b/);
  await expect(ghost).toHaveCount(0);
  await observe(page, { ...t.official, admission_key: "foreign-admission" });
  await expect(ghost).toHaveCount(0);
  await emit(t.official);
  await expect(ghost).toHaveText(NEXT);
  await expect(page.getByTestId("composer")).toHaveValue("");
  expect(await sent()).toEqual([]);
});

test("Tab cannot replace a Korean draft saved before the composer rerenders", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  const draft = "한글 초안 ";
  const race = await box.evaluate(async (el: HTMLTextAreaElement, draft) => {
    const modulePath = "/src/app/drafts.ts";
    const { getDraft, setDraft } = await import(modulePath);
    const before = el.value;
    setDraft("kami", draft);
    // Use the same browser task so the rendered ghost may still be present at keydown.
    const canceled = !el.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
    return { before, canceled, saved: getDraft("kami") };
  }, draft);
  // The ghost handler intercepted Tab, but its live draft check refused to fill.
  expect(race).toEqual({ before: "", canceled: true, saved: draft });
  await expect(box).not.toHaveValue(NEXT);
  expect(await sent()).toEqual([]);
});

test("command candidates cannot fill or send with or without a loaded skill list", async ({ page }) => {
  const box = page.getByTestId("composer");
  const unknown = "Check $not-a-registered-skill first";
  const refused = async (text: string) => {
    const t = turn(text);
    await observe(page, t.start, t.answer, t.end, t.official);
    await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
    for (const key of ["Tab", "ArrowRight", "Enter"]) await box.press(key);
    await expect(box).toHaveValue("");
    expect(await sent()).toEqual([]);
  };
  expect(await skillReads()).toBe(0);
  for (const text of ["/new", "!echo x", "$plan", "./thread fork", unknown]) await refused(text);
  expect(await skillReads()).toBe(0);

  // Only real typing requests the list. The mock bot has `plan`, but not the invented skill.
  await box.fill("$plan");
  await expect(page.getByTestId("skill-option").filter({ hasText: "plan" })).toBeVisible();
  await box.fill("");
  expect(await skillReads()).toBe(1);
  await refused("Please run $plan next");
  await offer(page, unknown);
  await box.press("Tab");
  await expect(box).toHaveValue(unknown);
  expect(await skillReads()).toBe(1);
  expect(await sent()).toEqual([]);
});

for (const key of ["Tab", "ArrowRight"]) {
  test(`${key} fills a price without requesting anything until the person edits`, async ({ page }) => {
    const box = page.getByTestId("composer");
    const price = "Check the $5.00 charge";
    await offer(page, price);
    await box.focus();
    expect(await skillReads()).toBe(0);
    const before = await calls();
    await box.press(key);
    await expect(box).toHaveValue(price);
    await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
    await observe(page);
    expect((await calls()).slice(before.length).map((c) => c.op)).toEqual([]);

    await box.pressSequentially("?");
    await expect(box).toHaveValue(`${price}?`);
    await expect.poll(skillReads).toBe(1);
    expect(await sent()).toEqual([]);
  });
}

test.describe("narrow touch composer", () => {
  test.use({ hasTouch: true });
  test("filling a file mention defers search until the person edits", async ({ page }) => {
    await page.setViewportSize({ width: 480, height: 800 });
    const box = page.getByTestId("composer");
    const suggestion = "Check @readme";
    const searches = async () => (await calls()).filter((c) => c.op === "files.search").map((c) => c.params.query);
    await offer(page, suggestion);
    await page.clock.install();
    await box.press("Tab");
    await expect(box).toHaveValue(suggestion);
    await box.press("End");
    await observe(page);
    await page.clock.runFor(250); // pass the file search debounce
    expect(await searches()).toEqual([]);
    await box.pressSequentially("s");
    await expect.poll(searches).toEqual(["readmes"]);
    expect(await sent()).toEqual([]);
  });
});

test("switching chats preserves a quiet fill but not the suppression after an edit", async ({ page }) => {
  const box = page.getByTestId("composer");
  const price = "Check the $5.00 charge";
  await offer(page, price);
  await box.press("Tab");
  await expect(box).toHaveValue(price);
  await page.getByTestId("bot-friren").click();
  await expect(box).toHaveValue("");
  await page.getByTestId("bot-kami").click();
  await expect(box).toHaveValue(price);
  await box.press("End");
  await observe(page);
  expect(await skillReads()).toBe(0);
  await box.fill("$plan");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  expect(await skillReads()).toBe(1);
  expect(await sent()).toEqual([]);
});

test("a cached skill prefix cannot open the picker on fill", async ({ page }) => {
  const box = page.getByTestId("composer");
  await box.fill("$plan");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  await box.fill("");
  await offer(page, "Check $pl");
  await box.press("ArrowRight");
  await expect(box).toHaveValue("Check $pl");
  await box.press("End");
  await observe(page);
  await expect(page.getByTestId("skill-picker")).toHaveCount(0);
  await box.pressSequentially("a");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  expect(await skillReads()).toBe(1);
  expect(await sent()).toEqual([]);
});
