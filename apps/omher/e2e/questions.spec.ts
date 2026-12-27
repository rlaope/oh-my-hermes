// A bot's question card on the mock bridge: picks are kept as they are made, and the time left is on the card.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}) {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise((res, rej) => ((ws.onopen = res), (ws.onerror = rej)));
  const out = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "q") res(msg);
    };
    ws.send(JSON.stringify({ id: "q", op, ...params }));
  });
  ws.close();
  expect(out.ok, JSON.stringify(out)).toBe(true);
  return out.result;
}

const saved = (page: Page) => {
  const sent: any[] = [];
  page.on("websocket", (ws) => ws.on("framesent", (f) => {
    const m = JSON.parse(String(f.payload));
    if (String(m.op).startsWith("clarify.")) sent.push(m);
  }));
  return sent;
};

test.beforeEach(async () => void (await mock("mock.reset")));

test("picks are saved as they are made and are back after a reload", async ({ page }) => {
  const sent = saved(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(card.getByTestId("ask-left")).toHaveText(/^1:[23]\d left$/);
  await expect(card.getByTestId("ask-end")).toContainText("Answers you picked or finished typing go to the bot when time runs out.");
  await card.getByText("Developers", { exact: true }).click();
  await card.getByText("Fixes", { exact: true }).click();
  await card.locator("input:not([type=radio]):not([type=checkbox])").last().fill("the beta notes");
  await page.keyboard.press("Tab");
  await expect.poll(() => sent.map((m) => [m.op, m.question_id, m.answer])).toEqual([
    ["clarify.save", "q1", "Developers"], ["clarify.save", "q2", '["Fixes"]'], ["clarify.save", "q3", "the beta notes"],
  ]);
  await expect(card.getByTestId("ask-left")).toHaveText(/^1:2[0-7] left$/); // so a new wait would show
  await page.reload();
  await expect(card.getByTestId("iv-count")).toHaveText("3 of 3 answered");
  const [m, s] = (await card.getByTestId("ask-left").innerText()).split(" ")[0].split(":").map(Number);
  expect(m * 60 + s).toBeLessThan(88); // what is really left, not a new wait
  await expect(card.locator("input:not([type=radio]):not([type=checkbox])").last()).toHaveValue("the beta notes");
  await card.getByText("Submit", { exact: true }).click();
  await expect.poll(() => sent.at(-1)).toMatchObject({ op: "clarify.respond", answers: { q1: "Developers", q2: '["Fixes"]', q3: "the beta notes" } });
});

test("without a known end the card does not say that picks go to the bot", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(card).toBeVisible();
  await expect(card.getByTestId("ask-end")).toHaveCount(0);
});

test("nothing answered is sent only as Skip all", async ({ page }) => {
  const sent = saved(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  const submit = card.getByRole("button", { name: "Submit" });
  await expect(submit).toBeDisabled();
  await card.locator("input:not([type=radio]):not([type=checkbox])").last().press("Enter");
  await card.getByText("Users", { exact: true }).click();
  await expect(submit).toBeEnabled();
  await expect(card.getByTestId("iv-skip-all")).toHaveCount(0);
  await card.getByText("Users", { exact: true }).click(); // taken back
  await card.getByTestId("iv-skip-all").click();
  await expect.poll(() => sent.at(-1)).toMatchObject({ op: "clarify.respond", answers: { q1: null, q2: null, q3: null } });
  expect(sent.filter((m) => m.op === "clarify.respond")).toHaveLength(1);
});

test("two pages: the newer pick counts, also for a page that was offline, and no page sends by itself", async ({ browser }) => {
  const a = await browser.newPage(), b = await browser.newPage();
  const link: { up: boolean; close: (() => void)[] } = { up: true, close: [] };
  await a.routeWebSocket(`ws://127.0.0.1:${MOCK}/**`, (ws) => {
    if (!link.up) return void ws.close();
    ws.connectToServer();
    link.close.push(() => void ws.close());
  });
  await a.goto("/");
  await expect(a.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  const card = (p: Page) => p.getByTestId("timeline").getByTestId("card-interview");
  const on = (p: Page, role: "radio" | "checkbox", name: string) => card(p).getByRole(role, { name });
  await on(a, "radio", "Users").click();
  await on(a, "checkbox", "Fixes").click();
  await b.goto("/");
  await expect(on(b, "radio", "Users")).toBeChecked();
  await on(b, "checkbox", "Highlights").click();
  await expect(on(a, "checkbox", "Highlights")).toBeChecked(); // told at once
  link.up = false;
  link.close.forEach((f) => f());
  await on(b, "radio", "Developers").click();
  await on(b, "checkbox", "Fixes").click(); // taken back
  await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save").length).toBe(5);
  await expect(card(a)).toHaveCount(0); // nothing can be picked while the link is down
  link.up = true;
  await expect(on(a, "radio", "Developers")).toBeChecked({ timeout: 20_000 });
  await expect(on(a, "checkbox", "Fixes")).not.toBeChecked();
  await a.waitForTimeout(800);
  await b.reload();
  await expect(on(b, "radio", "Developers")).toBeChecked();
  await expect(on(b, "checkbox", "Fixes")).not.toBeChecked();
  expect((await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save")).toHaveLength(5);
  await a.close();
  await b.close();
});

test("a pick the bridge refuses is said to be not saved, and still goes with Submit", async ({ page }) => {
  await page.routeWebSocket(`ws://127.0.0.1:${MOCK}/**`, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const m = JSON.parse(String(raw));
      if (m.op !== "clarify.save") return server.send(raw);
      ws.send(JSON.stringify({ id: m.id, ok: false, error: { code: "forbidden", message: "not here" } }));
    });
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(card).toContainText("go to the bot when time runs out");
  await card.getByRole("radio", { name: "Users" }).click();
  await expect(card).toContainText("Some answers here are not saved.");
  await expect(card).not.toContainText("go to the bot when time runs out");
  if (process.env.QUESTION_SHOTS) await page.screenshot({ path: `${process.env.QUESTION_SHOTS}/not-saved.png` });
  await card.getByRole("button", { name: "Submit" }).click();
  await expect.poll(async () => (await mock("mock.calls")).calls.some((c: any) => c.op === "clarify.respond")).toBe(true);
});

test("the end passed while the link was down: Answer anyway is there, and it says what is not known", async ({ page }) => {
  const link: { up: boolean; close: (() => void)[] } = { up: true, close: [] };
  await page.routeWebSocket(`ws://127.0.0.1:${MOCK}/**`, (ws) => {
    if (!link.up) return void ws.close();
    ws.connectToServer();
    link.close.push(() => void ws.close());
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 5_000 });
  const timeline = page.getByTestId("timeline");
  await timeline.getByTestId("card-interview").getByRole("radio", { name: "Users" }).click();
  await page.waitForTimeout(800);
  link.up = false;
  link.close.forEach((f) => f());
  await page.waitForTimeout(6_000);
  link.up = true;
  await timeline.getByRole("button", { name: "Answer anyway" }).click({ timeout: 20_000 });
  await expect(timeline.getByTestId("card-late-form")).toContainText("It is not known which answers the bot already got.");
});

for (const how of ["the link drops", "the bot list and the chat are read again", "the bridge asks for the chat to be read again"])
  test(`two pages: half-typed text never replaces the other page's newer answer when ${how}`, async ({ browser }) => {
    const a = await browser.newPage(), b = await browser.newPage();
    const link: { sent: any[]; close: (() => void)[] } = { sent: [], close: [] };
    await a.routeWebSocket(`ws://127.0.0.1:${MOCK}/**`, (ws) => {
      const server = ws.connectToServer();
      ws.onMessage((m) => {
        link.sent.push(JSON.parse(String(m)));
        server.send(m);
      });
      link.close.push(() => void ws.close());
    });
    const saves = () => link.sent.filter((m) => m.op === "clarify.save").map((m) => [m.answer, m.rev]);
    await a.goto("/");
    await expect(a.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    await mock("mock.ask", { bot: "kami", kind: "interview" });
    const card = (p: Page) => p.getByTestId("timeline").getByTestId("card-interview");
    const field = (p: Page) => card(p).locator("input.card-in").last();
    await field(a).click();
    await a.keyboard.type("old words from A");
    await b.goto("/");
    await field(b).fill("newer words from B");
    await b.keyboard.press("Tab");
    await expect.poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.save").length).toBe(1);
    const opened = link.sent.filter((m) => m.op === "chat.open").length;
    if (how === "the link drops") link.close.forEach((f) => f());
    else if (how === "the bridge asks for the chat to be read again") {
      await mock("mock.emit", { events: [{ event: "chat.resync", bot: "kami" }] });
      await expect.poll(() => link.sent.filter((m) => m.op === "chat.open").length).toBeGreaterThan(opened);
      await a.waitForTimeout(1500);
      expect(saves()).toEqual([]);
      await expect(field(a)).toHaveValue("old words from A");
      await field(a).evaluate((e: HTMLElement) => e.blur());
    } else {
      const ask = (await mock("mock.asked", { bot: "kami" })).asks.at(-1);
      await mock("mock.emit", { events: [{ event: "bots.update", bots: (await mock("bots.list")).bots }, ask] });
      await a.waitForTimeout(1500);
      expect(saves()).toEqual([]);
      await field(a).evaluate((e: HTMLElement) => e.blur());
    }
    if (how === "the link drops") {
      await expect.poll(() => link.sent.filter((m) => m.op === "chat.open").length, { timeout: 20_000 }).toBeGreaterThan(opened);
      await expect(card(a)).toBeVisible();
      await a.waitForTimeout(1500);
      expect(saves()).toEqual([]); // the field was drawn again; the person did not leave it
    }
    await a.waitForTimeout(800);
    await expect(field(b)).toHaveValue("newer words from B");
    await expect(card(a)).toContainText("Some answers here are not saved.");
    await expect(card(a).getByTestId("ask-saved")).toHaveText("Saved so far: Anything to leave out? → newer words from B");
    await expect(field(a)).toHaveValue("old words from A");
    if (process.env.QUESTION_SHOTS) await a.screenshot({ path: `${process.env.QUESTION_SHOTS}/two-pages-text.png` });
    // changed again with the other answer in view: now it counts
    await field(a).fill("last words from A");
    await a.keyboard.press("Tab");
    await expect(field(b)).toHaveValue("last words from A");
    await expect(card(a)).not.toContainText("not saved");
    await a.close();
    await b.close();
  });

test("half-typed text is not sent when time runs out: the field opens again with it, and only new answers go", async ({ page }) => {
  const sent: any[] = [];
  page.on("websocket", (ws) => ws.on("framesent", (f) => {
    const m = JSON.parse(String(f.payload));
    if (/^(clarify\.|chat\.send)/.test(m.op)) sent.push(m);
  }));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 5_000 });
  const timeline = page.getByTestId("timeline");
  const card = timeline.getByTestId("card-interview");
  await card.getByText("Developers", { exact: true }).click();
  const field = card.locator("input:not([type=radio]):not([type=checkbox])").last();
  await field.click();
  await page.keyboard.type("the be");
  const form = timeline.getByTestId("card-late-form");
  await expect(form).toBeVisible({ timeout: 10_000 });
  await page.keyboard.type("ta"); // the cursor is where it was
  await expect(form.locator("input:not([type=radio]):not([type=checkbox])").last()).toHaveValue("the beta");
  expect(sent.map((m) => [m.op, m.answer])).toEqual([["clarify.save", "Developers"]]);
  await expect(timeline.getByTestId("card-line")).toContainText("the bot got 1 of 3 answers");
  await expect(timeline.getByTestId("card-got").locator("li")).toHaveText([/→ Developers$/, /→ no answer$/, /→ no answer$/]);
  const [list, box] = [await timeline.getByTestId("card-got").boundingBox(), await form.boundingBox()];
  expect(Math.round(box!.y - (list!.y + list!.height))).toBe(7);
  if (process.env.QUESTION_SHOTS) await page.screenshot({ path: `${process.env.QUESTION_SHOTS}/late-got-some.png` });
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await form.getByRole("button", { name: "Send as a message" }).click();
  await expect.poll(() => sent.at(-1)?.op).toBe("chat.send");
  expect(sent.at(-1).text).toMatch(/^My answers to your questions:\n- .+\n  → the beta$/);
});

test("a text field left by a change of chat counts as left, and the end takes nothing from the message box", async ({ page }) => {
  const sent = saved(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 8_000 });
  const timeline = page.getByTestId("timeline");
  await timeline.getByTestId("card-interview").locator("input.card-in").last().fill("the beta");
  await page.keyboard.press("ControlOrMeta+2"); // by keyboard: the field goes away without losing the focus first
  await expect(page.getByTestId("bot-kami")).not.toHaveAttribute("aria-current", "true");
  await expect.poll(() => sent.map((m) => [m.op, m.answer])).toEqual([["clarify.save", "the beta"]]);
  await page.keyboard.press("ControlOrMeta+1");
  const box = page.getByTestId("composer");
  await box.click();
  await page.keyboard.type("check the build");
  await expect(timeline.getByTestId("card-line")).toContainText("the bot got 1 of 3 answers", { timeout: 12_000 });
  await page.keyboard.type(" and the docs");
  await expect(box).toBeFocused();
  await expect(box).toHaveValue("check the build and the docs");
  await expect(timeline.getByTestId("card-late-form")).toHaveCount(0);
});

for (const where of ["chat", "Needs you"])
  test(`one question with only a text field keeps half-typed text to itself (${where})`, async ({ page }) => {
    const sent = saved(page);
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    if (where === "Needs you") await page.getByTestId("places").click(); // the open panel turns to the question
    await mock("mock.emit", { held: true, events: [{ event: "clarify.request", bot: "kami", request_id: "one", question: "What is the title?", qid: "q0", saves: "timeout", left_s: 90 }] });
    const field = (where === "chat" ? page.getByTestId("card-clarify") : page.locator(".nd-line")).locator("input.card-in");
    await field.fill("Half a ti");
    await page.waitForTimeout(1200);
    expect(sent).toEqual([]);
    await page.keyboard.type("tle");
    await page.keyboard.press("Tab");
    await expect.poll(() => sent.map((m) => [m.op, m.question_id, m.answer])).toEqual([["clarify.save", "q0", "Half a title"]]);
  });

test("with every answer picked the time ending is a Submit: answered, and nothing left to send again", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 5_000 });
  const timeline = page.getByTestId("timeline");
  const card = timeline.getByTestId("card-interview");
  await card.getByText("Developers", { exact: true }).click();
  await card.getByText("Fixes", { exact: true }).click();
  await card.locator("input:not([type=radio]):not([type=checkbox])").last().fill("the beta notes");
  await page.keyboard.press("Tab");
  await expect(card).toHaveCount(0, { timeout: 10_000 });
  await expect(timeline.getByTestId("card-line")).toContainText("the beta notes");
  await expect(timeline.getByTestId("card-late")).toHaveCount(0);
});

test("after the time ran out the answers can still go, as a message and only on a press", async ({ page }) => {
  const sent: any[] = [];
  page.on("websocket", (ws) => ws.on("framesent", (f) => {
    const m = JSON.parse(String(f.payload));
    if (m.op === "chat.send" || m.op === "clarify.respond") sent.push(m);
  }));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 4_000 });
  const timeline = page.getByTestId("timeline");
  const box = page.getByTestId("composer");
  await expect(box).toHaveAttribute("placeholder", "Answer above. A message you type is read after the questions.");
  await timeline.getByTestId("card-interview").getByText("Developers", { exact: true }).click();
  const late = timeline.getByTestId("card-late");
  await expect(late).toBeVisible({ timeout: 10_000 });
  await expect(box).not.toHaveAttribute("placeholder", /Answer above/);
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await late.press("Enter");
  const form = timeline.getByTestId("card-late-form");
  await expect(form).toBeFocused();
  await expect(form).toContainText("The bot no longer waits.");
  const row = form.getByRole("radio", { name: "Developers" });
  await expect(row).toBeChecked(); // what was picked is still there
  const drawn = (name: string) => form.getByRole("radio", { name }).locator(".iv-box").evaluate((e) => getComputedStyle(e).backgroundImage);
  expect([await drawn("Developers"), await drawn("Users")]).toEqual([expect.stringContaining("radial-gradient"), "none"]);
  await form.locator("input:not([type=radio]):not([type=checkbox])").last().fill("the beta notes");
  await late.click(); // closed and opened again: nothing went
  await late.click();
  expect(sent).toEqual([]);
  await form.getByRole("button", { name: "Send as a message" }).click();
  await expect(timeline.getByTestId("card-line")).toContainText("Time ran out · answered later as a message");
  await expect(late).toHaveCount(0);
  await expect.poll(() => sent.map((m) => m.op)).toEqual(["chat.send"]);
  expect(sent[0].text).toMatch(/^My answers to your questions:\n- .+\n  → the beta notes$/);
  await expect(page.getByTestId("bubble-user").last()).toContainText("the beta notes");
});

for (const width of [320, 390])
  test(`a narrow window: the chat does not slide sideways and the model's name keeps to one line, ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 700 });
    await page.addInitScript(() => Object.assign(window, { __OMHER_RELAY__: 1 }));
    await page.goto("/");
    const bot = page.getByTestId("bot-kami");
    await expect(bot).toHaveCount(1);
    await page.evaluate(async () => (await import(/* @vite-ignore */ "/src/state/store.ts" as string)).getStore().actions.selectBot("kami"));
    const timeline = page.getByTestId("timeline");
    await expect(timeline.getByTestId("bubble-bot").first()).toBeVisible();
    expect(await timeline.evaluate((e) => {
      const box = e.closest(".thread") ?? e;
      return box.scrollWidth - box.clientWidth;
    })).toBeLessThanOrEqual(0);
    await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
    const card = timeline.getByTestId("card-interview");
    const low = () => card.locator(".iv-chip, .card-btn, .card-in").evaluateAll((all) => all.filter((e) => e.getBoundingClientRect().height < 44).map((e) => e.textContent || e.className));
    await expect(card.getByTestId("iv-skip-all")).toBeVisible();
    expect(await low()).toEqual([]);
    await card.getByRole("radio", { name: "Users" }).click();
    await expect(card.getByTestId("iv-skip-all")).toHaveCount(0);
    expect(await low()).toEqual([]);
    if (process.env.QUESTION_SHOTS) await card.screenshot({ path: `${process.env.QUESTION_SHOTS}/narrow-card-${width}.png` });
    for (let i = 0; i < 3; i++) await card.getByRole("button", { name: "Next" }).click();
    expect(await low()).toEqual([]);
    await page.waitForTimeout(600); // Submit takes no press in its first half second there
    await card.getByRole("button", { name: "Submit" }).click();
    await expect(card).toHaveCount(0);
    const name = page.locator(".composer-bar .mp-l");
    await expect(name).toHaveText("Opus 5.5");
    expect(await name.evaluate((e) => [e.getClientRects().length, e.clientHeight < 24, e.scrollWidth <= e.clientWidth])).toEqual([1, true, true]);
    if (process.env.QUESTION_SHOTS) {
      const old = timeline.locator(".msg.a:has(.b > .msg-copy)").last();
      await old.scrollIntoViewIfNeeded();
      await old.hover();
      await page.waitForTimeout(250); // the buttons fade in
      await page.screenshot({ path: `${process.env.QUESTION_SHOTS}/narrow-${width}.png` });
    }
  });

for (const theme of ["light", "dark"] as const)
  for (const [lang, width] of [["en", 1280], ["ko", 1280], ["ko", 320]] as const)
    test(`shots, ${theme} ${lang} ${width}`, async ({ page }) => {
      const dir = process.env.QUESTION_SHOTS;
      test.skip(!dir, "QUESTION_SHOTS names the folder");
      await page.setViewportSize({ width, height: width === 320 ? 700 : 900 });
      await page.emulateMedia({ colorScheme: theme });
      await page.addInitScript(([l, phone]) => {
        localStorage.setItem("omher.lang", l as string);
        if (phone) Object.assign(window, { __OMHER_RELAY__: 1 });
      }, [lang, width === 320] as const);
      await page.goto("/");
      const bot = page.getByTestId("bot-kami");
      await expect(bot).toHaveCount(1);
      await page.evaluate(async () => (await import(/* @vite-ignore */ "/src/state/store.ts" as string)).getStore().actions.selectBot("kami"));
      await expect(bot).toHaveAttribute("aria-current", "true");
      await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
      const card = page.getByTestId("card-interview").first();
      await expect(card).toBeVisible();
      const box = page.getByTestId("composer");
      await expect.poll(() => box.evaluate((e) => e.scrollHeight - e.clientHeight)).toBeLessThanOrEqual(0); // its hint is not cut off
      for (const step of ["open", "picked"]) {
        if (step === "picked") await card.getByText("Developers", { exact: true }).click();
        for (const part of width === 320 ? ["top", "end"] : ["top"]) {
          await card.locator(part === "top" ? "[data-testid=ask-end]" : ".card-acts").evaluate((e) => e.scrollIntoView({ block: "center" }));
          await page.screenshot({ path: `${dir}/${theme}-${lang}-${width}-${step}-${part}.png` });
        }
        expect(await card.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
      }
      await mock("mock.reset");
      await page.reload();
      await expect(bot).toHaveCount(1);
      await page.evaluate(async () => (await import(/* @vite-ignore */ "/src/state/store.ts" as string)).getStore().actions.selectBot("kami"));
      await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 1_500 });
      const late = page.getByTestId("card-late").first();
      await expect(late).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId("stop")).toHaveCount(0);
      await page.screenshot({ path: `${dir}/${theme}-${lang}-${width}-late-closed.png` });
      await late.click();
      const form = page.getByTestId("card-late-form").first();
      await form.getByText("Developers", { exact: true }).click();
      for (const part of ["top", "end"]) {
        await form.locator(part === "top" ? ".ask-end" : "button[type=submit]").evaluate((e) => e.scrollIntoView({ block: "center" }));
        await page.screenshot({ path: `${dir}/${theme}-${lang}-${width}-late-${part}.png` });
      }
      expect(await form.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
      const off = await form.locator(".iv-chip").evaluateAll((rows) => rows.map((r) => {
        const [a, b] = [r.getBoundingClientRect(), r.querySelector(".iv-body")!.getBoundingClientRect()];
        return Math.abs(a.top + a.height / 2 - (b.top + b.height / 2));
      }));
      expect(Math.max(...off)).toBeLessThanOrEqual(1);
    });
