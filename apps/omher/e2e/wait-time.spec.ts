// How long a bot's question waits (BOUNDARY rule 123): Settings › Bots › <bot> › Work shows the time Hermes uses and sets
// one of four on a press (`clarify.limit_set`, Hermes' `config set`). An older `clarify.timeout` wins in Hermes: then the
// row says so and offers no choice. Shots (mock data): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const reply = await request(op, params);
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
/** One request to the mock bridge, answered or refused. */
async function request(op: string, params: Record<string, unknown> = {}): Promise<any> {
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
  return reply;
}

const sets = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "clarify.limit_set").map((c: any) => c.params);

/** The bot's page in Settings, at the row. */
async function row(page: Page, bot = "kami", look: { lang?: string; theme?: string } = {}) {
  await page.addInitScript(([lang, theme]) => {
    localStorage.setItem("omher.lang", lang);
    localStorage.setItem("omher.theme", theme);
  }, [look.lang ?? "en", look.theme ?? "dark"] as const);
  await page.goto("/");
  await page.getByTestId(`bot-${bot}`).click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem").filter({ hasText: /Edit bot|봇 편집|ボットを編集|编辑/ }).first().click();
  const it = page.getByTestId("wait-time");
  await it.scrollIntoViewIfNeeded();
  return it;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the time Hermes uses is shown, and a press sets another one", async ({ page }) => {
  const it = await row(page);
  await expect(it.getByRole("radio")).toHaveText(["90 sec", "5 min", "15 min", "No limit"]);
  await expect(it.getByRole("radio", { name: "90 sec" })).toBeChecked();
  expect(await sets()).toEqual([]);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByRole("radio", { name: "5 min", exact: true })).toBeDisabled(); // one change at a time
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked();
  await it.getByRole("radio", { name: "No limit" }).click();
  await expect(it.getByRole("radio", { name: "No limit" })).toBeChecked();
  await expect(it).toContainText("The bot waits until you answer or press Stop.");
  expect(await sets()).toEqual([{ bot: "kami", seconds: 900 }, { bot: "kami", seconds: 0 }]);
});

test("a time set in Hermes' config is named, and Hermes' refusal is shown with the time unchanged", async ({ page }) => {
  await mock("mock.limit", { bot: "kami", seconds: 45, fail: "managed by your organization" });
  const it = await row(page);
  await expect(it).toContainText("Now: 45 sec, set in Hermes' config");
  await expect(it.getByRole("radio", { checked: true })).toHaveCount(0);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByTestId("wait-error")).toContainText("managed by your organization");
  await expect(it.getByRole("radio", { checked: true })).toHaveCount(0);
});

test("when the time cannot be read back after a press, the old one is not shown as the time in force", async ({ page }) => {
  let broken = false;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      const f = JSON.parse(String(m));
      if (f.op === "clarify.limit_set") broken = true;
      if (broken && /^clarify\.limit/.test(f.op)) ws.send(JSON.stringify({ id: f.id, ok: false, error: { code: "unreadable", message: "could not read config.yaml" } }));
      else server.send(m);
    });
  });
  const it = await row(page);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByTestId("wait-error")).toContainText("could not read config.yaml");
  await expect(it.getByRole("radio")).toHaveCount(0);
});

test("a change cut off by a lost link: the row reads the time again once the link is back", async ({ page }) => {
  let cut = false;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      server.send(m); // the change reaches Hermes, its answer does not come back
      if (!cut && JSON.parse(String(m)).op === "clarify.limit_set") {
        cut = true;
        void ws.close();
      }
    });
  });
  const it = await row(page);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect.poll(async () => (await mock("clarify.limit", { bot: "kami" })).seconds).toBe(900);
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked({ timeout: 20_000 });
  await expect(it.getByTestId("wait-error")).toHaveCount(0);
});

test("the older entry removed in a terminal: back at the window, the row offers the choices", async ({ page }) => {
  await mock("mock.limit", { bot: "kami", seconds: 120, old: true });
  const it = await row(page);
  await expect(it.getByTestId("wait-old")).toBeVisible();
  await mock("mock.limit", { bot: "kami", seconds: 300 });
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(it.getByRole("radio", { name: "5 min", exact: true })).toBeChecked();
  await expect(it.getByTestId("wait-old")).toHaveCount(0);
  // while a change is on its way, coming back does not bring the time from before
  await it.getByRole("radio", { name: "15 min" }).click();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked();
  await page.waitForTimeout(500);
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked();
});

test("a read that began before a change does not bring back the old time after it", async ({ page }) => {
  let hold = false;
  const kept: (() => void)[] = [];
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    const reads = new Set<string>();
    ws.onMessage((m) => {
      const f = JSON.parse(String(m));
      if (hold && f.op === "clarify.limit") reads.add(f.id);
      server.send(m);
    });
    server.onMessage((m) => {
      if (reads.delete(JSON.parse(String(m)).id)) kept.push(() => ws.send(m));
      else ws.send(m);
    });
  });
  const it = await row(page);
  await expect(it.getByRole("radio", { name: "90 sec" })).toBeChecked();
  hold = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => kept.length).toBe(1);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked();
  kept[0]();
  await page.waitForTimeout(300);
  await expect(it.getByRole("radio", { name: "15 min" })).toBeChecked();
});

test("after a refused press the row shows the time as it is now", async ({ page }) => {
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      const f = JSON.parse(String(m));
      if (f.op !== "clarify.limit_set") return server.send(m);
      void mock("mock.limit", { bot: "kami", seconds: 300 }).then(() => ws.send(JSON.stringify({ id: f.id, ok: false, error: { code: "busy", message: "still saving" } })));
    });
  });
  const it = await row(page);
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByTestId("wait-error")).toContainText("still saving");
  await expect(it.getByRole("radio", { name: "5 min", exact: true })).toBeChecked();
});

test("an older clarify.timeout wins: the row says so and offers no choice, also when it was written meanwhile", async ({ page }) => {
  const it = await row(page);
  await mock("mock.limit", { bot: "kami", seconds: 120, old: true });
  await it.getByRole("radio", { name: "15 min" }).click();
  await expect(it.getByTestId("wait-old")).toContainText("clarify.timeout, is used instead: 2 min.");
  await expect(it.getByTestId("wait-old")).toContainText("hermes -p kami config unset clarify.timeout");
  await expect(it.getByRole("radio")).toHaveCount(0);
  await expect(it.getByTestId("wait-error")).toHaveCount(0);
});

for (const lang of ["en", "ko", "ja", "zh"])
  for (const theme of ["light", "dark"])
    test(`the row fits, ${lang} ${theme}`, async ({ page }) => {
      for (const old of [false, true]) {
        await mock("mock.limit", { bot: "kami", seconds: old ? 120 : 300, old });
        const it = await row(page, "kami", { lang, theme });
        await expect(old ? it.getByTestId("wait-old") : it.getByRole("radio").first()).toBeVisible();
        expect(await it.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
        if (SHOTS) {
          mkdirSync(SHOTS, { recursive: true });
          await it.screenshot({ path: join(SHOTS, `wait-${old ? "old-" : ""}${lang}-${theme}-mock.png`) });
        }
      }
    });
