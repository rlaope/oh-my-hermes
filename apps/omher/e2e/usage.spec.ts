// Sidebar usage meters (usage.read) and the agent marks. Read-only: the meters only read the CLIs' own files and
// omher's own record of the usage Claude Code reported.
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { mockReply, mockResetHook, rewriteReply } from "./bridge-client";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS_DIR || join(dirname(fileURLToPath(import.meta.url)), "__shots__");

const mock = mockReply(MOCK, "u1", "result");

async function open(page: Page, theme: "dark" | "light" = "dark") {
  await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("usage")).toBeVisible();
}

test.beforeEach(mockResetHook(mock));

test("one mark per provider above the user row; rings only where the source gave a %", async ({ page }) => {
  await open(page);
  const usage = page.getByTestId("usage");
  await expect(usage.locator(".usage-m")).toHaveCount(3);
  await expect(page.getByTestId("usage-codex").locator('[data-agent="codex"]')).toHaveCount(1);
  await expect(page.getByTestId("usage-claude").locator('[data-agent="claude"]')).toHaveCount(1);
  await expect(page.getByTestId("usage-grok").locator('[data-agent="grok"]')).toHaveCount(1);
  // usage sits above the user row, on the footer's one icon row after Settings (spacing, 2026-11-16)
  const [u, me, gear] = await Promise.all([usage.boundingBox(), page.locator(".side .me").boundingBox(), page.getByTestId("nav-settings").boundingBox()]);
  expect(u!.y + u!.height).toBeLessThanOrEqual(me!.y + 1);
  expect(u!.x).toBeGreaterThanOrEqual(gear!.x + gear!.width);
  expect(Math.abs(u!.y + u!.height / 2 - (gear!.y + gear!.height / 2))).toBeLessThanOrEqual(2);
  // codex 73 %: amber ring; claude and grok: no ring fill, a state dot instead
  await expect(page.getByTestId("usage-codex").getByTestId("usage-fill")).toHaveClass(/lv-amber/);
  await expect(page.getByTestId("usage-claude").getByTestId("usage-fill")).toHaveCount(0);
  await expect(page.getByTestId("usage-claude").locator(".usage-dot")).toHaveClass(/st-limited/);
  await expect(page.getByTestId("usage-grok").getByTestId("usage-fill")).toHaveCount(0);
  // no % from the source: no ring at all (an empty track reads as 0 %), and no dot when nothing is wrong
  await expect(page.getByTestId("usage-grok").locator(".usage-ring")).toHaveCount(0);
  await expect(page.getByTestId("usage-grok").locator(".usage-dot")).toHaveCount(0);
  await expect(page.getByTestId("usage-claude").locator(".usage-ring")).toHaveCount(0);
  // the marks share one centre line with the footer's icon buttons
  const cy = await page.evaluate(() => {
    const mid = (el: Element | null) => { const r = el!.getBoundingClientRect(); return r.top + r.height / 2; };
    return [mid(document.querySelector(".usage-m .usage-mark")), mid(document.querySelector("[data-testid=nav-settings] svg"))];
  });
  expect(Math.abs(cy[0] - cy[1]), `mark ${cy[0]} vs nav icon ${cy[1]}`).toBeLessThanOrEqual(1.5);
  await expect(page.getByTestId("usage-codex")).toHaveAttribute("aria-label", "Codex usage: 73%");
  // the meter calls only the read op
  const ops = (await mock("mock.calls")).calls.map((c: { op: string }) => c.op);
  expect(ops).toContain("usage.read");
});


test("Claude with five logins: the card lists each with only its own record, never a % it did not give", async ({ page }) => {
  await open(page);
  await page.getByTestId("usage-claude").hover();
  const card = page.getByTestId("usage-card");
  await expect(card.getByTestId("usage-accounts")).toContainText("5 logins");
  const rows = card.getByTestId("usage-account");
  await expect(rows).toHaveCount(5);
  await expect(rows.locator(".uc-who")).toHaveText(["owner@example.com", "ana@example.com", "ben@example.com", "cho@example.com", "team@example.org"]);
  await expect(rows.first().locator(".uc-state")).toHaveText(/^Limited until (\w{3} )?\d\d:\d\d$/);
  await expect(rows.nth(1).locator(".uc-state")).toHaveText("No record");
  await expect(card.getByTestId("usage-accounts")).not.toContainText("%");
  // the meter itself is unchanged: one Claude mark, no ring (a refused request's record gives no %)
  await expect(page.getByTestId("usage-claude")).toHaveCount(1);
  await expect(page.getByTestId("usage-claude").locator(".usage-ring")).toHaveCount(0);
  // Codex has one login: no list
  await page.getByTestId("usage-codex").hover();
  await expect(page.getByTestId("usage-card").getByTestId("usage-accounts")).toHaveCount(0);
});
test("hover shows the card: plan, then each window with % and reset", async ({ page }) => {
  await open(page);
  await page.getByTestId("usage-codex").hover();
  const card = page.getByTestId("usage-card");
  await expect(card).toBeVisible();
  await expect(card.locator(".uc-head")).toContainText("Codex");
  await expect(card.locator(".uc-plan")).toHaveText("Pro");
  const rows = card.getByTestId("usage-window");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toHaveText(/^5-hour limit\s*73% used\s*Resets in 1h 4[67]m$/);
  await expect(rows.nth(1)).toHaveText(/^Weekly limit\s*60% used\s*Resets in 4d 2[23]h$/);
  // each window with a % gets a bar filled to it, coloured like the ring
  await expect(rows.nth(0).locator(".uc-bar > i")).toHaveClass(/lv-amber/);
  await expect(rows.nth(1).locator(".uc-bar > i")).toHaveClass(/lv-gray/);
  const w = await rows.nth(0).locator(".uc-bar").evaluate((b) => (b.firstElementChild as HTMLElement).offsetWidth / (b as HTMLElement).clientWidth);
  expect(w).toBeGreaterThan(0.7);
  expect(w).toBeLessThan(0.76);
  const radius = await card.evaluate((e) => getComputedStyle(e).borderRadius);
  expect(radius).toBe("8px");
  // the caret points at the hovered mark
  for (const id of ["codex", "claude"]) {
    await page.getByTestId(`usage-${id}`).hover();
    const [caret, mark] = await page.evaluate((id) => {
      const c = document.querySelector("[data-testid=usage-card]")!;
      const a = getComputedStyle(c, "::after");
      const left = c.getBoundingClientRect().left + parseFloat(a.left) + parseFloat(a.width) / 2;
      const m = document.querySelector(`[data-testid=usage-${id}]`)!.getBoundingClientRect();
      return [left, m.left + m.width / 2];
    }, id);
    expect(Math.abs(caret - mark), id).toBeLessThanOrEqual(1.5);
  }
  // the card spans the footer's icon row (the marks sit at its right end) and covers the Automations count whole
  const [cardBox, row, count] = await Promise.all([
    page.getByTestId("usage-card").boundingBox(), page.getByTestId("foot-row").boundingBox(),
    page.locator("[data-testid=nav-automations] .nav-count").boundingBox(),
  ]);
  expect(Math.abs(cardBox!.x - row!.x)).toBeLessThanOrEqual(0.5);
  expect(cardBox!.x).toBeLessThanOrEqual(count!.x);
  expect(cardBox!.x + cardBox!.width).toBeGreaterThanOrEqual(count!.x + count!.width);
  // moving away closes a hover card; a click pins it until outside click / Escape
  await page.getByTestId("bot-friren").hover();
  await expect(card).toHaveCount(0);
  await page.getByTestId("usage-codex").click();
  await page.getByTestId("bot-friren").hover();
  await expect(page.getByTestId("usage-card")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("usage-card")).toHaveCount(0);
});

test("Settings › General › Show details on hover off: a mark opens its card only on a click, and the choice stays", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-settings").click();
  const toggle = page.getByTestId("set-hover-cards");
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const card = page.getByTestId("usage-card");
  // hover (and keyboard focus) open nothing
  await page.getByTestId("usage-codex").hover();
  await page.waitForTimeout(300);
  await expect(card).toHaveCount(0);
  await page.getByTestId("usage-codex").focus();
  await page.waitForTimeout(150);
  await expect(card).toHaveCount(0);
  // a click opens it, pinned: it stays while the pointer moves away, Escape closes it
  await page.getByTestId("usage-codex").click();
  await expect(card).toBeVisible();
  await page.getByTestId("bot-friren").hover();
  await expect(card).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
  // saved across a reload
  await page.reload();
  await expect(page.getByTestId("usage")).toBeVisible();
  await page.getByTestId("usage-claude").hover();
  await page.waitForTimeout(300);
  await expect(card).toHaveCount(0);
  // back on: hover opens the card again
  for (const id of ["nav-settings", "set-hover-cards"]) await page.getByTestId(id).click();
  await expect(page.getByTestId("set-hover-cards")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("bot-kami").click();
  await page.getByTestId("usage-codex").hover();
  await expect(card).toBeVisible();
});

test("Claude from a refused request alone shows Limited until … and no %", async ({ page }) => {
  await open(page);
  await page.getByTestId("usage-claude").hover();
  const card = page.getByTestId("usage-card");
  await expect(card.locator(".uc-head")).toContainText("Claude Code");
  await expect(card.getByTestId("usage-window")).toHaveCount(1);
  await expect(card.getByTestId("usage-window")).toContainText(/Weekly limit\s*Limited until (\w{3} )?\d{2}:\d{2}/);
  await expect(card).not.toContainText("%");
  await page.getByTestId("usage-grok").hover();
  await expect(page.getByTestId("usage-card").getByTestId("usage-empty")).toHaveText("No usage yet");
  // one line: the state sits in the head, where a plan would
  await expect(page.getByTestId("usage-card").locator(".uc-head [data-testid=usage-empty]")).toHaveCount(1);
  await expect(page.getByTestId("usage-card").locator(".uc-bar")).toHaveCount(0);
  await expect(page.getByTestId("usage-card")).not.toContainText("%");
});

test("Claude shows the % Claude Code reported, per login, and says when a login has none yet", async ({ page }) => {
  await mock("mock.usage", { fixture: "claude" });
  await open(page);
  const mark = page.getByTestId("usage-claude");
  await expect(mark).toHaveAttribute("aria-label", "Claude Code usage: 12%");
  await expect(mark.getByTestId("usage-fill")).toHaveClass(/lv-gray/);
  await expect(mark.locator(".usage-dot")).toHaveCount(0);
  await mark.hover();
  const card = page.getByTestId("usage-card");
  const rows = card.getByTestId("usage-window");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toHaveText(/^5-hour limit\s*12% used\s*Resets in 1h 4[67]m$/);
  await expect(rows.nth(1)).toHaveText(/^Weekly limit\s*6% used\s*Resets in 4d 2[23]h$/);
  await expect(rows.nth(0).locator(".uc-bar > i")).toHaveClass(/lv-gray/);
  const accts = card.getByTestId("usage-account");
  await expect(accts).toHaveCount(3);
  await expect(accts.locator(".uc-state")).toHaveText([
    /^12% used · Resets in 1h 4[67]m$/,
    /^81% used · Resets in (2h 59m|3h)$/,
    "Shows after your next Claude turn in omher",
  ]);
  await mock("mock.usage", { fixture: "claudeNone" });
  await page.reload();
  await expect(page.getByTestId("usage-claude")).toHaveAttribute("aria-label", "Claude Code usage: Shows after your next Claude turn in omher");
  await page.getByTestId("usage-claude").hover();
  await expect(page.getByTestId("usage-card").getByTestId("usage-empty")).toHaveText("Shows after your next Claude turn in omher");
  await expect(page.getByTestId("usage-claude").locator(".usage-ring")).toHaveCount(0);
});

test("a record past its reset time says No recent record, with no number and no ring", async ({ page }) => {
  await mock("mock.usage", { fixture: "stale" });
  await open(page);
  await expect(page.getByTestId("usage").locator(".usage-m")).toHaveCount(1);
  await expect(page.getByTestId("usage-codex")).toHaveAttribute("data-state", "stale");
  await expect(page.getByTestId("usage-codex").getByTestId("usage-fill")).toHaveCount(0);
  await page.getByTestId("usage-codex").hover();
  const rows = page.getByTestId("usage-card").getByTestId("usage-window");
  await expect(rows).toHaveCount(2);
  for (const i of [0, 1]) await expect(rows.nth(i)).toContainText("No recent record");
  await expect(page.getByTestId("usage-codex").locator(".usage-dot")).toHaveClass(/st-stale/);
  await expect(page.getByTestId("usage-card")).not.toContainText("%");
});

test("many providers collapse into a calm +N pill that opens an interactive overview card without overflowing", async ({ page }) => {
  await mock("mock.usage", { fixture: "many" });
  await open(page);
  const usage = page.getByTestId("usage");
  // default 248px sidebar keeps 2 highest-signal meters inline + 1 '+3' pill (never overflows foot-row)
  await expect(usage.locator(".usage-m")).toHaveCount(3);
  for (const id of ["usage-codex", "usage-claude"]) await expect(page.getByTestId(id)).toBeVisible();
  const more = page.getByTestId("usage-more");
  await expect(more).toBeVisible();
  await expect(more).toHaveText("+3");
  const [uBox, rowBox, gearBox] = await Promise.all([
    usage.boundingBox(),
    page.getByTestId("foot-row").boundingBox(),
    page.getByTestId("nav-settings").boundingBox(),
  ]);
  expect(uBox!.x).toBeGreaterThanOrEqual(gearBox!.x + gearBox!.width);
  expect(uBox!.x + uBox!.width).toBeLessThanOrEqual(rowBox!.x + rowBox!.width + 0.5);

  // hovering +3 opens the overview card and moving straight up into the card stays open across the gap
  await more.hover();
  const card = page.getByTestId("usage-card");
  await expect(card).toHaveAttribute("data-view", "more");
  const items = card.getByTestId("usage-more-item");
  await expect(items).toHaveCount(3);
  for (const text of ["Antigravity", "12M tok"]) await expect(items.nth(0)).toContainText(text);
  for (const text of ["API usage", "$12.40 · 30d"]) await expect(items.nth(1)).toContainText(text);
  await expect(items.nth(2)).toContainText("Grok");

  // drill into Antigravity detail card from the hovered overview (pins automatically), then navigate back
  const agyBox = await items.nth(0).boundingBox();
  const moreBox = await more.boundingBox();
  await page.mouse.move(moreBox!.x + moreBox!.width / 2, moreBox!.y - 2, { steps: 3 });
  await page.mouse.move(agyBox!.x + agyBox!.width / 2, agyBox!.y + agyBox!.height / 2, { steps: 3 });
  await expect(card).toBeVisible();
  await items.nth(0).click();
  await expect(card.getByTestId("usage-model")).toHaveText("gemini-4-neon-high");
  await expect(card.getByTestId("usage-activity")).toHaveCount(2);
  await card.getByTestId("usage-back").click();
  await expect(card).toHaveAttribute("data-view", "more");

  // drill into API usage breakdown card, then dismiss with Escape
  await card.locator('[data-meter="__api__"]').click();
  await expect(card.getByTestId("usage-api-total")).toHaveText("$12.40 · 30d");
  await expect(card.getByTestId("usage-api-row")).toHaveCount(2);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("usage-card")).toHaveCount(0);
});

test("the API card tells a recorded $0 from an estimate and from no recorded cost, for 24h and 30d", async ({ page }) => {
  const provider = (name: string, cost: Record<string, unknown>) => {
    const window = { calls: 1, input_tokens: 900, output_tokens: 100, cache_read_tokens: 0, ...cost };
    return { provider: name, day: window, month: window, models: [] };
  };
  await rewriteReply(page, (op, result) => {
    if (op !== "usage.read") return;
    result.providers = [];
    result.api_providers = [
      provider("zero", { cost_usd: 0 }),
      provider("estimate", { cost_usd: 1.25, cost_estimated: true }),
      provider("unrecorded", { cost_usd: null }),
    ];
  });
  await open(page);
  await page.getByTestId("usage-api").hover();
  const row = (name: string) => page.getByTestId("usage-card").locator(`[data-provider="${name}"]`);
  for (const [name, month, day] of [
    ["zero", "$0.00 · 1K tok", "24h: $0.00 · 1K tok"],
    ["estimate", "~$1.25 · 1K tok", "24h: ~$1.25 · 1K tok"],
    ["unrecorded", "1K tok", "24h: 1K tok"],
  ]) {
    await expect(row(name).locator(".uc-pct")).toHaveText(month);
    await expect(row(name).locator(".uc-note")).toHaveText(day);
  }
});

test("screenshots: the agent marks and the usage card, dark and light", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  for (const theme of ["dark", "light"] as const) {
    await page.setViewportSize({ width: 920, height: 330 });
    await page.goto(`/e2e/agents.html?theme=${theme}`);
    await expect(page.getByTestId("agent-grid").locator("[data-testid^=agent-cell-]")).toHaveCount(24);
    await expect(page.locator('[data-agent="letter"]')).toHaveCount(2);
    await page.screenshot({ path: join(SHOTS, `T7-agents-${theme}.png`) });
  }
  for (const theme of ["dark", "light"] as const) {
    await page.setViewportSize({ width: 1100, height: 720 });
    await open(page, theme);
    await page.getByTestId("usage-codex").hover();
    await expect(page.getByTestId("usage-card")).toBeVisible();
    await page.screenshot({ path: join(SHOTS, `T10-usage-codex-${theme}.png`), clip: { x: 0, y: 380, width: 420, height: 340 }, animations: "disabled" });
    await page.getByTestId("usage-claude").hover();
    await expect(page.getByTestId("usage-card")).toContainText("Limited until");
    await page.screenshot({ path: join(SHOTS, `T10-usage-claude-${theme}.png`), clip: { x: 0, y: 380, width: 420, height: 340 }, animations: "disabled" });
  }
});
