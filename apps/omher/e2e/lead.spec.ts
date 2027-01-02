import { expect as baseExpect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const expect = baseExpect.configure({ timeout: 20_000 });
const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "kv1") res(msg);
    };
    ws.send(JSON.stringify({ id: "kv1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name), animations: "disabled" });
}

async function start(page: Page, threadIds?: string[], emptyBot?: string) {
  await mock("mock.reset");
  if (emptyBot) await mock("mock.clearHistory", { bot: emptyBot });
  const seeded = await mock("mock.threads", { bot: "default", threads: ["Web review", "Style fixes", "Lint"].map(title => ({ title, cwd: "/home/me/web" })) });
  if (threadIds) threadIds.push(...seeded.threads);
  await mock("mock.projects", { bot: "default", projects: [{ id: "web", name: "Web project", path: "/home/me/web", folders: ["/home/me/web"] }] });
  await mock("mock.roomSeed", { room_id: "room-work", name: "Release Triage", members: ["kami", "friren"] });
  const now = Math.floor(Date.now() / 1000);
  await mock("mock.board", { board: { state: "ok", board: "web", tasks: [
    { id: "t_1a2b3c0d", assignee: "default", title: "Choose staging", status: "blocked", block_kind: "needs_input", block_reason: "Which region?", updated_at: now },
    ...["Docs", "Screenshots"].map((title, i) => ({ id: `t_1a2b3c0${i}`, title, assignee: "kami", status: "done", completed_at: now - i * 60 })),
  ] } });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("layout-view-seg").getByRole("radio", { name: "Lead", exact: true }).click();
  await page.getByTestId("lead-home").click();
  const chat = page.getByTestId("lead-chat");
  await expect(chat.getByTestId("composer")).toBeVisible();
  return chat;
}

test("lead holds the same draft, stream and scroll through navigation; Escape closes before stop", async ({ page }) => {
  const chat = await start(page);
  const draft = chat.getByTestId("composer");
  const original = await draft.elementHandle();
  const events = Array.from({ length: 25 }, (_, i) => ({ event: "message", id: `log-${i}`, text: `Report ${i}`, bot: "default" }));
  await mock("mock.emit", { events: [...events, { event: "turn.start", bot: "default" }, { event: "delta", bot: "default", text: "Reviewing changes.\n" }] });
  await expect(chat.getByText("Reviewing changes.", { exact: false }).first()).toBeAttached();
  await draft.fill("Hold this draft");
  const log = chat.getByTestId("timeline");
  await log.evaluate(el => { el.scrollTop = 150; });
  await expect.poll(() => log.evaluate(el => el.scrollTop)).toBe(150);
  const peek = page.getByTestId("lead-peek");
  for (const title of ["Web review", "Style fixes", "Lint"]) {
    await page.getByTestId("lead-list").getByText(title, { exact: true }).click();
    await expect(peek.getByTestId("thread-title")).toHaveText(title);
    await expect(draft).toHaveValue("Hold this draft");
    if (title === "Web review") {
      await peek.getByTestId("model-pill").click();
      await expect(page.locator(".ui-pop").first()).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(page.locator(".ui-pop")).toHaveCount(0);
      await expect(peek).toBeVisible();
      await shot(page, "lead-thread.png");
    }
  }
  await page.getByTestId("lead-list").getByText("Web project", { exact: true }).click();
  await expect(peek.getByTestId("space-page")).toBeVisible();
  await shot(page, "lead-space.png");
  await page.keyboard.press("Escape");
  await expect(peek).toHaveCount(0);
  await expect(draft).toBeFocused();
  expect(await original!.evaluate(el => el.isConnected)).toBe(true);
  await expect.poll(() => log.evaluate(el => el.scrollTop)).toBe(150);
  await expect(draft).toHaveValue("Hold this draft");
  await mock("mock.emit", { events: [{ event: "delta", bot: "default", text: "Stream continued.\n" }] });
  await expect(chat.getByText("Stream continued.", { exact: false }).first()).toBeAttached();
  await draft.clear();
  await expect(chat.getByTestId("stop")).toBeVisible();
  expect(await calls("chat.interrupt")).toHaveLength(0);
  await page.keyboard.press("Escape");
  await expect.poll(async () => (await calls("chat.interrupt")).length).toBe(1);
});

test("board recap, tracking and a human-authored answer", async ({ page }) => {
  const chat = await start(page);
  const digest = chat.getByTestId("lead-digest");
  const brief = chat.getByTestId("lead-brief");
  const peek = page.getByTestId("lead-peek");
  await expect(brief).toContainText("Which region?");
  await expect(page.getByTestId("lead-list").getByText("Choose staging")).toBeVisible();
  await expect(digest).toContainText("2 updates");
  await digest.locator("summary").click();
  await digest.getByText("Docs", { exact: true }).click();
  await expect(peek.getByTestId("lead-board")).toContainText("t_1a2b3c00");
  await page.keyboard.press("Escape");
  await brief.getByRole("button", { name: /Peek lane/ }).click();
  await expect(peek).toContainText("Which region?");
  for (const colorScheme of ["dark", "light"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
    expect(await chat.evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual((await peek.boundingBox())!.x + 1);
    const contrast = await brief.locator("p").evaluate(el => {
      const luminance = (color: string) => {
        const [r, g, b] = color.match(/\d+/g)!.map(x => Number(x) / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
        return r * .2126 + g * .7152 + b * .0722;
      };
      let surface: Element = el;
      while (surface.parentElement && getComputedStyle(surface).backgroundColor === "rgba(0, 0, 0, 0)") surface = surface.parentElement;
      const bg = luminance(getComputedStyle(surface).backgroundColor);
      const fg = luminance(getComputedStyle(el).color);
      return (Math.max(bg, fg) + .05) / (Math.min(bg, fg) + .05);
    });
    expect(contrast).toBeGreaterThanOrEqual(4.5);
    await shot(page, `lead-${colorScheme}.png`);
  }
  await peek.getByRole("button", { name: "Close", exact: true }).click();
  const bot = page.getByTestId("bot-kami").locator("..");
  await bot.getByRole("button", { name: "Stop tracking" }).click();
  await expect(bot).toContainText("Not tracked");
  await expect(digest).toHaveCount(0);
  await bot.getByRole("button", { name: "Track again" }).click();
  await expect(digest).toBeVisible();
  const space = page.getByTestId("lead-list").getByText("Web project", { exact: true }).locator("../..");
  await space.getByRole("button", { name: "Stop tracking" }).click();
  await expect(brief).toHaveCount(0);
  await expect(page.getByTestId("lead-list").getByText("Choose staging")).toHaveCount(0);
  await expect(page.getByTestId("lead-strip")).not.toContainText("needs you");
  await space.getByRole("button", { name: "Track again" }).click();
  await brief.getByRole("button", { name: "Reply" }).click();
  const draft = chat.getByTestId("composer");
  await expect(draft).toHaveValue(/t_1a2b3c0d/);
  expect((await mock("mock.submits")).submits).toHaveLength(0);
  await draft.fill("t_1a2b3c0d: Use Europe");
  await chat.getByTestId("send").click();
  await expect.poll(async () => (await mock("mock.submits")).submits).toMatchObject([{ bot: "default", text: "t_1a2b3c0d: Use Europe" }]);
  expect(await calls("kanban.unblock")).toHaveLength(0);
});

test("mentions, sibling sends, rooms, pin and narrow back", async ({ page }) => {
  const chat = await start(page, undefined, "friren");
  const peek = page.getByTestId("lead-peek");
  const draft = chat.getByTestId("composer");
  await draft.fill("Draft for the lead");
  await mock("mock.emit", { events: [{ event: "message", bot: "default", text: "Please check @friren", id: "mention-1" }] });
  await chat.getByTestId("mention").filter({ hasText: "@friren" }).last().click();
  await expect(peek.getByTestId("composer")).toHaveAttribute("placeholder", /@friren/);
  // a first message goes to the bot it was offered by, never to the Lead composer mounted before it
  const lead = await draft.inputValue();
  await peek.getByTestId("chat-starters").getByRole("button").first().click();
  await expect(peek.getByTestId("composer")).toBeFocused();
  await expect(peek.getByTestId("composer")).toHaveValue("What can you help me with?");
  await expect(draft).toHaveValue(lead);
  await peek.getByTestId("composer").fill("Sibling only");
  await peek.getByTestId("send").click();
  await expect.poll(async () => (await mock("mock.submits")).submits).toMatchObject([{ bot: "friren", text: "Sibling only" }]);
  await expect(draft).toHaveValue("Draft for the lead");
  await page.getByTestId("side-room-room-work").click();
  await expect(peek.getByTestId("rooms-page")).toContainText("Release Triage");
  const room = peek.getByTestId("rooms-page");
  await expect(room.getByTestId("room-narrow-chat")).toBeVisible();
  await expect(room.locator(".rm-ws-right")).toBeHidden();
  await expect(room.getByPlaceholder(/Release Triage/)).toBeVisible();
  await shot(page, "lead-room.png");
  await room.getByTestId("room-narrow-board").click();
  await expect(room.locator(".rm-ws-right")).toBeVisible();
  await room.getByTestId("room-narrow-chat").click();
  await page.getByTestId("bot-kami").click();
  await expect(peek.getByTestId("composer")).toHaveAttribute("placeholder", /@kami/);
  await peek.getByRole("button", { name: "Pin as Lead" }).click();
  await expect(peek).toHaveCount(0);
  await expect(page.getByTestId("lead-home")).toContainText("@kami");
  await page.getByTestId("bot-default").click();
  await expect(peek.getByTestId("composer")).toHaveValue("Draft for the lead");
  await page.setViewportSize({ width: 900, height: 720 });
  await expect(chat).toBeHidden();
  await expect(peek).toBeVisible();
  await shot(page, "lead-900.png");
  await page.keyboard.press("Escape");
  await expect(draft).toBeFocused();
});

test.describe("phone back", () => {
  test.use({ hasTouch: true });
  test("quiet thread updates fold and open their own lane above the draft", async ({ page }) => {
    const ids: string[] = [];
    const chat = await start(page, ids);
    const draft = chat.getByTestId("composer");
    await draft.fill("Keep this draft");
    await mock("mock.emit", { events: ids.slice(0, 2).flatMap(session => [
      { event: "process.done", bot: "default", session, state: "ok" },
      { event: "turn.start", bot: "default", session },
      { event: "turn.end", bot: "default", session, outcome: "done", quiet: true },
    ]) });
    const digest = chat.getByTestId("lead-digest");
    await expect(digest).toContainText("4 updates");
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByTestId("menu")).toBeVisible();
    await digest.locator("summary").click();
    await digest.getByText("Style fixes", { exact: true }).click();
    const peek = page.getByTestId("lead-peek");
    await expect(peek.getByTestId("thread-title")).toHaveText("Style fixes");
    await expect(chat).toBeHidden();
    await shot(page, "lead-390.png");
    await page.goBack();
    await expect(peek).toHaveCount(0);
    await expect(draft).toHaveValue("Keep this draft");
  });
});
test("session YOLO targets the pinned chat and its open thread independently", async ({ page }) => {
  const writes: unknown[] = [];
  await page.routeWebSocket(url => url.port === String(MOCK), ws => {
    const server = ws.connectToServer();
    ws.onMessage(raw => {
      const { id, op, ...params } = JSON.parse(String(raw));
      if (op !== "chat.approval_mode") return server.send(raw);
      if (params.yolo !== undefined) writes.push(params);
      const result = { profile: "smart", yolo: params.yolo ?? false, conversation: `read:${params.session}` };
      ws.send(JSON.stringify({ id, ok: true, result }));
    });
  });
  const ids: string[] = [];
  const main = (await start(page, ids)).getByTestId("approval-mode");
  await expect(main).toHaveAttribute("aria-pressed", "false");
  await page.getByTestId("lead-list").getByText("Web review", { exact: true }).click();
  const thread = page.getByTestId("lead-peek").getByTestId("approval-mode");
  await expect(thread).toHaveAttribute("aria-pressed", "false");
  await main.click();
  await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
  await expect(main).toHaveAttribute("aria-pressed", "true", { timeout: 5000 });
  await expect(thread).toHaveAttribute("aria-pressed", "false");
  await thread.click();
  await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
  await expect(thread).toHaveAttribute("aria-pressed", "true");
  expect(writes).toStrictEqual([
    { bot: "default", session: "main-default", yolo: true, conversation: "read:main-default" },
    { bot: "default", session: ids[0], thread: true, yolo: true, conversation: `read:${ids[0]}` },
  ]);
});

for (const pane of ["settings", "small", "replace", "wide"] as const) {
  test(`pinned YOLO confirmation follows the visible Lead pane: ${pane}`, async ({ page }) => {
    const writes: unknown[] = [];
    let reads = 0;
    await page.routeWebSocket(url => url.port === String(MOCK), ws => {
      const server = ws.connectToServer();
      ws.onMessage(raw => {
        const { id, op, ...params } = JSON.parse(String(raw));
        if (op !== "chat.approval_mode") return server.send(raw);
        if (params.yolo !== undefined) writes.push(params);
        else if (params.session === "main-default") reads++;
        const result = { profile: "smart", yolo: params.yolo ?? false, conversation: `read:${params.session}` };
        ws.send(JSON.stringify({ id, ok: true, result }));
      });
    });
    if (pane === "small") await page.setViewportSize({ width: 900, height: 720 });
    const main = (await start(page)).getByTestId("approval-mode");
    if (pane === "replace") {
      await page.getByTestId("nav-settings").click();
      const single = page.getByRole("switch", { name: "Use a single pane" });
      await single.click();
      await expect(single).toBeChecked();
      await page.getByTestId("lead-home").click();
    }
    await expect(main).toBeVisible();
    await expect(main).toHaveAttribute("aria-pressed", "false");
    await main.click();
    const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
    await expect(dialog).toBeVisible();
    const confirmations = await main.evaluate(async (button, pane) => {
      const { getStore } = await import("/src/state/store.ts" as string);
      const { flushSync } = await import("/e2e/agent-chat-harness.ts" as string);
      const { actions } = getStore();
      const seen: { connected: boolean; inert: boolean; visibility: string }[] = [];
      const enable = document.querySelector<HTMLButtonElement>("dialog[open] .primary")!;
      enable.addEventListener("click", () => {
        flushSync(() => pane === "settings" ? actions.openSettings() : actions.setKanbanBoard(true));
        seen.push({ connected: button.isConnected, inert: !!button.closest("[inert]"), visibility: getComputedStyle(button).visibility });
      }, { once: true });
      enable.click();
      if (button.closest("[inert]")) button.click();
      return seen;
    }, pane);
    await expect(dialog).toHaveCount(0);
    const wide = pane === "wide";
    await expect(page.getByTestId("lead-peek")).toBeVisible();
    if (wide) await expect(main).toHaveAttribute("aria-pressed", "true");
    // Wait for a subsequent read on the same socket before asserting no write was sent.
    const before = reads;
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect.poll(() => reads).toBeGreaterThan(before);
    expect(writes).toStrictEqual(wide ? [
      { bot: "default", session: "main-default", yolo: true, conversation: "read:main-default" },
    ] : []);
    expect(confirmations).toEqual([{ connected: true, inert: !wide, visibility: wide ? "visible" : "hidden" }]);
  });
}