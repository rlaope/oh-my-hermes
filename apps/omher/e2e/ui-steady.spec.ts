// UI steadiness: what the person clicks stays under the pointer, a list they scrolled keeps its place across a
// refresh, and a refresh with data already on screen never flashes "Loading…" or an empty list.
// Every case here failed on a5ee635a7 (the base of the omher work-status PR).
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { openKamiWithHistory as openKami, sendComposer } from "./chat-actions";
import { dockPanel } from "./panel-dock";
import { mock, mockResetHook } from "./term-find-helpers";
import { motionDone } from "./motion";

const DEMO_RUN = "dag:20261110_091904_d4a1c7e2/docs-dark-mode";

const LONG = Array.from({ length: 30 }, (_, i) => `Paragraph ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`).join("\n\n");

test.beforeEach(mockResetHook(mock));

const tl = (page: Page) => page.getByTestId("timeline");

/** A finished turn with `n` command steps and the view at the bottom. */
async function finishedTurn(page: Page, n: number, answer = "All checks ran.", split = false) {
  await mock("mock.manual", { bot: "kami" });
  await openKami(page);
  await sendComposer(page, "run every check");
  await expect(page.getByTestId("stop")).toBeVisible();
  const events: Record<string, unknown>[] = [];
  for (let i = 0; i < n; i++) {
    events.push({ event: "tool.start", bot: "kami", tool_id: `st${i}`, name: "terminal", ...(split && i === 6 ? { label: "Check the remaining files" } : {}), detail: `node checks/check-${i}.mjs --all` });
    events.push({ event: "tool.end", bot: "kami", tool_id: `st${i}`, name: "terminal", ok: true });
  }
  events.push({ event: "message", bot: "kami", id: "st-answer", text: answer }, { event: "turn.end", bot: "kami", outcome: "done" });
  await mock("mock.emit", { events });
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await expect(tl(page).getByText(answer.split("\n")[0].slice(0, 20))).toBeVisible();
}

test("opening the last work log keeps its heading under the pointer and reveals the first group", async ({ page }) => {
  await finishedTurn(page, 12, LONG);
  await expect.poll(() => tl(page).evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  await expect.poll(() => tl(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(40);
  const activity = tl(page).getByTestId("activity").last();
  const toggle = activity.getByTestId("activity-toggle");
  await expect(activity.getByTestId("activity-text")).toHaveText("Work log");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  const before = (await toggle.boundingBox())!;
  await toggle.click();
  await expect(activity).toHaveClass(/open/);
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(activity.getByTestId("activity-group")).toHaveAttribute("aria-expanded", "false");
  await expect(activity.getByTestId("activity-group").locator(".k")).toHaveText("Commands");
  // the details are drawn and every observer has run
  await page.waitForTimeout(400);
  const after = (await toggle.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked line moved away from the pointer").toBeLessThanOrEqual(2);
  await expect(activity.getByTestId("activity-group")).toBeInViewport({ ratio: 1 });
  // a click again closes it, from the same place
  await toggle.click();
  await expect(activity).not.toHaveClass(/open/);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});

test("expanding command previews at the bottom keeps their control under the pointer", async ({ page }) => {
  await finishedTurn(page, 12, LONG, true);
  const act = tl(page).getByTestId("activity").last();
  await act.getByTestId("activity-toggle").click();
  await expect(act).toHaveClass(/open/);
  await expect(act.getByTestId("activity-group").last()).toBeInViewport({ ratio: 1 });
  // back to the bottom, as a person reading the end of the details is
  await tl(page).evaluate((el) => (el.scrollTop = el.scrollHeight));
  await page.waitForTimeout(300);
  const raw = act.getByTestId("activity-raw-toggle");
  await expect(raw).toHaveText("Expand all commands");
  await expect(raw).toHaveAttribute("aria-pressed", "false");
  await expect(act.getByTestId("activity-step")).toHaveCount(0);
  await expect(raw).toBeInViewport();
  const before = (await raw.boundingBox())!;
  await raw.click();
  await expect(act.getByTestId("activity-step")).toHaveCount(12);
  await expect(raw).toHaveAttribute("aria-pressed", "true");
  await expect(act.getByTestId("activity-group").last()).toHaveAttribute("aria-expanded", "true");
  await page.waitForTimeout(400);
  const after = (await raw.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked switch moved away from the pointer").toBeLessThanOrEqual(2);
  await raw.press("Space");
  await expect(raw).toBeFocused();
  await expect(raw).toHaveAttribute("aria-pressed", "false");
  await expect(act.getByTestId("activity-step")).toHaveCount(0);
  await expect(act.getByTestId("activity-group").last()).toHaveAttribute("aria-expanded", "false");
});

test("Items: the bot's status changing keeps the open item and the list (no spinner, no reset)", async ({ page }) => {
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  for (const id of ["tasks-open", "tasks-scope-items"]) await page.getByTestId(id).click();
  const row = page.getByTestId("items-row-t_f278fe85");
  await expect(row).toBeVisible();
  await row.click();
  await expect(page.getByTestId("items-page")).toBeVisible();
  const held = await row.elementHandle();
  // any spinner or emptied list during what follows
  await page.evaluate(() => {
    const seen: string[] = ((window as any).__blank = []);
    const list = document.querySelector("[data-testid=items-list]")!;
    new MutationObserver(() => {
      if (list.querySelector(".tk-empty")) seen.push(list.textContent ?? "");
    }).observe(list, { childList: true, subtree: true });
  });
  // the bot starts and stops work elsewhere (any status event of the shown bot)
  await mock("mock.emit", { events: [{ event: "bot.status", bot: "kami", status: "online", running: true }] });
  await mock("mock.emit", { events: [{ event: "bot.status", bot: "kami", status: "online", running: false }] });
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => (window as any).__blank), "the list blanked to a spinner").toEqual([]);
  expect(await held!.evaluate((el) => el.isConnected), "the list was drawn again from nothing").toBe(true);
  await expect(page.getByTestId("items-page"), "the open item closed by itself").toBeVisible();
});

test("Settings bot page: Read again keeps the persona and memory on screen (no spinner flash)", async ({ page }) => {
  await openKami(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("bp-soul-text")).toBeVisible();
  const soul = await page.getByTestId("bp-soul-text").elementHandle();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=bot-sections]")!;
    new MutationObserver(() => {
      const n = root.querySelectorAll("[data-testid=bp-persona] .bp-empty, [data-testid=bp-memory] .bp-empty").length;
      if (n) seen.push(n);
    }).observe(root, { childList: true, subtree: true });
  });
  await page.getByTestId("bp-refresh").click();
  await expect(page.getByTestId("bp-refresh")).toBeEnabled();
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => (window as any).__spin), "persona/memory blanked to a spinner").toEqual([]);
  expect(await soul!.evaluate((el) => el.isConnected), "the persona was drawn again from nothing").toBe(true);
});

test("Where to reply: Reload keeps the routes list on screen while it reads (no spinner flash)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-friren")).toBeVisible();
  await page.getByTestId("bot-friren").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-routes")).toBeVisible();
  const list = await page.getByTestId("wr-routes").elementHandle();
  // a write refused because the routes changed meanwhile: the error offers Reload
  await page.getByTestId("wr-assign").click();
  await page.getByTestId("wr-channel").selectOption("link");
  await page.getByTestId("wr-link").fill("https://discord.com/channels/1100000000000000001/1100000000000000077");
  await mock("mock.routesTouch");
  await page.getByTestId("wr-confirm").click();
  await expect(page.getByTestId("wr-changed")).toBeVisible();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=bp-where]")!;
    new MutationObserver(() => {
      if (!root.querySelector("[data-testid=wr-routes]")) seen.push(1);
    }).observe(root, { childList: true, subtree: true });
  });
  await page.getByTestId("wr-reload").click();
  await expect(page.getByTestId("wr-changed")).toHaveCount(0);
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => (window as any).__spin), "the routes list blanked to a spinner").toEqual([]);
  expect(await list!.evaluate((el) => el.isConnected), "the routes list was drawn again from nothing").toBe(true);
});

test("a run node's open chat keeps its rows when the node finishes (no Loading… flash)", async ({ page }) => {
  await mock("mock.demo");
  await page.setViewportSize({ width: 1440, height: 900 });
  await openKami(page);
  await page.getByTestId("places").click();
  await dockPanel(page);
  await motionDone(page);
  await page.getByTestId("panel-tab-runs").click();
  const box = page.getByTestId("run-graph-box");
  await expect(box).toHaveAttribute("data-run", DEMO_RUN);
  const node = box.locator('[data-testid="run-node"][data-node="contrast"]');
  await expect(node).toHaveAttribute("data-state", "running");
  await node.click();
  const chat = page.getByTestId("run-session").getByTestId("agent-chat");
  await expect(chat.getByTestId("agent-chat-timeline")).toBeVisible();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=run-session] [data-testid=agent-chat-body]")!;
    new MutationObserver(() => {
      if (!root.querySelector("[data-testid=agent-chat-timeline]")) seen.push(1);
    }).observe(root, { childList: true, subtree: true });
  });
  // the node ends while its chat is open: the drawer's running flag flips
  await mock("mock.runNode", { bot: "kami", run: DEMO_RUN, node: "contrast", state: "done" });
  await expect(node).toHaveAttribute("data-state", "done", { timeout: 8000 });
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => (window as any).__spin), "the chat blanked to Loading…").toEqual([]);
  await expect(chat.getByTestId("agent-chat-timeline")).toBeVisible();
});

/** Holds the replies of the given ops until the test releases them, one by one, in any order. */
async function holdReplies(page: Page, ops: string[]) {
  const held: { op: string; key: string; ready: boolean; release: () => void }[] = [];
  await page.routeWebSocket(`ws://127.0.0.1:${process.env.OMHER_MOCK_PORT}/**`, (client) => {
    const server = client.connectToServer();
    const byId = new Map<string, (typeof held)[number]>();
    client.onMessage((m) => {
      const j = JSON.parse(String(m));
      if (ops.includes(j.op)) {
        const h = { op: j.op, key: j.node ?? j.bot, ready: false, release: () => undefined };
        byId.set(j.id, h);
        held.push(h);
      }
      server.send(m);
    });
    server.onMessage((m) => {
      const j = JSON.parse(String(m));
      const h = byId.get(j.id);
      if (!h) return client.send(m);
      byId.delete(j.id);
      h.release = () => client.send(m);
      h.ready = true;
    });
  });
  return async (op: string, key: string, index = 0) => {
    const find = () => held.filter((h) => h.op === op && h.key === key)[index];
    await expect.poll(() => find()?.ready).toBe(true);
    return find();
  };
}

test("Items: a late reply for the bot no longer picked never replaces the picked bot's list", async ({ page }) => {
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
  const reply = await holdReplies(page, ["kanban.list"]);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  for (const id of ["tasks-open", "tasks-scope-items"]) await page.getByTestId(id).click();
  const chip = page.getByTestId("items-bot");
  const pick = async (name: string) => {
    await chip.click();
    await page.getByTestId(`items-bot-${name}`).click();
  };
  const kami1 = await reply("kanban.list", "kami");
  await pick("friren");
  const friren1 = await reply("kanban.list", "friren");
  // Kami's read lands while Friren is picked: dropped
  kami1.release();
  await page.waitForTimeout(300);
  await expect(chip).toHaveText("Friren");
  await expect(page.getByTestId("items-row-t_f278fe85"), "Kami's rows under Friren").toHaveCount(0);
  // back on Kami, its new read lands, then Friren's old (empty) one: Kami's board stays
  await pick("kami");
  const kami2 = await reply("kanban.list", "kami", 1);
  kami2.release();
  await expect(page.getByTestId("items-row-t_f278fe85")).toBeVisible();
  friren1.release();
  await page.waitForTimeout(300);
  await expect(chip).toHaveText("Kami");
  await expect(page.getByTestId("items-none"), "Friren's empty list under Kami").toHaveCount(0);
  await expect(page.getByTestId("items-row-t_f278fe85")).toBeVisible();
});

/** AgentChat drawn on its own in the page, with a `read` the test answers by hand (window.qaAgent). */
async function agentChatByHand(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.evaluate(async () => {
    // through Vite's module graph (e2e/agent-chat-harness.ts), never node_modules/.vite/deps: those exist only once
    // Vite has optimized, and a cold CI runner fetched them before they were written
    const harness = "/e2e/agent-chat-harness.ts";
    const { AgentChat, createElement: h, createRoot, flushSync } = await import(/* @vite-ignore */ harness);
    const agent = { AgentChat };
    const box = document.createElement("div");
    box.id = "qa-agent";
    document.body.append(box);
    const root = createRoot(box);
    const pending: { target: { ref: string }; resolve: (v: unknown) => void; reject: (e: unknown) => void }[] = [];
    // what was on screen when each read started (the commit that asked for it)
    const atRead: { target: string; crumb: string | null; replyA: boolean }[] = [];
    const read = (_bot: string, target: { ref: string }) =>
      new Promise((resolve, reject) => {
        atRead.push({
          target: target.ref,
          crumb: box.querySelector("[data-testid=agent-chat-crumb-current]")?.textContent ?? null,
          replyA: !!box.textContent?.includes("Reply from A"),
        });
        pending.push({ target, resolve, reject });
      });
    const session = (id: string) => ({
      session: { state: "done", kind: "claude", model: "claude-sonnet-4", prompt: "", steps: [], children: [], items: [{ type: "assistant", text: `Reply from ${id}` }], answer: "" },
    });
    const mount = (title: string, running = false, extra: Record<string, unknown> = {}) =>
      flushSync(() => root.render(h(agent.AgentChat, { bot: "kami", title, target: { ref: title }, read, running, ...extra })));
    Object.assign(window, { qaAgent: { pending, atRead, session, mount } });
    mount("A");
  });
  return { q: (f: string) => page.evaluate(f), box: page.locator("#qa-agent") };
}

test("a node's chat drops its error once the same session reads fine again", async ({ page }) => {
  const { q, box } = await agentChatByHand(page);
  await expect.poll(() => q("qaAgent.pending.length")).toBe(1);
  await q('qaAgent.pending[0].reject(Error("bridge went away"))');
  await expect(box.getByTestId("agent-chat-error")).toContainText("bridge went away");
  // the node's running flag flips: the same session is read again, and this time it answers
  await q('qaAgent.mount("A", true)');
  await expect.poll(() => q("qaAgent.pending.length")).toBe(2);
  await q('qaAgent.pending[1].resolve(qaAgent.session("A"))');
  await expect(box.getByText("Reply from A", { exact: true })).toBeVisible();
  await expect(box.getByTestId("agent-chat-error"), "the old error stayed beside the fresh session").toHaveCount(0);
});

test("a node's chat never draws the previous node's transcript under the new node's name", async ({ page }) => {
  const { q, box } = await agentChatByHand(page);
  await expect.poll(() => q("qaAgent.pending.length")).toBe(1);
  await q('qaAgent.pending[0].resolve(qaAgent.session("A"))');
  await expect(box.getByText("Reply from A", { exact: true })).toBeVisible();
  await q('qaAgent.mount("B")');
  await expect.poll(() => q('qaAgent.pending.filter((p) => p.target.ref === "B").length')).toBe(1);
  const atB = await q('qaAgent.atRead.find((r) => r.target === "B")');
  expect(atB, "B's heading was committed with A's reply in the body").toEqual({ target: "B", crumb: "B", replyA: false });
  await expect(box.getByTestId("agent-chat-crumb-current")).toHaveText("B");
  await expect(box.getByText("Reply from A", { exact: true })).toHaveCount(0);
  // back to A: B's late answer is dropped, A's own lands
  await q('qaAgent.mount("A")');
  await expect.poll(() => q('qaAgent.pending.filter((p) => p.target.ref === "A").length')).toBe(2);
  const atA = await q('qaAgent.atRead.filter((r) => r.target === "A").at(-1)');
  expect(atA, "A's heading was committed before its own read").toEqual({ target: "A", crumb: "A", replyA: false });
  await q('qaAgent.pending.find((p) => p.target.ref === "B").resolve(qaAgent.session("B"))');
  await q('qaAgent.pending.filter((p) => p.target.ref === "A").at(-1).resolve(qaAgent.session("A"))');
  await expect(box.getByText("Reply from A", { exact: true })).toBeVisible();
  await expect(box.getByText("Reply from B", { exact: true })).toHaveCount(0);
});

test("a linked Claude folder names the link while idle and while working, while an empty file keeps Nothing here yet", async ({ page }) => {
  const shots = process.env.OMHER_SHOTS || process.env.OMHER_SHOTS_DIR || "";
  const { q, box } = await agentChatByHand(page);
  await box.evaluate((el) => {
    el.style.cssText = "position:fixed;inset:48px 24px auto 24px;z-index:99;padding:16px 20px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);max-width:640px;";
  });
  await expect.poll(() => q("qaAgent.pending.length")).toBe(1);

  // 1. Linked folder while idle
  await q('qaAgent.mount("claude:proj/s1", false, { own: true, busy: false })');
  await expect.poll(() => q('qaAgent.pending.filter((p) => p.target.ref === "claude:proj/s1").length')).toBe(1);
  await q('qaAgent.pending.find((p) => p.target.ref === "claude:proj/s1").resolve({ session: null, why: "linked" })');
  const notice = box.getByTestId("agent-chat-none");
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("data-why", "linked");
  await expect(notice).toContainText("link");
  await expect(notice).not.toContainText("Nothing here yet");
  if (shots) {
    mkdirSync(shots, { recursive: true });
    await box.screenshot({ path: join(shots, "linked-idle.png") });
  }

  // 2. Linked folder stays visible while the agent is working
  await q('qaAgent.mount("claude:proj/s1", true, { own: true, busy: true })');
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("data-why", "linked");
  await expect(box.getByTestId("term-live-activity")).toBeVisible();
  if (shots) {
    await box.screenshot({ path: join(shots, "linked-working.png") });
  }

  // 3. Fallback RPC error code="linked" while working renders the same notice, not a raw error
  await q('qaAgent.mount("claude:proj/s2", true, { own: true, busy: true })');
  await expect.poll(() => q('qaAgent.pending.filter((p) => p.target.ref === "claude:proj/s2").length')).toBe(1);
  await q('qaAgent.pending.find((p) => p.target.ref === "claude:proj/s2").reject({ code: "linked", message: "linked" })');
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("data-why", "linked");
  await expect(box.getByTestId("agent-chat-error")).toHaveCount(0);

  // 4. Empty conversation with no file yet keeps tchat.empty
  await q('qaAgent.mount("claude:proj/s3", false, { own: true, busy: false })');
  await expect.poll(() => q('qaAgent.pending.filter((p) => p.target.ref === "claude:proj/s3").length')).toBe(1);
  await q('qaAgent.pending.find((p) => p.target.ref === "claude:proj/s3").resolve({ session: null })');
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("data-why", "empty");
  await expect(notice).toContainText("Nothing here yet");
});

const gapBelow = (page: Page) => tl(page).evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop);
const streamText = (word: string, n: number) => Array.from({ length: n }, (_, i) => `${word} paragraph ${i} is long enough to make the answer grow.`).join("\n\n");

test("a click at the bottom while the answer streams keeps following the stream once the click's hold ends", async ({ page }) => {
  await finishedTurn(page, 1, "First turn complete.");
  // a second turn starts; the person stays at the bottom and opens the last turn's one-step activity
  await mock("mock.emit", { events: [{ event: "turn.start", bot: "kami" }] });
  await expect(tl(page).getByTestId("typing")).toBeVisible();
  await expect.poll(() => gapBelow(page)).toBeLessThan(3);
  const toggle = tl(page).getByTestId("activity-toggle").last();
  const before = (await toggle.boundingBox())!;
  await toggle.click();
  const after = (await toggle.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked line moved away from the pointer").toBeLessThanOrEqual(2);
  // the answer streams in while the click holds the view
  await mock("mock.emit", { events: [{ event: "delta", bot: "kami", text: streamText("Streaming", 40) }] });
  await expect(tl(page).getByText("Streaming paragraph 38", { exact: false })).toBeAttached();
  // the hold ends: the view is back at the bottom by itself, and stays there as more streams in
  await expect.poll(() => gapBelow(page), { timeout: 4000 }).toBeLessThan(3);
  await mock("mock.emit", { events: [{ event: "delta", bot: "kami", text: "\n\nOne more paragraph after the hold ended.\n\n" }] });
  await expect(tl(page).getByText("One more paragraph after the hold ended.", { exact: false })).toBeAttached();
  await expect.poll(() => gapBelow(page)).toBeLessThan(3);
  // a click and a jump to the bottom in one go, then a delta inside the new hold: the view ends at the bottom
  await tl(page).evaluate((el) => {
    const t = [...el.querySelectorAll<HTMLElement>("[data-testid=activity-toggle]")].at(-1)!;
    t.click();
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
  });
  await mock("mock.emit", { events: [{ event: "delta", bot: "kami", text: "\n\nAfter the jump the answer still streams.\n\n" }] });
  await expect(tl(page).getByText("After the jump the answer still streams.", { exact: false })).toBeAttached();
  await page.waitForTimeout(1300);
  expect(await gapBelow(page), "the stream was left below the view after the hold").toBeLessThan(3);
});

test("a live work log leaves space above the composer and stays put through open and close", async ({ page }) => {
  await mock("mock.manual", { bot: "kami" });
  await openKami(page);
  const input = page.getByTestId("composer");
  await input.fill(LONG);
  await input.press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  const events: Record<string, unknown>[] = [];
  for (const name of ["web_search", "read_file", "patch"]) {
    events.push({ event: "tool.start", bot: "kami", name, tool_id: name, detail: "project" },
      { event: "tool.end", bot: "kami", name, tool_id: name, ok: true });
  }
  events.push({ event: "tool.start", bot: "kami", name: "terminal", tool_id: "cmd", detail: "pnpm test" });
  await mock("mock.emit", { events });
  const live = tl(page).locator('[data-testid="activity"][data-state="live"]');
  const toggle = live.getByTestId("activity-toggle");
  await expect(live.getByTestId("activity-recent")).toHaveCount(2);
  await expect.poll(() => gapBelow(page)).toBeLessThan(3);
  await expect.poll(() => tl(page).evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  const before = (await toggle.boundingBox())!;
  const composer = (await page.locator(".composer-stage").first().boundingBox())!;
  expect(composer.y - before.y - before.height).toBeGreaterThanOrEqual(64);
  for (const expanded of [true, false]) {
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", String(expanded));
    // Include the deferred scroll catch-up at the end of the one-second hold.
    await page.waitForTimeout(1150);
    expect(Math.abs((await toggle.boundingBox())!.y - before.y)).toBeLessThanOrEqual(2);
    if (expanded) await expect(live.getByTestId("activity-details")).toBeInViewport();
  }
  await expect.poll(() => gapBelow(page)).toBeLessThan(3);
});
