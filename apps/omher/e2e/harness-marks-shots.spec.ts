// Shots of the harness marks where people see them, dark and light at 2x: the TERMINALS rows (several CLIs in the
// foreground, an unknown program among them), the Cmd+T launcher with every agent listed, and Settings › Agents.
// Opt-in: OMHER_SHOTS=<dir> OMHER_SHOT_TAG=before|after (skipped otherwise).
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const TAG = process.env.OMHER_SHOT_TAG || "after";
const AGENTS = ["claude", "codex", "grok", "opencode", "omh", "pi", "omp", "omo", "dsh", "gemini", "qwen", "kimi", "copilot", "cline", "agy"];
// foreground programs for the plain shells: harness marks the TERMINALS rows draw, and one name no row knows
const FG = ["hermes", "gemini", "kimi", "dsh", "omh", "roo", "zed-agent"];

test.skip(!SHOTS, "set OMHER_SHOTS=<dir> to take the harness mark shots");
test.use({ deviceScaleFactor: 2, viewport: { width: 1180, height: 1180 } });
test.setTimeout(120_000);

async function mock(op: string): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "x1", op }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

async function open(page: Page, theme: "dark" | "light") {
  await page.addInitScript(
    ([t, agents]) => {
      for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume"]) localStorage.removeItem(k);
      localStorage.setItem("omher.theme", t as string);
      const w = window as unknown as Record<string, unknown>;
      w.__omherPickFolder = "/home/you/code/web-app";
      w.__omherMockAgents = agents;
    },
    [theme, AGENTS] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

async function plus(page: Page) {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.waitForFunction(() => document.querySelector(".ss-pop")?.getAnimations().every((a) => a.playState !== "running"));
}

async function newTerm(page: Page, agent: string): Promise<string> {
  const before = await page.locator('[data-testid^="session-s"]').evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
  await plus(page);
  await page.getByTestId(`session-agent-${agent}`).click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  const after = await page.locator('[data-testid^="session-s"]').evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
  return after.find((x) => x && !before.includes(x) && /^session-s\d+$/.test(x))!.slice("session-".length);
}

const setFg = (page: Page, id: string, agent: string) =>
  page.evaluate(([i, a]) => (window as unknown as { __omherSessions: { setSessionFg(id: string, a: string | null): void } }).__omherSessions.setSessionFg(i, a), [id, agent] as const);

async function shot(page: Page, name: string, el: ReturnType<Page["locator"]>) {
  mkdirSync(SHOTS, { recursive: true });
  await page.mouse.move(1170, 1170);
  await page.waitForTimeout(250);
  await el.screenshot({ path: join(SHOTS, `${name}-${TAG}.png`), animations: "disabled", caret: "initial" });
}

for (const theme of ["dark", "light"] as const) {
  test(`sidebar rows (${theme})`, async ({ page }) => {
    await open(page, theme);
    for (const a of ["claude", "codex", "omo"]) await newTerm(page, a);
    for (const fg of FG) await setFg(page, await newTerm(page, "shell"), fg);
    await shot(page, `marks-sidebar-${theme}`, page.getByTestId("sidebar"));
  });

  test(`launcher (${theme})`, async ({ page }) => {
    await open(page, theme);
    await plus(page);
    const more = page.getByTestId("session-more");
    if (await more.count()) await more.click();
    await shot(page, `marks-launcher-${theme}`, page.getByTestId("session-menu"));
  });

  test(`settings agents (${theme})`, async ({ page }) => {
    await open(page, theme);
    await page.getByTestId("nav-settings").click();
    await page.getByTestId("settings-nav-agents").click();
    await expect(page.getByTestId("agents-row-cline")).toBeVisible();
    await shot(page, `marks-settings-${theme}`, page.getByTestId("agents-builtins"));
  });
}
