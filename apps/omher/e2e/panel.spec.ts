// Right panel tabs: Details · Terminal · Schedule · Worktrees · Diff · Runs, all read-only. Plus the default faces.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "p1") res(msg);
    };
    ws.send(JSON.stringify({ id: "p1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

const WRITES = ["chat.send", "chat.interrupt", "approval.respond", "clarify.respond", "chat.set_model", "bots.rename", "bots.set_avatar"];

async function open(page: Page, opts: { dock?: boolean } = { dock: true }) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await page.getByTestId("places").click();
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-tab", "details");
  if (opts.dock !== false) await dockPanel(page);
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("opening Details starts as a floating Overview window without shrinking chat, then morphs into the docked sidebar", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const mainBefore = Math.round((await page.locator("main.main").boundingBox())!.width);
  await page.getByTestId("places").click();
  const panel = page.getByTestId("details-panel");
  await expect(panel).toHaveAttribute("data-mode", "overview");
  await expect(page.getByTestId("details-overview")).toBeVisible();
  await expect(page.getByTestId("overview-review")).toBeVisible();
  await expect(page.getByTestId("overview-files")).toBeVisible();
  await expect(page.getByTestId("overview-terminal")).toBeVisible();
  await expect(page.getByTestId("overview-plugins")).toBeVisible();
  await expect(page.getByTestId("overview-details")).toBeVisible();
  // Floating Overview does not push the chat column
  expect(Math.round((await page.locator("main.main").boundingBox())!.width)).toBe(mainBefore);
  // Clicking Details morphs into the docked sidebar with the 7-tab header
  await page.getByTestId("overview-details").click();
  await expect(panel).toHaveAttribute("data-mode", "sidebar");
  const tabs = page.getByRole("tablist", { name: "Panel" }).getByRole("tab");
  await expect(tabs).toHaveCount(7);
  await expect(page.getByTestId("panel-tab-details")).not.toHaveAttribute("title");
  expect(await tabs.evaluateAll((els) => els.map((e) => e.getAttribute("aria-label")))).toEqual([
    "Details",
    "Terminal",
    "Schedule",
    "Worktrees",
    "Diff",
    "Plans",
    "oh-my-her",
  ]);
  await expect(page.getByTestId("panel-tab-details")).toHaveAttribute("aria-selected", "true");
  // the header keeps only the panel button: the model control lives in the composer
  await expect(page.getByTestId("header").getByTestId("model-pill")).toHaveCount(0);
  await expect(page.getByTestId("head-right").locator(":scope > *")).toHaveCount(1);
  // the selected tab is gray, not the brand gradient
  const bg = await page.getByTestId("panel-tab-details").evaluate((e) => getComputedStyle(e).backgroundImage);
  expect(bg).toBe("none");
  // Back chevron morphs back to the floating Overview card, and Escape closes it
  await page.getByTestId("panel-back-overview").click();
  await expect(panel).toHaveAttribute("data-mode", "overview");
  await expect(page.getByTestId("details-overview")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("window")).not.toHaveClass(/\bpanel-open\b/);
});

test("Details Overview quick-jump rows morph directly to Diff, Worktrees, and Terminal sidebars", async ({ page }) => {
  await open(page, { dock: false });
  await page.getByTestId("overview-review").click();
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-mode", "sidebar");
  await expect(page.getByTestId("panel-tab-diff")).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("panel-back-overview").click();
  await page.getByTestId("overview-files").click();
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-mode", "sidebar");
  await expect(page.getByTestId("panel-tab-worktrees")).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("panel-back-overview").click();
  await page.getByTestId("overview-terminal").click();
  await expect(page.getByTestId("details-panel")).toHaveAttribute("data-mode", "sidebar");
  await expect(page.getByTestId("panel-tab-terminal")).toHaveAttribute("aria-selected", "true");
});

test("Terminal lists what the bot ran, newest first, with failures marked", async ({ page }) => {
  await open(page);
  await page.getByTestId("panel-tab-terminal").click();
  const runs = page.getByTestId("panel-run");
  await expect(runs).toHaveCount(4);
  await expect(runs.nth(0).locator(".pn-cmd")).toHaveText("pytest tests/test_upstream.py -q");
  await expect(runs.nth(0)).toContainText("12 passed");
  await expect(runs.nth(2)).toContainText("Slack"); // run from a Slack thread
  await expect(runs.nth(3)).toHaveClass(/\bbad\b/);
  await expect(runs.nth(3)).toContainText("exit 1");
  // nothing to type into
  expect(await page.getByTestId("details-panel").locator("textarea, input, [contenteditable=true]").count()).toBe(0);
});

test("Schedule shows the routines; Worktrees opens a Diff of that worktree", async ({ page }) => {
  await open(page);
  await page.getByTestId("panel-tab-schedule").click();
  await expect(page.getByTestId("panel-routine")).toHaveCount(2);
  await expect(page.getByTestId("panel-schedule")).toContainText("Repo watch");

  await page.getByTestId("panel-tab-worktrees").click();
  const trees = page.getByTestId("panel-tree");
  await expect(trees).toHaveCount(2);
  await expect(trees.nth(0)).toContainText("fix/keepalive");
  await expect(trees.nth(0)).toContainText("2 changed");
  await expect(trees.nth(1)).toContainText("clean");

  // the second worktree: clean, so its diff is the last commit
  await trees.nth(1).click();
  await expect(page.getByTestId("panel-tab-diff")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("panel-diff")).toContainText("Last commit");
  await expect(page.getByTestId("panel-diff-patch")).toContainText("Upstream closes idle connections after 60s.");

  // switch with the picker
  await page.getByTestId("panel-diff-pick").selectOption("/w/gateway-keepalive");
  await expect(page.getByTestId("panel-diff")).toContainText("Uncommitted changes");
  await expect(page.getByTestId("panel-diff-patch").locator(".df-f")).toHaveCount(2);
  await expect(page.getByTestId("panel-diff-patch").locator(".df-l.a").first()).toContainText("idle_timeout = 55");
  await expect(page.getByTestId("panel-diff-patch").locator(".df-l.d")).toContainText("idle_timeout = 75");
  // a new file git does not track yet is listed by name (Korean name intact), without content
  await expect(page.getByTestId("panel-diff-untracked")).toContainText("notes/재시도.md");
  await expect(page.getByTestId("panel-diff")).toContainText("3 files");

  // the whole tour was reads only
  const calls = (await mock("mock.calls")).calls.map((c: any) => c.op);
  expect(calls.filter((op: string) => WRITES.includes(op))).toEqual([]);
  expect(calls).toEqual(expect.arrayContaining(["panel.worktrees", "panel.diff"]));
});

test("tool tabs widen the panel; Details is the normal width again", async ({ page }) => {
  await open(page);
  const details = page.getByTestId("details");
  await expect.poll(async () => Math.round((await details.boundingBox())?.width ?? 0)).toBe(300);
  await page.getByTestId("panel-tab-diff").click();
  await expect.poll(async () => Math.round((await details.boundingBox())?.width ?? 0)).toBe(400);
  await page.getByTestId("panel-tab-details").click();
  await expect.poll(async () => Math.round((await details.boundingBox())?.width ?? 0)).toBe(300);
});

test("a bot with nothing yet says so instead of an empty panel", async ({ page }) => {
  await open(page);
  await page.getByTestId("bot-friren").click();
  await page.getByTestId("panel-tab-terminal").click();
  await expect(page.getByTestId("panel-terminal")).toContainText("has not run a command yet");
  await page.getByTestId("panel-tab-schedule").click();
  await expect(page.getByTestId("panel-schedule")).toContainText("No routines yet");
  await page.getByTestId("panel-tab-worktrees").click();
  await expect(page.getByTestId("panel-worktrees")).toContainText("No git worktrees");
});

test("default faces are drawn whole (not cropped to a circle); an uploaded picture is round", async ({ page }) => {
  await page.goto("/");
  const av = page.getByTestId("bot-kami").locator("img.ui-av");
  await expect(av).toHaveAttribute("src", /face-blob|data:image\/svg/);
  expect(await av.evaluate((e) => getComputedStyle(e).borderRadius)).toBe("0px");
  // the three bots with a fixed face each have their own (a fourth bot draws one of the four faces by name)
  const srcs = await page
    .locator('[data-testid="bot-kami"] img.ui-av, [data-testid="bot-friren"] img.ui-av, [data-testid="bot-default"] img.ui-av')
    .evaluateAll((els) => els.map((e) => (e as HTMLImageElement).src));
  expect(srcs.length).toBe(3);
  expect(new Set(srcs).size).toBe(srcs.length);
});

test("Worktrees and Diff share one worktree list; Terminal reads once on open", async ({ page }) => {
  await open(page);
  await page.getByTestId("panel-tab-terminal").click();
  await expect(page.getByTestId("panel-run")).toHaveCount(4);
  await page.getByTestId("panel-tab-worktrees").click();
  await expect(page.getByTestId("panel-tree")).toHaveCount(2);
  await page.getByTestId("panel-tree").nth(1).click();
  await expect(page.getByTestId("panel-diff")).toContainText("Last commit");
  await page.getByTestId("panel-tab-worktrees").click();
  await expect(page.getByTestId("panel-tree")).toHaveCount(2);
  const ops = (await mock("mock.calls")).calls.map((c: any) => c.op);
  expect(ops.filter((op: string) => op === "panel.terminal")).toHaveLength(1);
  expect(ops.filter((op: string) => op === "panel.worktrees")).toHaveLength(1);
  // Refresh reads the list again
  await page.getByTestId("panel-worktrees").getByRole("button", { name: "Refresh" }).click();
  await expect
    .poll(async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "panel.worktrees").length)
    .toBe(2);
});

test("the closed panel takes no focus; it comes after the chat in tab order", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("details")).toHaveAttribute("inert", "");
  // from the composer (focused on open), Tab walks the composer's action bar (+ attach, model chip, microphone, voice call, voice call mode),
  // then leaves the page instead of entering the hidden panel
  await expect(page.getByTestId("composer")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("attach")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("model-pill")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("mic")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("voice-call")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByTestId("voice-call-mode")).toBeFocused();
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => document.activeElement === document.body)).toBe(true);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Add a bot" })).toBeFocused();
  // walk the whole page: no stop lands inside the closed panel
  for (let i = 0; i < 40; i++) {
    expect(await page.evaluate(() => !!document.activeElement?.closest("[data-testid=details]"))).toBe(false);
    await page.keyboard.press("Tab");
  }
  // open, the panel is reachable and comes after the composer
  await page.getByTestId("who").click();
  await expect(page.getByTestId("details")).not.toHaveAttribute("inert", "");
  const order = await page.evaluate(() => {
    const all = [...document.querySelectorAll<HTMLElement>("button, textarea, input, select, a[href]")];
    const ix = (sel: string) => all.findIndex((e) => e.closest(sel));
    return { composer: ix("[data-testid=composer]"), panel: ix("[data-testid=details]") };
  });
  expect(order.composer).toBeGreaterThanOrEqual(0);
  expect(order.panel).toBeGreaterThan(order.composer);
});

test("a bot with no other places opens Details from its name in the header", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("bot-default").click();
  await expect(page.getByTestId("places")).toHaveCount(0);
  // nothing after the name, so no "/" after it either
  await expect(page.getByTestId("header").locator(".th-head-sep")).toHaveCount(0);
  const who = page.getByTestId("who");
  await expect(who).toHaveAttribute("title", /^Details \((⌘|Ctrl\+)\.\)$/);
  await who.click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-terminal").click();
  await expect(page.getByTestId("panel-terminal")).toBeVisible();
  await expect(page.getByTestId("header").getByTestId("model-pill")).toHaveCount(0);
  await expect(page.getByTestId("head-right").locator(":scope > *")).toHaveCount(1);
});


// Diff tab review comments (BOUNDARY.md rule 81): two comments, then Send to the bot (its composer holds the bundle, no
// message is sent) or to a Claude Code row in that worktree (one bracketed paste, never an Enter).
// Claude Code's empty input box, short enough to fit any width the parked terminal keeps: a rule, the `❯` row with the
// cursor after the marker, a rule (term/inputBox.ts reads it as found and empty); bracketed paste on, as Claude Code
// turns it on
const IDLE_SCREEN = `\x1b[?2004h${"─".repeat(20)}\r\n❯ \r\n${"─".repeat(20)}\x1b[2;3H`;
type TW = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null; deliverLook(id: string): { working: boolean } | null };
  __omherSessionCalls?: { op: string; id?: number; data?: string }[];
  __omherMockOut(id: number, d: string): boolean;
};

async function twoComments(page: Page) {
  await page.getByTestId("panel-tab-diff").click();
  await expect(page.getByTestId("panel-diff")).toContainText("Uncommitted changes");
  // the mouse: hover a line, its + opens the box
  const added = page.getByTestId("diff-line").filter({ hasText: "idle_timeout = 55" });
  await added.hover();
  await added.getByTestId("diff-line-add").click();
  await page.getByTestId("diff-comment-input").fill("keep it under 60 with a margin");
  await page.getByTestId("diff-comment-save").click();
  // the keyboard: focus the removed line, c opens the box
  await page.getByTestId("diff-line").filter({ hasText: "idle_timeout = 75" }).focus();
  await page.keyboard.press("c");
  await page.getByTestId("diff-comment-input").fill("why was it 75?");
  await page.getByTestId("diff-comment-input").press("ControlOrMeta+Enter");
  await expect(page.getByTestId("diff-comment")).toHaveCount(2);
  await expect(page.getByTestId("diff-comments-count")).toHaveText("2 comments");
}

const BUNDLE = [
  "Review comments on fix/keepalive (2):",
  "- `gateway/upstream.py:39` > idle_timeout = 55  # under upstream's 60s",
  "  keep it under 60 with a margin",
  "- `gateway/upstream.py:39` (old) > idle_timeout = 75",
  "  why was it 75?",
].join("\n");

test("Diff comments go to the bot's composer as a draft; nothing is sent", async ({ page }) => {
  await open(page);
  await twoComments(page);
  await page.getByTestId("diff-comments-send").click();
  await page.getByTestId("diff-send-bot").click();
  await expect(page.getByTestId("composer")).toHaveValue(BUNDLE);
  await expect(page.getByTestId("diff-comments-bar")).toHaveCount(0);
  await page.waitForTimeout(500);
  const calls = (await mock("mock.calls")).calls.map((c: any) => c.op);
  expect(calls.filter((op: string) => WRITES.includes(op))).toEqual([]);
});

test("Diff comments go into a Claude Code row of that worktree as one paste, never an Enter", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.removeItem("omher.sessions.open");
    (window as unknown as { __omherMockAgents: string[] }).__omherMockAgents = ["claude", "codex", "omh"];
  });
  await open(page);
  const id = (await page.evaluate(() => (window as unknown as TW).__omherSessions.startTerminal("claude", "/w/gateway-keepalive")))!;
  await expect(page.locator(`[data-testid="terminal"][data-session="${id}"] .xterm-rows`)).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as TW).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as TW).__omherSessions.ptyOf(i), id))!;
  const writes = () =>
    page.evaluate((p) => ((window as unknown as TW).__omherSessionCalls ?? []).filter((c) => c.op === "write" && c.id === p).map((c) => c.data ?? ""), pty);
  // back to the bot's chat and its panel; the terminal stays open behind it
  await page.getByTestId("bot-kami").click();
  if ((await page.getByTestId("details-panel").count()) === 0) await page.getByTestId("places").click();
  await dockPanel(page);
  await twoComments(page);
  // its empty input box, drawn now that the terminal is parked behind the chat
  await page.evaluate(([p, s]) => (window as unknown as TW).__omherMockOut(p as number, s as string), [pty, `\x1b[2J\x1b[H${IDLE_SCREEN}`] as const);
  // the agent rests (its output stopped) before the paste: a working agent would be refused, never waited on
  await expect.poll(() => page.evaluate((i) => (window as unknown as TW).__omherSessions.deliverLook(i)?.working, id), { timeout: 10_000 }).toBe(false);
  const before = (await writes()).length;
  await page.getByTestId("diff-comments-send").click();
  const row = page.locator(`[data-testid="diff-send-term"][data-session="${id}"]`);
  await expect(row).toHaveCount(1);
  await row.click();
  await expect(page.getByTestId("diff-comments-note")).toContainText("Nothing was sent");
  await expect(page.getByTestId("diff-comments-bar")).toHaveCount(0);
  await page.waitForTimeout(1500);
  const sent = (await writes()).slice(before);
  expect(sent).toEqual([`\x1b[200~${BUNDLE}\x1b[201~`]);
  expect(sent.join("")).not.toContain("\r");
});

// a fresh page per theme: the panel's open state is kept in the page, so a second open() would close it
for (const theme of ["dark", "light"] as const) {
  test(`Diff comments: the bar and two comments, ${theme} (OMHER_SHOTS only)`, async ({ page }) => {
    test.skip(!process.env.OMHER_SHOTS, "screenshots only");
    await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
    await open(page);
    await twoComments(page);
    await page.getByTestId("diff-comments-send").click();
    await expect(page.getByTestId("diff-send-menu")).toBeVisible();
    await page.getByTestId("details-panel").screenshot({ path: `${process.env.OMHER_SHOTS}/diffsend-${theme}.png` });
  });
}
