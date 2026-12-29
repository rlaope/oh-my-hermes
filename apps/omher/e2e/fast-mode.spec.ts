import { expect, test } from "@playwright/test";
import { join } from "node:path";

const MOCK = String(process.env.OMHER_MOCK_PORT || 5308);
const mockWs = (url: URL) => url.port === MOCK;

async function mock(op: string, params = {}) {
  const socket = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  try {
    return await new Promise<{ threads: string[] }>((resolve, reject) => {
      socket.onerror = () => reject(new Error("mock unavailable"));
      socket.onopen = () => socket.send(JSON.stringify({ id: "speed", op, ...params }));
      socket.onmessage = (msg) => {
        const reply = JSON.parse(String(msg.data));
        if (reply.id === "speed") reply.ok ? resolve(reply.result) : reject(new Error(op));
      };
    });
  } finally {
    socket.close();
  }
}

test.beforeEach(async () => { await mock("mock.reset"); });

test("session speed in the real model picker: explicit only, confirmed both ways", async ({ page }) => {
  let value = "normal";
  const writes: string[] = [];
  await page.routeWebSocket(mockWs, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((frame) => {
      const req = JSON.parse(String(frame));
      if (req.op !== "chat.speed") return server.send(frame);
      expect(req.bot).toBe("kami");
      expect(req.session).toBeUndefined();
      if (req.value) {
        expect(req.ticket).toBe("offer");
        writes.push(req.value);
        value = req.value;
      }
      ws.send(JSON.stringify({ id: req.id, ok: true, result: { value, options: ["normal", "fast"], ticket: "offer" } }));
    });
  });
  await page.goto("/");
  await page.getByTestId("model-pill").click();
  const pop = page.getByTestId("model-pop");
  const speed = pop.getByTestId("speed-seg");
  const selected = speed.locator('[aria-checked="true"]');
  await expect(selected).toHaveText("Normal");
  await expect(pop).toContainText("may cost more");
  expect(writes).toEqual([]);
  const reasoning = pop.getByTestId("reasoning-seg").locator('[aria-checked="true"]');
  const effort = await reasoning.textContent();
  for (const choice of ["Fast", "Normal"]) {
    if (process.env.OMHER_SHOTS) await pop.screenshot({ path: join(process.env.OMHER_SHOTS, `${value}.png`) });
    await speed.getByRole("radio", { name: choice, exact: true }).click();
    await expect(selected).toHaveText(choice);
    await expect(reasoning).toHaveText(effort!);
  }
  expect(writes).toEqual(["fast", "normal"]);
});

test("a thread keeps its existing tier and a refusal never selects Fast", async ({ page }) => {
  const { threads: [id] } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Topic", ago: 60 }] });
  const writes: string[] = [];
  await page.routeWebSocket(mockWs, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((frame) => {
      const req = JSON.parse(String(frame));
      if (req.op !== "chat.speed") return server.send(frame);
      expect(req.session).toBe(id);
      expect(req.expected).toBe(id);
      if (req.value) {
        writes.push(req.value);
        ws.send(JSON.stringify({ id: req.id, ok: false, error: { code: "refused", message: "private diagnostic" } }));
      } else {
        const result = { value: "cold", options: ["normal", "fast", "auto", "cold"], ticket: "thread" };
        ws.send(JSON.stringify({ id: req.id, ok: true, result }));
      }
    });
  });
  await page.goto("/");
  await page.getByTestId(`thread-row-${id}`).click();
  await page.getByTestId("thread-chat").getByTestId("model-pill").click();
  const speed = page.getByTestId("speed-seg");
  await expect(speed.locator('[aria-checked="true"]')).toHaveText("Cold");
  await expect(speed.getByRole("radio")).toHaveCount(4);
  expect(writes).toEqual([]);
  await speed.getByRole("radio", { name: "Fast" }).click();
  await expect(page.getByTestId("model-pop")).toContainText("Speed not confirmed");
  await expect(speed).toHaveCount(0);
  await expect(page.getByText("private diagnostic")).toHaveCount(0);
  expect(writes).toEqual(["fast"]);
});

test("late menu from a previous model cannot enable an unsupported route", async ({ page }) => {
  let release: (() => void) | undefined;
  let unsupported = false;
  await page.routeWebSocket(mockWs, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((frame) => {
      const req = JSON.parse(String(frame));
      if (req.op !== "chat.speed") return server.send(frame);
      expect(req.value).toBeUndefined();
      if (req.model === "gpt-6.1-terra") {
        unsupported = true;
        ws.send(JSON.stringify({ id: req.id, ok: true, result: { value: "normal", options: [] } }));
      } else {
        const result = { value: "fast", options: ["normal", "fast"], ticket: "old" };
        release = () => ws.send(JSON.stringify({ id: req.id, ok: true, result }));
      }
    });
  });
  await page.goto("/");
  await page.getByTestId("model-pill").click();
  await expect.poll(() => !!release).toBe(true);
  await page.getByTestId("model-search").fill("terra");
  await page.keyboard.press("Enter");
  await expect.poll(() => unsupported).toBe(true);
  release!();
  await page.getByTestId("reasoning-seg").getByRole("radio", { name: "low", exact: true }).click();
  await expect(page.getByTestId("reasoning-label")).toHaveText("low");
  await expect(page.getByTestId("speed-seg")).toHaveCount(0);
});
