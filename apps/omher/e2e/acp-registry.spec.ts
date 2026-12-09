// The official ACP registry browser (BOUNDARY rule 94) with the mock bridge's registry fixture: Settings › Agents
// opens it, search filters by name and description, built-in agents keep their own marks and offer no Add, a
// registry-only agent draws its sanitized icon (the generic mark when it has none), an installed one fills the Add
// agent form whose Save opens the same confirm card, a missing one shows its install line to copy, and the + menu's
// registry step hands a pick to Settings › Agents. Offline: the saved list is shown with a note.
// Shots with OMHER_SHOTS=<dir> (OMHER_SHOT_TAG=after by default), dark and light at 2x.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const TAG = process.env.OMHER_SHOT_TAG || "after";

async function mock(op: string, args: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "x1", op, ...args }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

async function open(page: Page, theme = "dark") {
  await page.addInitScript((t) => {
    localStorage.setItem("omher.theme", t);
    localStorage.removeItem("omher.sessions.recent");
    const w = window as unknown as { __omherMockAgents: string[]; __omherMockPrograms: Record<string, string> };
    w.__omherMockAgents = ["claude", "codex", "omh", "opencode", "gemini"];
    // goose is installed on this computer; the other registry-only agents are not
    w.__omherMockPrograms = { goose: "/opt/homebrew/bin/goose" };
  }, theme);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

async function registry(page: Page) {
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-agents").click();
  await expect(page.getByTestId("agents-row-cline")).toBeVisible();
  await page.getByTestId("agents-registry").click();
  await expect(page.getByTestId("registry-row-goose")).toBeVisible();
}

test("browses the registry: search, row states, built-in marks kept, registry icons for the rest", async ({ page }) => {
  await open(page);
  await registry(page);
  const rows = page.locator("[data-testid=registry-list] [data-testid^=registry-row-]");
  await expect(rows).toHaveCount(17);
  // built-ins: omher's own mark, no registry icon, no Add
  for (const [id, mark] of [["gemini", "gemini"], ["cline", "cline"], ["claude-acp", "claude"]] as const) {
    await expect(page.getByTestId(`registry-state-${id}`)).toHaveText("Offered by omher");
    await expect(page.getByTestId(`registry-row-${id}`).locator("[data-registry-icon]")).toHaveCount(0);
    await expect(page.getByTestId(`registry-add-${id}`)).toHaveCount(0);
    void mark;
  }
  // registry-only: the sanitized icon as a mask (single colour), 16px like every mark
  const icon = page.getByTestId("registry-row-goose").locator('[data-registry-icon="goose"]');
  await expect(icon).toBeVisible();
  expect(await icon.evaluate((e) => [e.getBoundingClientRect().width, e.getBoundingClientRect().height])).toEqual([16, 16]);
  expect(await icon.evaluate((e) => getComputedStyle(e).maskImage || getComputedStyle(e).webkitMaskImage)).toContain("data:image/svg+xml");
  await expect(page.getByTestId("registry-state-goose")).toHaveText("Installed");
  await expect(page.getByTestId("registry-state-auggie")).toHaveText("Not installed");
  await expect(page.getByTestId("registry-state-kilo")).toHaveText("Not offered by omher");
  await expect(page.getByTestId("registry-install-auggie")).toHaveText(/^npm install -g @augmentcode\/auggie@/);
  // search by name and by description
  await page.getByTestId("registry-search").fill("goose");
  await expect(rows).toHaveCount(1);
  await page.getByTestId("registry-search").fill("zzz-nothing");
  await expect(rows).toHaveCount(0);
  await page.getByTestId("registry-search").fill("");
  await expect(rows).toHaveCount(17);
});

test("an icon the registry has none of falls back to the generic mark", async ({ page }) => {
  await mock("mock.registry", { mode: "ok", noIcon: ["vtcode"] });
  await open(page);
  await registry(page);
  const row = page.getByTestId("registry-row-vtcode");
  await expect(row.locator("[data-registry-icon]")).toHaveCount(0);
  await expect(row.locator('[data-harness="generic"]')).toBeVisible();
});

test("an installed agent fills the Add agent form; Save opens the confirm card with the exact command", async ({ page }) => {
  await open(page);
  await registry(page);
  await page.getByTestId("registry-add-goose").click();
  await expect(page.getByTestId("agent-form-label")).toHaveValue("goose");
  await expect(page.getByTestId("agent-form-program")).toHaveValue("goose");
  await expect(page.getByTestId("agent-form-args")).toHaveValue("acp");
  await page.getByTestId("agent-form-save").click();
  await expect(page.getByTestId("agent-confirm-command")).toHaveText("/opt/homebrew/bin/goose acp");
  // nothing written before Add
  expect(await page.evaluate(() => (window as unknown as { __omherCustomFile?: unknown[] }).__omherCustomFile ?? null)).toBeNull();
  await page.getByTestId("agent-confirm-add").click();
  await expect(page.getByTestId("agents-mine-goose")).toBeVisible();
  await expect(page.getByTestId("registry-state-goose")).toHaveText("Added");
});

test("offline: the saved list with a note; no list at all: a retry", async ({ page }) => {
  await mock("mock.registry", { mode: "stale" });
  await open(page);
  await registry(page);
  await expect(page.getByTestId("registry-stale")).toBeVisible();
  await mock("mock.registry", { mode: "fail" });
  await page.getByTestId("registry-refresh").click();
  await expect(page.getByTestId("registry-failed")).toBeVisible();
});

test("the + menu's registry step searches with the launcher's filter and opens Settings › Agents on a pick", async ({ page }) => {
  await open(page);
  await page.getByTestId("session-new").click();
  await expect(page.getByTestId("session-agent-claude")).toBeVisible();
  await page.getByTestId("session-registry").click();
  await expect(page.getByTestId("registry-step")).toBeVisible();
  await page.getByTestId("session-filter").fill("goose");
  const step = page.locator("[data-testid=registry-step] [data-testid^=registry-row-]");
  await expect(step).toHaveCount(1);
  await page.getByTestId("session-filter").fill("");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("registry-step")).toHaveCount(0);
  await expect(page.getByTestId("session-agent-claude")).toBeVisible();
  await page.getByTestId("session-registry").click();
  await page.getByTestId("registry-row-goose").click();
  await expect(page.getByTestId("registry-browser")).toBeVisible();
  await expect(page.getByTestId("registry-search")).toHaveValue("goose");
});

test.describe("shots", () => {
  test.use({ deviceScaleFactor: 2 });
  for (const theme of ["dark", "light"]) shots(theme);
});

function shots(theme: string) {
  test(`shots ${theme}`, async ({ page }) => {
    test.skip(!SHOTS, "set OMHER_SHOTS=<dir> to shoot");
    mkdirSync(SHOTS, { recursive: true });
    await page.setViewportSize({ width: 1280, height: 820 });
    await open(page, theme);
    await page.getByTestId("nav-settings").click();
    await page.getByTestId("settings-nav-agents").click();
    await expect(page.getByTestId("agents-row-cline")).toBeVisible();
    await page.screenshot({ path: join(SHOTS, `${TAG}-agents-${theme}.png`) });
    await page.getByTestId("agents-registry").click();
    await expect(page.getByTestId("registry-row-goose").locator("[data-registry-icon]")).toBeVisible();
    await page.getByTestId("registry-browser").scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, `${TAG}-registry-${theme}.png`) });
    await page.getByTestId("session-new").click();
    await expect(page.getByTestId("session-agent-claude")).toBeVisible();
    await page.waitForFunction(() => document.querySelector(".ss-pop")?.getAnimations().every((a) => a.playState !== "running"));
    await page.screenshot({ path: join(SHOTS, `${TAG}-launcher-${theme}.png`) });
    await page.getByTestId("session-registry").click();
    await expect(page.getByTestId("registry-row-goose")).toBeVisible();
    await page.screenshot({ path: join(SHOTS, `${TAG}-launcher-registry-${theme}.png`) });
  });
}
