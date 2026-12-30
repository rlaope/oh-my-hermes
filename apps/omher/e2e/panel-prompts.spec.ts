// The panel's own prompts, /btw (SessionToolsBar) and a subagent steer (SubagentsTab): Enter that commits an input
// method's composition sends nothing, one press sends once, and a late reply touches only the draft it was sent from.
// The spec holds each request and answers it by hand.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openKami } from "./chat-actions";
import { mockPort, mockReply, mockResetHook, trackRequests } from "./bridge-client";

const mock = mockReply(mockPort(), "pp1", "checked-result");
test.beforeEach(mockResetHook(mock));

type Held = { op: string; params: Record<string, any>; ok(result: object): void; fail(message: string): void };

/** Holds `ops` until the test answers them; two steerable subagents are listed in every chat. */
async function hold(page: Page, ...ops: string[]) {
  let drop = () => {};
  const held = Object.assign([] as Held[], { drop: () => drop() });
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const { server } = trackRequests(ws);
    drop = () => void ws.close();
    ws.onMessage((raw) => {
      const { id, op, ...params } = JSON.parse(String(raw));
      const reply = (body: object) => ws.send(JSON.stringify({ id, ...body }));
      if (op === "subagents.list") {
        const row = { status: "running", model: "", last_tool: "", tool_count: 0, accepting_steer: true };
        reply({ ok: true, result: { subagents: ["sa1", "sa2"].map((s) => ({ ...row, subagent_id: s, goal: s })) } });
      } else if (ops.includes(op)) {
        held.push({
          op,
          params,
          ok: (result) => reply({ ok: true, result }),
          fail: (message) => reply({ ok: false, error: { code: "gateway_error", message } }),
        });
      } else server.send(raw);
    });
  });
  return held;
}

/** The two controls, driven the same way. */
const CONTROLS = {
  btw: {
    op: "chat.btw",
    tool: "session",
    input: "sess-btw-input",
    send: "sess-btw-send",
    note: "sess-tools-status",
    taken: { task_id: "task-123" },
    receipt: "task-123",
  },
  steer: {
    op: "subagents.steer",
    tool: "subagents",
    input: "subagent-steer-input-sa1",
    send: "subagent-steer-btn-sa1",
    note: "subagents-notice",
    taken: { status: "queued", subagent_id: "sa1" },
    receipt: "Steer",
  },
} as const;
type Control = (typeof CONTROLS)[keyof typeof CONTROLS];

async function openTool(page: Page, c: Control) {
  await page.getByTestId("panel-button").click();
  await page.getByTestId("panel-tab-details").click();
  await page.getByTestId(`details-tool-${c.tool}`).click();
}

/** The control's box; the /btw drawer closes on a chat switch, so it may need opening again. */
async function box(page: Page, c: Control): Promise<Locator> {
  const input = page.getByTestId(c.input);
  if (c.tool === "session" && !(await input.isVisible())) await page.getByTestId("sess-btw-toggle").click();
  await expect(input).toBeVisible();
  return input;
}

const settle = (page: Page) => page.waitForTimeout(150);

for (const [name, c] of Object.entries(CONTROLS)) {
  test.describe(name, () => {
    test("an Enter that commits a composition sends nothing, in Chromium's and WebKit's order", async ({ page }) => {
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      const input = await box(page, c);
      await input.fill("안녕");
      await input.evaluate((el) => {
        const enter = (init: KeyboardEventInit) => el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true, ...init }));
        // Chromium: the key arrives while composing
        el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
        enter({ isComposing: true, keyCode: 229 } as KeyboardEventInit);
        // WebKit: the composition ends first, then the same task's key says 229 and not composing
        el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true }));
        enter({ isComposing: false, keyCode: 229 } as KeyboardEventInit);
      });
      await settle(page);
      expect(held).toHaveLength(0);
      await expect(input).toHaveValue("안녕");
      // the person's next Enter sends, even one WebKit still reports as 229
      await input.evaluate((el) =>
        el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true, keyCode: 229 } as KeyboardEventInit)),
      );
      await expect.poll(() => held.length).toBe(1);
      expect(held[0].params.text).toBe("안녕");
    });

    test("a held Enter and a click while the request is out send once, and a held Enter does not retry a refusal", async ({ page }) => {
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      const input = await box(page, c);
      await input.fill("look at the tests");
      await input.focus();
      await page.keyboard.down("Enter");
      await page.keyboard.down("Enter"); // Playwright marks a second down as a repeat
      await expect(page.getByTestId(c.send)).toBeDisabled();
      await page.getByTestId(c.send).dispatchEvent("click");
      await settle(page);
      expect(held).toHaveLength(1);
      held[0].fail("gateway is busy");
      await expect(page.getByTestId(c.note)).toContainText("gateway is busy");
      await expect(input).toHaveValue("look at the tests");
      await page.keyboard.down("Enter");
      await settle(page);
      expect(held).toHaveLength(1);
      await page.keyboard.up("Enter");
      // the button: one press sends, a held key on it does not press again
      await page.getByTestId(c.send).focus();
      await page.keyboard.down("Enter");
      await expect.poll(() => held.length).toBe(2);
      held[1].fail("still busy");
      await expect(page.getByTestId(c.note)).toContainText("still busy");
      await page.getByTestId(c.send).focus();
      await page.keyboard.down("Enter");
      await settle(page);
      expect(held).toHaveLength(2);
      await page.keyboard.up("Enter");
      // a double click is one request, and a taken one empties the box
      await page.getByTestId(c.send).dblclick();
      await settle(page);
      expect(held).toHaveLength(3);
      held[2].ok(c.taken);
      await expect(input).toHaveValue("");
      await expect(page.getByTestId(c.note)).toContainText(c.receipt);
    });

    test("text typed while the request is out stays when it is taken", async ({ page }) => {
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      const input = await box(page, c);
      await input.fill("first");
      await input.press("Enter");
      await expect.poll(() => held.length).toBe(1);
      await input.fill("the next one");
      await input.press("Enter"); // still out: not sent
      await settle(page);
      expect(held).toHaveLength(1);
      held[0].ok(c.taken);
      await expect(page.getByTestId(c.note)).toContainText(c.receipt);
      await expect(input).toHaveValue("the next one");
      await input.press("Enter");
      await expect.poll(() => held.length).toBe(2);
      expect(held[1].params.text).toBe("the next one");
    });

    test("the sent words typed again while the request is out are a new draft", async ({ page }) => {
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      const input = await box(page, c);
      await input.fill("again");
      await input.press("Enter");
      await expect.poll(() => held.length).toBe(1);
      await input.fill("");
      await input.fill("again");
      held[0].ok(c.taken);
      await expect(page.getByTestId(c.note)).toContainText(c.receipt);
      await expect(input).toHaveValue("again");
      await input.press("Enter");
      await expect.poll(() => held.length).toBe(2);
    });

    test("a thread has its own draft, and a reply for the chat left behind stays there", async ({ page }) => {
      const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Side work", cwd: "/work/side", ago: 1 }] });
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      await (await box(page, c)).fill("for the main chat");
      await page.getByTestId(c.send).click();
      await expect.poll(() => held.length).toBe(1);

      await page.getByTestId(`thread-row-${threads[0]}`).getByTestId("thread-open").click();
      await expect(page.getByTestId(`thread-row-${threads[0]}`)).toHaveClass(/\bon\b/);
      const input = await box(page, c);
      await expect(input).toHaveValue("");
      await input.fill("for the thread");
      await input.press("Enter"); // the main chat's request does not hold this one back
      await expect.poll(() => held.length).toBe(2);
      expect(held.map((h) => [h.params.session, h.params.text])).toEqual([[undefined, "for the main chat"], [threads[0], "for the thread"]]);

      held[0].fail("main chat refused");
      await settle(page);
      await expect(page.getByTestId(c.note)).toHaveCount(0);
      await expect(input).toHaveValue("for the thread");
      await expect(page.getByTestId(c.send)).toBeDisabled();

      await page.getByTestId("bot-kami").click();
      await expect(page.getByTestId(`thread-row-${threads[0]}`)).not.toHaveClass(/\bon\b/);
      const main = await box(page, c);
      await expect(main).toHaveValue("for the main chat"); // refused: kept where it was typed
      held[1].ok(c.taken);
      await settle(page);
      await expect(page.getByTestId(c.note)).toHaveCount(0);
      await expect(main).toHaveValue("for the main chat");
    });

    test("another bot does not see the draft", async ({ page }) => {
      await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      await (await box(page, c)).fill("only for kami");
      await page.getByTestId("bot-friren").click();
      await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
      await expect(page.getByTestId(c.input)).toHaveCount(0); // a bot switch closes the tool
      await page.getByTestId(`details-tool-${c.tool}`).click();
      await expect(await box(page, c)).toHaveValue("");
    });

    test("a reset starts empty, and the old conversation's reply changes nothing", async ({ page }) => {
      const held = await hold(page, c.op);
      await openKami(page);
      await openTool(page, c);
      const input = await box(page, c);
      await input.fill("before the reset");
      await input.press("Enter");
      await expect.poll(() => held.length).toBe(1);
      await mock("mock.emit", { events: [{ event: "chat.reset", bot: "kami", session_id: "x", target_session_id: "y", previous_target_session_id: "x" }] });
      await expect(input).toHaveValue("");
      await input.fill("before the reset"); // the same words, meant for the new conversation
      held[0].ok(c.taken);
      await settle(page);
      await expect(input).toHaveValue("before the reset");
      await expect(page.getByTestId(c.note)).toHaveCount(0);
    });

    test("the draft survives the chat's first open and is never saved", async ({ page }) => {
      const held = await hold(page, c.op, "chat.open");
      await openKami(page);
      await expect.poll(() => held.length).toBeGreaterThan(0);
      await openTool(page, c);
      await (await box(page, c)).fill("typed-before-open");
      const chat = { messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
      for (const h of held.filter((h) => h.op === "chat.open")) h.ok({ ...chat, session_id: `s-${h.params.bot}` });
      await settle(page);
      await expect(await box(page, c)).toHaveValue("typed-before-open");
      await page.waitForTimeout(600); // past the resume snapshot's write
      expect(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain("typed-before-open");
    });
  });
}

for (const [name, c] of Object.entries(CONTROLS)) {
  test(`${name}: a reconnect keeps the draft of the same session, never shows it in another`, async ({ page }) => {
    const held = await hold(page, c.op, "chat.open");
    const opened = async (from: number, session: string) => {
      const mine = () => held.slice(from).filter((h) => h.op === "chat.open" && h.params.bot === "kami");
      await expect.poll(() => mine().length, { timeout: 15_000 }).toBeGreaterThan(0);
      for (const h of mine()) h.ok({ messages: [], running: false, model: "m", provider: "p", reasoning: "high", session_id: session });
      await settle(page);
    };
    await openKami(page);
    await opened(0, "s-one");
    await openTool(page, c);
    await (await box(page, c)).fill("for session one");
    for (const [session, value] of [["s-one", "for session one"], ["s-two", ""]]) {
      const from = held.length;
      held.drop();
      await opened(from, session);
      await expect(await box(page, c)).toHaveValue(value);
    }
  });
}

test("steer: a refused status keeps the words, and each subagent has its own box and request", async ({ page }) => {
  const c = CONTROLS.steer;
  const held = await hold(page, c.op);
  await openKami(page);
  await openTool(page, c);
  const [one, two] = ["sa1", "sa2"].map((s) => page.getByTestId(`subagent-steer-input-${s}`));
  await one.fill("one");
  await two.fill("two");
  await one.press("Enter");
  await two.press("Enter");
  await expect.poll(() => held.map((h) => [h.params.subagent_id, h.params.text])).toEqual([["sa1", "one"], ["sa2", "two"]]);
  held[1].ok({ status: "queued", subagent_id: "sa2" });
  await expect(two).toHaveValue("");
  await expect(one).toHaveValue("one");
  held[0].ok({ status: "rejected", subagent_id: "sa1" });
  await expect(page.getByTestId(c.note)).toContainText("rejected");
  await expect(one).toHaveValue("one");
});
