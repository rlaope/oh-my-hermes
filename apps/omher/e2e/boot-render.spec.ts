// What a boot and a bot switch must not draw: the chat pane's empty line while the bot list is still out, "No
// routines" while the new bot's list is still out, the sidebar's lower half one frame behind the bot list, the look
// attributes one at a time, and a duplicate-key warning in the keyboard list. Each test fails if its flash or jump
// comes back.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
}
async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the chat pane says nothing while the bot list is still out", async ({ page }) => {
  // every line that pane can show is wrong for the frames before `bots.list` is back ("Hermes has no bot yet" while
  // the bots are on their way, "Connecting to Hermes…" after the bridge is already open), so it draws nothing
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as Record<string, unknown>).__empty = seen;
    const note = () => {
      const e = document.querySelector("[data-testid=chat-empty]");
      const s = e?.textContent ?? "";
      if (e && !seen.includes(s)) seen.push(s);
    };
    new MutationObserver(note).observe(document, { childList: true, subtree: true });
  });
  await open(page);
  expect(await page.evaluate(() => (window as unknown as { __empty: string[] }).__empty)).toEqual([]);
});

test("a launch whose hello fails is not a blank chat pane", async ({ page }) => {
  // the pane draws nothing only while the bot list is on its way: a hello that fails before bots.list leaves a line
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op === "hello") ws.send(JSON.stringify({ id: msg.id, ok: false, error: { code: "boom", message: "hello failed" } }));
      else server.send(raw);
    });
    server.onMessage((raw) => ws.send(raw));
  });
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 5000 });
  expect((await page.getByTestId("chat-empty").textContent())?.trim()).not.toBe("");
});

test("a bot list that never answers is not a blank chat pane for long", async ({ page }) => {
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op !== "bots.list") server.send(raw); // bots.list is swallowed: no answer ever
    });
    server.onMessage((raw) => ws.send(raw));
  });
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 5000 });
});

test("switching bots does not say 'No routines' while the new bot's list is out", async ({ page }) => {
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const server = ws.connectToServer();
    const ops = new Map<string, string>();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      ops.set(msg.id, msg.op);
      server.send(raw);
    });
    server.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      // the new bot's routines are 400 ms out
      if (ops.get(msg.id) === "routines.list") {
        setTimeout(() => ws.send(raw), 400);
        return;
      }
      ws.send(raw);
    });
  });
  await open(page);
  await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("bot-row-friren").click();
  const sec = page.getByTestId("routines-sec");
  // nothing about routines while the list is out: no rows, no "No routines", no count of 0
  await expect(page.getByTestId("routine-list")).toHaveCount(0);
  await expect(page.locator(".ew-empty")).toHaveCount(0);
  await expect(sec.locator("span")).toHaveCount(0);
  // and once it is back, the count is there
  await expect(sec.locator("span")).toHaveCount(1);
});

test("the bot list is never cut: its height follows its rows in the frame they arrive", async ({ page }) => {
  await page.addInitScript(() => {
    const st = { worst: 0 };
    (window as unknown as Record<string, unknown>).__cut = st;
    const tick = () => {
      const list = document.querySelector(".bot-list");
      // the moment the rows are in the list, the split must already have given it room for them: a frame of rows
      // cut off under the first-run hint's height is what pushed everything below down a moment later
      if (list && list.querySelectorAll(".bot").length > 0) st.worst = Math.max(st.worst, list.scrollHeight - list.clientHeight);
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await open(page);
  expect(await page.evaluate(() => (window as unknown as { __cut: { worst: number } }).__cut.worst)).toBeLessThan(2);
});

test("the look is on <html> all at once, before the app's own modules set it", async ({ page }) => {
  await page.addInitScript(() => {
    const seen: { keys: string[] }[] = [];
    (window as unknown as Record<string, unknown>).__look = seen;
    const attrs = ["data-theme", "data-palette", "data-bubbles", "data-text"];
    new MutationObserver(() => {
      const d = document.documentElement.dataset;
      seen.push({ keys: ["theme", "palette", "bubbles", "text"].filter((k) => k in d) });
    }).observe(document, { attributes: true, subtree: true, attributeFilter: attrs });
  });
  await open(page);
  const seen = await page.evaluate(() => (window as unknown as { __look: { keys: string[] }[] }).__look);
  expect(seen.length).toBeGreaterThan(0);
  // the first write carries all four (the theme used to land 30 ms before the rest)
  expect(seen[0]!.keys).toEqual(["theme", "palette", "bubbles", "text"]);
});

test("the keyboard list warns about no duplicate key", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  await open(page);
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await expect(page.getByTestId("shortcuts")).toBeVisible();
  // ⌘K searches everywhere and clears a terminal on macOS: two rows, one key, two different rows
  expect(errors.filter((e) => /same key/.test(e))).toEqual([]);
});

test("closing a running session: Stop does not read as the same button as Cancel", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__omherMockAgents = ["claude", "codex", "omh", "grok"];
    w.__omherPickFolder = "/home/you/code/web-app";
  });
  await open(page);
  await page.getByTestId("session-new").click();
  await page.waitForTimeout(350);
  await page.getByTestId("session-folder").click();
  await page.waitForTimeout(350);
  await page.getByTestId("session-choose").click();
  await page.waitForTimeout(350);
  await page.getByTestId("session-agent-grok").click();
  await page.getByTestId("terminal").waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  // the close button lives inside the session's own row and only shows on hover
  const row = page.locator('.ss-row.tr').filter({ has: page.locator('button.ss-open[aria-current="true"]') });
  await row.hover();
  await row.getByTestId("session-close").click();
  await expect(page.getByTestId("session-stop")).toBeVisible();
  const st = await page.evaluate(() => {
    const read = (el: Element | null) => {
      if (!el) return null;
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return { bg: cs.backgroundColor, color: cs.color, shadow: cs.boxShadow, h: Math.round(r.height), radius: cs.borderRadius, size: cs.fontSize };
    };
    const stop = document.querySelector("[data-testid=session-stop]");
    return { stop: read(stop), cancel: read(stop?.previousElementSibling ?? null) };
  });
  expect(st.cancel).not.toBeNull();
  // Stop ends the session: it is not the same fill and label colour as the Cancel next to it
  expect(st.stop!.bg).not.toBe(st.cancel!.bg);
  expect(st.stop!.color).not.toBe(st.cancel!.color);
  // and it is the same button otherwise: same height, radius and size (small radius, 11.5 px)
  expect(st.stop!.h).toBe(st.cancel!.h);
  expect(st.stop!.radius).toBe(st.cancel!.radius);
  expect(st.stop!.size).toBe(st.cancel!.size);
});
