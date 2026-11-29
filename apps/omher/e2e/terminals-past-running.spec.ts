// TERMINALS + menu › Continue a conversation marks what is open now (BOUNDARY rule 30, with rule 58's answer):
// 1. a conversation a running TERMINALS row of this omher holds reads "Running" with that row's name, and picking it
//    opens that row (no second CLI on the same id);
// 2. a Claude Code conversation that Claude Code's own list says runs in another terminal (the mock host stands in for
//    the shell's mark, `running` on the conversation) reads "Running" and where, cannot be picked and starts nothing;
// 3. with no such answer nothing is said.
// Shots: OMHER_SHOTS=<dir> -> past-running.png
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const OMH = "/home/you/code/omher";
const MARIGOLD = "bbbbbbbb-1111-4222-8333-444444444444";
const AWAY = "cccccccc-1111-4222-8333-444444444444";

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: "disabled", caret: "initial" });
}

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

async function open(page: Page) {
  await page.addInitScript(
    ([folder, away, marigold]) => {
      if (!sessionStorage.getItem("__kept")) {
        for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.past.scope"]) localStorage.removeItem(k);
        sessionStorage.setItem("__kept", "1");
      }
      const w = window as unknown as Record<string, unknown>;
      w.__omherPickFolder = folder;
      w.__omherMockAgents = ["claude", "codex", "omh"];
      const now = Date.now() / 1000;
      w.__omherPastChats = [
        { agent: "claude", id: marigold, cwd: folder, title: "Remember the word MARIGOLD for later", named: false, at: now - 3 * 86_400, last: { role: "user", text: "Remember the word MARIGOLD for later", ts: 0 } },
        // Claude Code's own list holds this one: a terminal outside omher runs it
        { agent: "claude", id: away, cwd: folder, title: "Refactor the parser", named: true, at: now - 60, running: true, last: { role: "assistant", text: "Working on it.", ts: 0 } },
      ];
    },
    [OMH, AWAY, MARIGOLD] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

async function pastList(page: Page) {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  const menu = page.getByTestId("session-menu");
  await expect(menu).toBeVisible();
  await menu.getByTestId("session-folder").click();
  const recent = menu.locator(`[data-testid=session-folder-pick][title="${OMH}"]`);
  if (await recent.count()) await recent.click();
  else await menu.getByTestId("session-choose").click();
  await menu.getByTestId("session-past-claude").click();
  const past = page.getByTestId("session-past-menu");
  await expect(past.getByTestId(`session-past-row-${MARIGOLD}`)).toBeVisible();
  return past;
}

const starts = (page: Page) =>
  page.evaluate(() => ((window as unknown as { __omherSessionCalls?: { op: string; agent?: string; resume?: string }[] }).__omherSessionCalls ?? []).filter((c) => c.op === "start"));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("one running elsewhere is marked, says where and cannot be opened twice; one not running says nothing", async ({ page }) => {
  await open(page);
  const past = await pastList(page);
  const away = past.getByTestId(`session-past-row-${AWAY}`);
  await expect(away.getByTestId("session-past-running")).toHaveText("Running");
  await expect(away.getByTestId("session-past-where")).toHaveText("In another terminal · can't open twice");
  await expect(away).toHaveAttribute("title", /Running in another terminal on this computer\. It can't be opened twice\./);
  await expect(away).toHaveAttribute("aria-disabled", "true");
  await expect(away).toHaveAttribute("data-running", "elsewhere");
  const idle = past.getByTestId(`session-past-row-${MARIGOLD}`);
  await expect(idle.getByTestId("session-past-running")).toHaveCount(0);
  await expect(idle.getByTestId("session-past-said")).toHaveText("You: Remember the word MARIGOLD for later");
  await shot(page, "past-running");
  // a click and Enter do nothing: the list stays, nothing starts (aria-disabled: the click is forced past Playwright's
  // own check, as a person's click is not held back)
  await away.click({ force: true });
  await away.focus();
  await page.keyboard.press("Enter");
  await expect(past).toBeVisible();
  expect(await starts(page)).toEqual([]);
});

test("one running in a TERMINALS row here is marked with that row, and picking it opens the row", async ({ page }) => {
  await open(page);
  let past = await pastList(page);
  await past.getByTestId(`session-past-row-${MARIGOLD}`).click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", resume: MARIGOLD })]);
  const id = (await page.getByTestId("terminal").getAttribute("data-session"))!;
  // another terminal in front, then the list again
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-agent-codex").click();
  past = await pastList(page);
  const row = past.getByTestId(`session-past-row-${MARIGOLD}`);
  await expect(row.getByTestId("session-past-running")).toHaveText("Running");
  await expect(row.getByTestId("session-past-where")).toHaveText("Running in TERMINALS: Remember the word MARIGOLD for later");
  await expect(row).toHaveAttribute("data-running", "here");
  await row.click();
  await expect(page.getByTestId(`session-${id}`).locator(".ss-open")).toHaveAttribute("aria-current", "true");
  expect((await starts(page)).filter((c) => c.agent === "claude")).toHaveLength(1);
});
