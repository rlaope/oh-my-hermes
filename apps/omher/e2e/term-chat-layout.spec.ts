// Terminal chat view layout, scrolling, composer anchoring, and hidden terminal preservation (#4372).
// Covers: desktop (1920x1050 & 1280x820) long/short/empty conversations, real wheel scrolling from bottom to top and
// back, hidden terminal staying out of sight with zero PTY resizes across view toggles and panel toggles, returning to
// the terminal intact (same size, scrollback, focus), phone (375x812) narrow layout without horizontal overflow, and
// split-pane interaction.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { mockPort, mockReply, mockResetHook } from "./bridge-client";
import { dragRowOnto, openFromSidebar } from "./split-drag-helpers";
import { openApp } from "./term-find-helpers";
import { ptyOf } from "./terminal-actions";

const mock = mockReply(mockPort(), "tc1", "checked-result");
const SHOTS = process.env.OMHER_SHOTS || "";

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name) });
}

type SessionSummary = {
  id: string;
  agent: string;
  cwd: string;
  agentSession?: string;
  linkId?: string;
};
type Call = { op: string; id?: number; cols?: number; rows?: number };

const startAgent = async (page: Page, agent: string, cwd = "/home/you/code/web-app"): Promise<string> => {
  const id = await page.evaluate(
    ([a, c]) =>
      (window as unknown as { __omherSessions: { startTerminal(a: string, cwd: string): string } }).__omherSessions.startTerminal(a, c),
    [agent, cwd] as const,
  );
  const term = page.locator(`[data-testid="terminal"][data-session="${id}"]`);
  await expect(term).toBeVisible();
  await expect(term.locator(".xterm-rows")).toContainText("(mock)");
  return id;
};

const sessionRef = async (page: Page, id: string): Promise<string> => {
  const rec = await page.evaluate((sid) => {
    const ss = (window as unknown as { __omherSessions: { getState(): { list: SessionSummary[] } } }).__omherSessions;
    return ss.getState().list.find((r) => r.id === sid) ?? null;
  }, id);
  expect(rec, `session ${id} exists`).not.toBeNull();
  if (rec!.agent === "omh") return `omh:${rec!.linkId}`;
  if (rec!.agent === "claude") {
    const slug = rec!.cwd.replace(/[^A-Za-z0-9]/g, "-");
    return `claude:${slug}/${rec!.agentSession!.toLowerCase()}`;
  }
  return `${rec!.agent}:${rec!.agentSession!.toLowerCase()}`;
};

const resizeCount = async (page: Page, id: string): Promise<number> => {
  const pty = await ptyOf(page, id);
  return page.evaluate((targetPty) => {
    const w = window as unknown as { __omherSessionCalls?: Call[]; __omherShellCalls?: Call[] };
    return [...(w.__omherSessionCalls ?? []), ...(w.__omherShellCalls ?? [])].filter(
      (c) => c.op === "resize" && c.id === targetPty,
    ).length;
  }, pty);
};

const xtermState = (page: Page, id: string) =>
  page.evaluate((sid) => {
    type Buf = { length: number; getLine(i: number): { translateToString(t: boolean): string } | undefined };
    type T = { element?: HTMLElement; cols: number; rows: number; buffer: { active: Buf } };
    const host = document.querySelector(`[data-testid="terminal"][data-session="${sid}"] .xterm`);
    const t = [...((window as unknown as { __omherTerms?: Set<T> }).__omherTerms ?? [])].find((x) => x.element === host);
    if (!t) return null;
    const lines: string[] = [];
    for (let i = 0; i < t.buffer.active.length; i++) lines.push(t.buffer.active.getLine(i)?.translateToString(true) ?? "");
    return { cols: t.cols, rows: t.rows, text: lines.join("\n") };
  }, id);

const buildConversation = (ref: string, turns: number) => {
  const items: Array<{ type: "user" | "assistant"; text: string }> = [];
  for (let i = 1; i <= turns; i++) {
    items.push({ type: "user", text: `User turn ${i}: checking terminal chat layout and scrolling behavior.` });
    items.push({
      type: "assistant",
      text: `Assistant reply ${i}: confirmed item ${i} renders cleanly inside the scrollable chat body.`,
    });
  }
  return {
    kind: ref.startsWith("omh:") ? "hermes" : "claude",
    ref,
    model: "claude-opus-5-5",
    title: "Term chat layout check",
    state: "done",
    started: Math.floor(Date.now() / 1000) - 600,
    items,
  };
};

async function assertHeldHidden(page: Page, id: string) {
  const holdDisplay = await page.locator(".ss-termchat-hold").evaluate((el) => getComputedStyle(el).display);
  expect(holdDisplay, "held terminal wrapper should be display: none").toBe("none");
  const term = page.locator(`[data-testid="terminal"][data-session="${id}"]`);
  await expect(term).toBeHidden();
  expect(await term.boundingBox()).toBeNull();
}

async function assertComposerAnchored(page: Page, maxGapFromBottom = 64) {
  const vp = page.viewportSize()!;
  const bodyBox = await page.getByTestId("agent-chat-body").boundingBox();
  const composerBox = await page.locator('[data-testid="term-chat"] .cw').boundingBox();
  expect(bodyBox, "agent-chat-body box").not.toBeNull();
  expect(composerBox, "composer wrapper box").not.toBeNull();
  expect(composerBox!.y, "composer should sit below scroll body").toBeGreaterThanOrEqual(bodyBox!.y + bodyBox!.height - 2);
  expect(composerBox!.y + composerBox!.height, "composer bottom within viewport").toBeLessThanOrEqual(vp.height);
  expect(composerBox!.y + composerBox!.height, "composer anchored near bottom of viewport").toBeGreaterThanOrEqual(
    vp.height - maxGapFromBottom,
  );
  expect(composerBox!.x, "composer left edge within viewport").toBeGreaterThanOrEqual(0);
  expect(composerBox!.x + composerBox!.width, "composer right edge within viewport").toBeLessThanOrEqual(vp.width);
}

async function assertItemInBody(page: Page, text: string) {
  const bodyBox = (await page.getByTestId("agent-chat-body").boundingBox())!;
  const item = page.getByTestId("agent-chat-timeline").getByText(text, { exact: false }).first();
  await expect(item).toBeVisible();
  const itemBox = await item.boundingBox();
  expect(itemBox, `${text} bounding box`).not.toBeNull();
  expect(itemBox!.y + itemBox!.height, `${text} below body top`).toBeGreaterThan(bodyBox.y);
  expect(itemBox!.y, `${text} above body bottom`).toBeLessThan(bodyBox.y + bodyBox.height);
}

async function wheelToEdge(page: Page, dir: "up" | "down") {
  const body = page.getByTestId("agent-chat-body");
  const box = (await body.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  for (let i = 0; i < 40; i++) {
    const metrics = await body.evaluate((el) => ({
      top: el.scrollTop,
      height: el.scrollHeight,
      client: el.clientHeight,
    }));
    if (dir === "up" && metrics.top <= 0) return metrics;
    if (dir === "down" && metrics.height - metrics.top - metrics.client <= 2) return metrics;
    await page.mouse.wheel(0, dir === "up" ? -1200 : 1200);
    await page.waitForTimeout(25);
  }
  return body.evaluate((el) => ({ top: el.scrollTop, height: el.scrollHeight, client: el.clientHeight }));
}

test.beforeEach(mockResetHook(mock));

test("desktop 1280x820 and 1920x1050: long conversation opens at end, scrolls with wheel, hides terminal with 0 PTY resizes, and returns intact", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 820 });
  await openApp(page);
  const id = await startAgent(page, "claude");
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("echo termchat-sentinel-4372");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await xtermState(page, id))?.text ?? "").toContain("termchat-sentinel-4372");
  await page.waitForTimeout(300);

  const baseSize = await xtermState(page, id);
  expect(baseSize).not.toBeNull();
  const baseResizes = await resizeCount(page, id);

  const ref = await sessionRef(page, id);
  await mock("mock.nodeSession", { ref, session: buildConversation(ref, 60) });

  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toBeVisible();
  await expect(page.getByTestId("term-chat")).toBeVisible();
  await expect(page.getByTestId("agent-chat-timeline")).toContainText("Assistant reply 60");

  await assertHeldHidden(page, id);
  await assertComposerAnchored(page);
  expect(await resizeCount(page, id), "no PTY resize when opening TermChat").toBe(baseResizes);
  expect(await xtermState(page, id)).toMatchObject({ cols: baseSize!.cols, rows: baseSize!.rows });

  const openMetrics = await page.getByTestId("agent-chat-body").evaluate((el) => ({
    scrollTop: el.scrollTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
  }));
  expect(openMetrics.scrollHeight).toBeGreaterThan(openMetrics.clientHeight + 500);
  expect(openMetrics.scrollTop).toBeGreaterThan(0);
  expect(openMetrics.scrollHeight - openMetrics.scrollTop - openMetrics.clientHeight).toBeLessThan(48);
  await assertItemInBody(page, "Assistant reply 60");
  await shot(page, "desktop-long-bottom.png");

  // Scroll all the way up with real mouse wheel events.
  const topMetrics = await wheelToEdge(page, "up");
  expect(topMetrics.top).toBe(0);
  await assertItemInBody(page, "User turn 1:");
  await shot(page, "desktop-long-top.png");

  // Scroll back down to the end with real mouse wheel events.
  const bottomMetrics = await wheelToEdge(page, "down");
  expect(bottomMetrics.height - bottomMetrics.top - bottomMetrics.client).toBeLessThan(48);
  await assertItemInBody(page, "Assistant reply 60");

  // Toggling the right Details panel while in TermChat must not resize the hidden PTY.
  await page.getByTestId("panel-button").click();
  await expect(page.getByTestId("window")).toHaveClass(/panel-open/);
  await page.waitForTimeout(200);
  await page.getByTestId("panel-button").click();
  await expect(page.getByTestId("window")).not.toHaveClass(/panel-open/);
  await page.waitForTimeout(200);
  expect(await resizeCount(page, id), "no PTY resize when toggling Details panel in TermChat").toBe(baseResizes);

  // Also verify 1920x1050 keeps composer anchored and terminal hidden with 0 PTY resizes.
  await page.setViewportSize({ width: 1920, height: 1050 });
  await page.waitForTimeout(200);
  await assertHeldHidden(page, id);
  await assertComposerAnchored(page);
  expect(await resizeCount(page, id), "no PTY resize on viewport resize while in TermChat").toBe(baseResizes);

  // Restore 1280x820 before returning to the terminal so its box matches the original size.
  await page.setViewportSize({ width: 1280, height: 820 });
  await page.waitForTimeout(200);
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toHaveCount(0);
  await expect(page.locator(`[data-testid="terminal"][data-session="${id}"]`)).toBeVisible();
  await page.waitForTimeout(300);

  expect(await resizeCount(page, id), "no PTY resize when returning to terminal").toBe(baseResizes);
  const after = await xtermState(page, id);
  expect(after?.cols).toBe(baseSize!.cols);
  expect(after?.rows).toBe(baseSize!.rows);
  expect(after?.text).toContain("termchat-sentinel-4372");
  await expect(page.locator(".xterm-helper-textarea")).toBeFocused();
  await shot(page, "desktop-returned-terminal.png");
});

test("desktop 1280x820: empty and short conversations anchor composer at bottom with terminal hidden", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 820 });
  await openApp(page);
  const id = await startAgent(page, "claude");
  await page.waitForTimeout(300);

  const baseSize = await xtermState(page, id);
  const baseResizes = await resizeCount(page, id);
  const ref = await sessionRef(page, id);

  // Empty conversation.
  await mock("mock.nodeSession", { ref, session: null });
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("agent-chat-none")).toBeVisible();
  await assertHeldHidden(page, id);
  await assertComposerAnchored(page);
  expect(await resizeCount(page, id)).toBe(baseResizes);
  await shot(page, "desktop-empty.png");

  // Back to terminal, then seed a short 2-message conversation.
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toHaveCount(0);
  await expect(page.locator(`[data-testid="terminal"][data-session="${id}"]`)).toBeVisible();

  await mock("mock.nodeSession", { ref, session: buildConversation(ref, 1) });
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("agent-chat-timeline")).toContainText("User turn 1:");
  await expect(page.getByTestId("agent-chat-timeline")).toContainText("Assistant reply 1:");
  await assertHeldHidden(page, id);
  await assertComposerAnchored(page);
  expect(await resizeCount(page, id)).toBe(baseResizes);
  expect(await xtermState(page, id)).toMatchObject({ cols: baseSize!.cols, rows: baseSize!.rows });
  await shot(page, "desktop-short.png");
});

test("phone 375x812: long conversation scrolls, keeps composer inside viewport without overflow, and preserves PTY size", async ({
  browser,
}) => {
  const context = await browser.newContext({
    viewport: { width: 375, height: 812 },
    hasTouch: true,
    isMobile: true,
    storageState: {
      cookies: [],
      origins: [
        {
          origin: `http://127.0.0.1:${Number(process.env.OMHER_PORT || 5307)}`,
          localStorage: [
            { name: "omher.onboarded", value: "1" },
            { name: "omher.roster", value: JSON.stringify(["kami", "friren", "default", "omh-tui"]) },
          ],
        },
      ],
    },
  });
  const page = await context.newPage();
  try {
    await openApp(page);
    await expect(page.locator(".window.narrow")).toBeVisible();
    const id = await startAgent(page, "claude");
    await page.waitForTimeout(300);

    const baseSize = await xtermState(page, id);
    const baseResizes = await resizeCount(page, id);
    const ref = await sessionRef(page, id);
    await mock("mock.nodeSession", { ref, session: buildConversation(ref, 60) });

    await page.getByTestId("session-terminal-toggle").click();
    await expect(page.getByTestId("term-chat-host")).toBeVisible();
    await expect(page.getByTestId("agent-chat-timeline")).toContainText("Assistant reply 60");

    await assertHeldHidden(page, id);
    await assertComposerAnchored(page, 112);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
    expect(await resizeCount(page, id), "no PTY resize on phone when opening TermChat").toBe(baseResizes);

    const openMetrics = await page.getByTestId("agent-chat-body").evaluate((el) => ({
      scrollTop: el.scrollTop,
      scrollHeight: el.scrollHeight,
      clientHeight: el.clientHeight,
    }));
    expect(openMetrics.scrollHeight).toBeGreaterThan(openMetrics.clientHeight + 500);
    expect(openMetrics.scrollTop).toBeGreaterThan(0);
    expect(openMetrics.scrollHeight - openMetrics.scrollTop - openMetrics.clientHeight).toBeLessThan(48);
    await assertItemInBody(page, "Assistant reply 60");
    await shot(page, "phone-long-bottom.png");

    const topMetrics = await wheelToEdge(page, "up");
    expect(topMetrics.top).toBe(0);
    await assertItemInBody(page, "User turn 1:");
    await shot(page, "phone-long-top.png");

    await page.getByTestId("session-terminal-toggle").click();
    await expect(page.getByTestId("term-chat-host")).toHaveCount(0);
    await expect(page.locator(`[data-testid="terminal"][data-session="${id}"]`)).toBeVisible();
    await page.waitForTimeout(300);

    expect(await resizeCount(page, id), "no PTY resize on phone when returning to terminal").toBe(baseResizes);
    expect(await xtermState(page, id)).toMatchObject({ cols: baseSize!.cols, rows: baseSize!.rows });
  } finally {
    await context.close();
  }
});

test("split pane: splitting hides chat toggle cleanly and leaving split restores TermChat layout", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 820 });
  await openApp(page);
  const claude = await startAgent(page, "claude", "/home/you/code/web-app");
  const shell = await startAgent(page, "shell", "/home/you/code/web-app");
  await openFromSidebar(page, claude);
  await expect(page.locator(`[data-testid="terminal"][data-session="${claude}"]`)).toBeVisible();

  const ref = await sessionRef(page, claude);
  await mock("mock.nodeSession", { ref, session: buildConversation(ref, 1) });
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toBeVisible();
  await assertHeldHidden(page, claude);
  await assertComposerAnchored(page);

  // Switch back to terminal to split cleanly, then confirm split shows both panes without a broken chat host or toggle.
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toHaveCount(0);
  await dragRowOnto(page, shell, claude, "right");
  await expect(page.getByTestId("session-split")).toBeVisible();
  await expect(page.getByTestId("split-pane")).toHaveCount(2);
  await expect(page.getByTestId("term-chat-host")).toHaveCount(0);
  await expect(page.getByTestId("session-terminal-toggle")).toHaveCount(0);

  // Leave the split by closing the shell pane; claude returns to its terminal cleanly with chat toggle restored.
  const shellPane = page.locator(`[data-testid="split-pane"][data-session="${shell}"]`);
  await shellPane.hover();
  await shellPane.getByTestId("split-close").click();
  await expect(page.getByTestId("session-split")).toHaveCount(0);
  await expect(page.locator(`[data-testid="terminal"][data-session="${claude}"]`)).toBeVisible();
  await expect(page.getByTestId("session-terminal-toggle")).toBeVisible();

  // Toggle back to TermChat and confirm layout and hidden terminal hold work after leaving a split.
  await page.getByTestId("session-terminal-toggle").click();
  await expect(page.getByTestId("term-chat-host")).toBeVisible();
  await assertHeldHidden(page, claude);
  await assertComposerAnchored(page);
});
