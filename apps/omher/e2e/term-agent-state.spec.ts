// A TERMINALS Claude Code or Codex row says what state its CLI is really in (mock host; agentState.ts, rule 58): the
// test tells the mock shell what `claude agents --json` and the conversation's tail would say for a row's pty
// (`__omherMockAgentFacts`), and the row follows within a poll: amber "needs you" for a permission wait (and Needs you
// lists it, once, with the Dock count), the green check for a finished turn, the red mark with "Limited until …" or
// "Signed out: sign in again" on its second line, and working while the list says busy. The status file of rule 34
// gains the wait kind. A plain idle prompt is never "needs you".
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type Facts = {
  status?: "busy" | "waiting" | "idle" | null;
  waitingFor?: string | null;
  listAt?: number | null;
  tail?: { turn?: string | null; error?: { kind: string; text: string } | null; question?: boolean; model?: string | null; changedAt: number } | null;
  hook?: { event: string; at: number; tool?: string } | null;
};
type W = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null; getState(): { list: { id: string; model?: string; linkId?: string }[] } };
  __omherMockAgentFacts?: Record<number, Facts>;
  __omherAgentStateAsks?: { pty: number; agent: string; conversation?: string; list: boolean; hooks?: boolean }[][];
  __omherSessionCalls?: { op: string; agent?: string; hooks?: boolean }[];
  __omherShareFiles?: Record<string, { state: string; wait?: string }>;
  __omherBadge?: number;
};

const start = (page: Page, agent: string, cwd: string) => page.evaluate(([a, c]) => (window as unknown as W).__omherSessions.startTerminal(a, c), [agent, cwd] as const);
const tell = (page: Page, pty: number, f: Facts) =>
  page.evaluate(([p, x]) => {
    const w = window as unknown as W;
    (w.__omherMockAgentFacts ??= {})[p as number] = x as Facts;
  }, [pty, f] as const);
const row = (page: Page, id: string) => page.getByTestId(`session-${id}`);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
/** The poll runs every 2 s; a change shows within about one poll. */
const POLL = { timeout: 6_000 };

async function claudeRow(page: Page, cwd: string): Promise<{ id: string; pty: number }> {
  const id = (await start(page, "claude", cwd))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  return { id, pty };
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a row follows its CLI's own words: needs you, done, limited, signed out, working", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page, "/home/you/code/web-app");
  // a row the shell says nothing of keeps today's face, and the page asks the shell about it with the list allowed
  await expect.poll(() => page.evaluate(() => (window as unknown as W).__omherAgentStateAsks?.length ?? 0), POLL).toBeGreaterThan(0);
  const asked = await page.evaluate(() => (window as unknown as W).__omherAgentStateAsks!.at(-1)!);
  expect(asked).toEqual([expect.objectContaining({ pty: a.pty, agent: "claude", list: true })]);
  await expect(row(page, a.id)).not.toHaveAttribute("data-agent-state", /.+/);

  // waiting for a permission: amber, listed in Needs you once, the status file says what for
  const before = await page.evaluate(() => (window as unknown as W).__omherBadge ?? 0);
  await tell(page, a.pty, { status: "waiting", waitingFor: "permission", tail: { turn: "open", model: "claude-opus-5-5", changedAt: -1 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "waiting", POLL);
  await expect(row(page, a.id)).toHaveAttribute("data-wait", "permission");
  await expect(row(page, a.id).getByTestId("term-status")).toHaveAttribute("data-status", "bell");
  await expect(page.getByTestId("needs-strip")).toBeVisible();
  await expect(page.getByTestId("needs-line")).toContainText("web-app · Claude Code");
  await expect.poll(() => page.evaluate(() => (window as unknown as W).__omherBadge ?? 0)).toBe(before + 1);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-item")).toHaveCount(1);
  await expect(page.getByTestId("needs-item")).toContainText("Waiting for your approval");
  await page.keyboard.press("Escape");
  const link = await page.evaluate((i) => (window as unknown as W).__omherSessions.getState().list.find((r) => r.id === i)?.linkId, a.id);
  await expect.poll(() => page.evaluate((l) => (window as unknown as W).__omherShareFiles?.[l as string], link), POLL).toMatchObject({ state: "waiting", wait: "permission" });
  // the model its transcript names is kept with the row (the account switch's model-scoped limits)
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.getState().list.find((r) => r.id === i)?.model, a.id)).toBe("claude-opus-5-5");

  // answered: it works again, and the ask leaves
  await tell(page, a.pty, { status: "busy", tail: { turn: "open", changedAt: -1 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "working", POLL);
  await expect(row(page, a.id).getByTestId("term-status")).toHaveAttribute("data-status", "busy");
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  await expect.poll(() => page.evaluate((l) => (window as unknown as W).__omherShareFiles?.[l as string]?.state, link), POLL).toBe("working");

  // a plain idle prompt after a finished turn: done, quiet, never "needs you"
  await tell(page, a.pty, { status: "idle", tail: { turn: "done", changedAt: Date.now() - 60_000 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "done", POLL);
  await expect(row(page, a.id).getByTestId("term-status")).toHaveAttribute("data-status", "ok");
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  // a bare `waiting` with nothing named is not an approval (and no transcript known: plain idle)
  await tell(page, a.pty, { status: "waiting", tail: null });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "idle", POLL);
  await expect(row(page, a.id)).not.toHaveAttribute("data-wait", /.+/);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  // a limit: the red mark, and the reset time on the row's second line
  await tell(page, a.pty, { status: "idle", tail: { turn: "stopped", error: { kind: "limit", text: "You've hit your weekly limit · resets Nov 30 at 5pm (Asia/Seoul)" }, changedAt: Date.now() - 60_000 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "limited", POLL);
  await expect(row(page, a.id).getByTestId("term-status")).toHaveAttribute("data-status", "err");
  await expect(row(page, a.id).getByTestId("term-line")).toHaveText("Limited until Nov 30 at 5pm (Asia/Seoul)");
  await expect(row(page, a.id).getByTestId("term-line")).toHaveAttribute("data-why", "true");

  // signed out
  await tell(page, a.pty, { status: "idle", tail: { turn: "stopped", error: { kind: "auth", text: "Login expired · Please run /login" }, changedAt: Date.now() - 60_000 } });
  await expect(row(page, a.id).getByTestId("term-line")).toHaveText("Signed out: sign in again", POLL);
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "signedOut");
});

test("a Codex row's open question is a question in Needs you", async ({ page }) => {
  await openApp(page);
  const id = (await start(page, "codex", "/home/you/code/api-server"))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  await tell(page, pty, { tail: { turn: "open", question: true, changedAt: -1 } });
  await expect(row(page, id)).toHaveAttribute("data-wait", "question", POLL);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-item").getByTestId("needs-tag")).toHaveText("Question");
  await expect(page.getByTestId("needs-item")).toContainText("Has a question for you");
  // Codex has no list: the page never asks for one
  const asks = await page.evaluate(() => (window as unknown as W).__omherAgentStateAsks!.flat().filter((a) => a.agent === "codex"));
  expect(asks.every((a) => !a.list)).toBe(true);
});

test("Claude Code's own hooks (rule 66): off by default; on, a new approval shows at once, a newer reading wins; off again, nothing is asked", async ({ page }) => {
  await openApp(page);
  const lastStart = () => page.evaluate(() => ((window as unknown as W).__omherSessionCalls ?? []).filter((c) => c.op === "start").at(-1));
  // off by default: a Claude Code starts without hooks and no record is asked for
  const plain = await claudeRow(page, "/home/you/code/docs");
  expect((await lastStart())!.hooks).toBeUndefined();
  await expect.poll(() => page.evaluate((p) => (window as unknown as W).__omherAgentStateAsks?.at(-1)?.some((x) => x.pty === p), plain.pty), POLL).toBe(true);
  expect(await page.evaluate(() => (window as unknown as W).__omherAgentStateAsks!.flat().some((x) => x.hooks))).toBe(false);
  // turned on in Settings › Terminal (found by search; Off is shown first)
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-search").fill("approval boundary");
  await page.getByTestId("settings-result").filter({ hasText: "Claude Code hooks" }).click();
  const sw = page.getByTestId("term-claude-hooks");
  await expect(sw.getByRole("radio", { name: "Off" })).toHaveAttribute("aria-checked", "true");
  await sw.getByRole("radio", { name: "On" }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  const a = await claudeRow(page, "/home/you/code/web-app");
  // a Claude Code started now carries the hooks (the shell adds them; the mock logs the flag)
  expect(await lastStart()).toMatchObject({ agent: "claude", hooks: true });
  // the page asks for the row's hook record
  await expect.poll(() => page.evaluate((p) => (window as unknown as W).__omherAgentStateAsks?.at(-1)?.find((x) => x.pty === p)?.hooks, a.pty), POLL).toBe(true);

  // the list (3 s old) still says busy and the transcript has not moved; the approval opened since: needs you now
  const now = await page.evaluate(() => Date.now());
  await tell(page, a.pty, { status: "busy", listAt: now - 3_000, tail: { turn: "open", changedAt: now - 2_000 }, hook: { event: "permission", at: -1, tool: "Bash" } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "waiting", POLL);
  await expect(row(page, a.id)).toHaveAttribute("data-wait", "permission");
  await expect(page.getByTestId("needs-strip")).toBeVisible();

  // the transcript moved after it (the approval was answered): the newer reading decides, the ask leaves
  await tell(page, a.pty, { status: "busy", listAt: Date.now() + 1_000, tail: { turn: "open", changedAt: Date.now() + 1_000 }, hook: { event: "permission", at: now } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "working", POLL);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  // the turn finished: done at once, though the transcript changed just now (rule 58 alone would wait 5 s)
  await tell(page, a.pty, { status: "idle", listAt: -1, tail: { turn: "done", changedAt: -1 }, hook: { event: "stop", at: -1 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "done", POLL);

  // switched off again: no record is asked for, and the other sources decide
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-search").fill("approval boundary");
  await page.getByTestId("settings-result").filter({ hasText: "Claude Code hooks" }).click();
  await page.getByTestId("term-claude-hooks").getByRole("radio", { name: "Off" }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  await tell(page, a.pty, { status: "busy", listAt: Date.now() - 3_000, tail: { turn: "open", changedAt: Date.now() - 2_000 }, hook: { event: "permission", at: -1 } });
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "working", POLL);
  await expect.poll(() => page.evaluate((p) => (window as unknown as W).__omherAgentStateAsks?.at(-1)?.find((x) => x.pty === p)?.hooks, a.pty), POLL).toBeUndefined();
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  // a Claude Code started now gets no hooks
  await claudeRow(page, "/home/you/code/api-server");
  expect((await lastStart())!.hooks).toBeUndefined();
});

test("any program's own OSC 7501 report (rule 79): blocked waits in Needs you with its message, working clears it", async ({ page }) => {
  await openApp(page);
  const id = (await start(page, "shell", "/home/you/code/web-app"))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("login shell in");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  const out = (d: string) => page.evaluate(([p, x]) => (window as unknown as { __omherMockOut(p: number, d: string): boolean }).__omherMockOut(p as number, x as string), [pty, d] as const);
  const msg = Buffer.from("Apply 3 to add, 1 to change?", "utf8").toString("base64");
  expect(await out(`\x1b]7501;state=blocked:kind=permission:app=terraform:msg=${msg}\x1b\\`)).toBe(true);
  await expect(row(page, id)).toHaveAttribute("data-agent-state", "waiting");
  await expect(row(page, id)).toHaveAttribute("data-wait", "permission");
  await expect(row(page, id).getByTestId("term-status")).toHaveAttribute("data-status", "bell");
  await page.getByTestId("needs-strip").click();
  const item = page.getByTestId("needs-item");
  await expect(item).toHaveCount(1);
  await expect(item).toHaveAttribute("data-from", "report");
  await expect(item).toContainText("Apply 3 to add, 1 to change?");
  // no answer buttons: omher cannot know the program's choices
  await expect(page.getByTestId("needs-term-acts")).toHaveCount(0);
  await page.keyboard.press("Escape");
  // the escape drew nothing on the screen
  await expect(term(page, id).locator(".xterm-rows")).not.toContainText("7501");
  // working: the wait leaves Needs you and the row works
  await out("\x1b]7501;state=working\x07");
  await expect(row(page, id)).toHaveAttribute("data-agent-state", "working");
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  // clear: back to what the output shows
  await out("\x1b]7501;state=clear\x1b\\");
  await expect(row(page, id)).not.toHaveAttribute("data-agent-state", /.+/);
});
