// Continue a TERMINALS Claude Code conversation on another computer (BOUNDARY rule 70), against the mock bridge and
// the page's mock hosts: the mock Remote machines list has one connected computer; the mock session host plays the
// shell's `move_check` (a read-only check there), `move_send` (stop the row's terminal, copy, check) and `rterm_start`.
// 1. a Claude Code row's menu offers "Continue on another computer…"; a Shell row's does not, nor any with the switch off;
// 2. the dialog checks first, then says which conversation, its size, where it goes, that its whole text goes there and
//    that the row here stops; Cancel moves nothing;
// 3. Move is held while Claude Code works;
// 4. Move stops the row here, hands the shell its terminal, closes it, and opens a row there with the conversation's id
//    and folder; after a reload that row comes back with them;
// 5. a check that refuses offers no Move; a copy that fails leaves the row here ended with why, and Restart continues it
//    here.
// A real computer cannot be reached from a test: the shell's scripts, copy and checks are covered by conv_move.rs.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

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

type Rec = { id: string; agent: string; status: string; error?: string; on?: string; agentSession?: string; moved?: { conv: string; cwd: string }; resumeFailed?: boolean; moving?: string };
type Call = { op: string; id?: number; on?: string; link?: string; conv?: string; pty?: number | null; moved?: { conv: string; cwd: string }; agent?: string; resume?: string; sessionId?: string };
type W = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null; getState(): { list: Rec[] } };
  __omherSessionCalls?: Call[];
  __omherMockAgentFacts?: Record<number, { status?: string; tail?: { turn?: string; changedAt: number } | null }>;
};
const list = (page: Page) => page.evaluate(() => (window as unknown as W).__omherSessions.getState().list);
const calls = (page: Page, op: string) => page.evaluate((o) => ((window as unknown as W).__omherSessionCalls ?? []).filter((c) => c.op === o), op);
const row = (page: Page, id: string) => page.getByTestId(`session-${id}`);
const CWD = "/Users/demo/web-app";

type Refusal = { code: string; why?: string; folder?: string; stopped?: boolean; maybeThere?: boolean };
async function open(page: Page, o: { refuse?: string | Refusal; fail?: string | Refusal; off?: boolean; moveMs?: number } = {}) {
  await page.addInitScript(
    ([refuse, fail, off, cwd, moveMs]) => {
      if (!sessionStorage.getItem("__kept")) {
        for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.term.folders", "omher.term", "omher.splits"]) localStorage.removeItem(k);
        localStorage.setItem("omher.mockPeers", JSON.stringify([{ id: "mini", label: "Mac mini", host: "demo@mini" }]));
        sessionStorage.setItem("__kept", "1");
      }
      if (off) localStorage.setItem("omher.term", JSON.stringify({ moveConv: false }));
      const w = window as unknown as Record<string, unknown>;
      w.__omherMockAgents = ["claude", "codex"];
      w.__omherMockMoveCwd = cwd;
      if (refuse) w.__omherMockMoveRefuse = { mini: refuse };
      if (fail) w.__omherMockMoveFail = { mini: fail };
      if (moveMs) w.__omherMockMoveMs = moveMs;
      // after a reload that stands for Restart to update: the link ids the shell's keeper gave back (rule 69)
      const kept = sessionStorage.getItem("__keptLinks");
      if (kept) w.__OMHER_KEPT__ = JSON.parse(kept);
    },
    [o.refuse ?? null, o.fail ?? null, !!o.off, CWD, o.moveMs ?? 0] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** A Claude Code terminal row in CWD, running, with its conversation id. */
async function claudeRow(page: Page): Promise<{ id: string; conv: string; pty: number }> {
  const id = (await page.evaluate((c) => (window as unknown as W).__omherSessions.startTerminal("claude", c), CWD))!;
  await expect(page.locator(`[data-testid="terminal"][data-session="${id}"] .xterm-rows`)).toContainText("(mock)");
  await expect.poll(async () => (await list(page)).find((r) => r.id === id)?.agentSession ?? null).not.toBeNull();
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const conv = (await list(page)).find((r) => r.id === id)!.agentSession!;
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  return { id, conv, pty };
}

async function menuOf(page: Page, id: string) {
  await row(page, id).click({ button: "right" });
  const menu = page.getByTestId("session-row-menu");
  await expect(menu).toBeVisible();
  return menu;
}

test("the menu offers it on a Claude Code row only; the dialog checks first, says what moves, and Cancel moves nothing", async ({ page }) => {
  await open(page);
  const a = await claudeRow(page);
  const menu = await menuOf(page, a.id);
  await expect(menu.getByTestId("session-move")).toHaveText("Continue on another computer…");
  await menu.getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await expect(dialog).toBeVisible();
  // the check ran with only where, the conversation id and the row's running terminal (the shell ties the two): nothing
  // is copied or stopped by it
  await expect(dialog).toHaveAttribute("data-step", "ready");
  expect(await calls(page, "move.check")).toEqual([{ op: "move.check", on: "mini", conv: a.conv, pty: a.pty }]);
  // the conversation by the name its row shows
  const name = await row(page, a.id).getByTestId("session-name").textContent();
  await expect(dialog.getByTestId("cmove-what")).toHaveText(`Move “${name}” (48 KB) to Mac mini, to continue in ${CWD}.`);
  await expect(dialog.getByTestId("cmove-text")).toHaveText(
    "Everything in the conversation will be on Mac mini: what you typed or pasted, and everything Claude Code read, ran or fetched in it (file contents, command output, web and MCP results), including any keys or passwords that appeared there.",
  );
  await expect(dialog.getByTestId("cmove-stop")).toHaveText("The row here will be stopped. Its file stays on this computer; continuing it here as well makes two separate conversations.");
  await expect(dialog.getByTestId("cmove-yes")).toHaveText("Move to Mac mini");
  await dialog.getByTestId("cmove-cancel").click();
  await expect(dialog).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(await calls(page, "move.send")).toHaveLength(0);
  expect((await list(page)).find((r) => r.id === a.id)?.status).toBe("running");
  // a Shell row has no such item
  const sh = (await page.evaluate((c) => (window as unknown as W).__omherSessions.startTerminal("shell", c), CWD))!;
  await expect.poll(async () => (await list(page)).find((r) => r.id === sh)?.status).toBe("running");
  const shellMenu = await menuOf(page, sh);
  await expect(shellMenu.getByTestId("session-move")).toHaveCount(0);
});

test("Move is held while Claude Code works, then stops the row here and continues the conversation there", async ({ page }) => {
  await open(page);
  const a = await claudeRow(page);
  await page.evaluate((p) => {
    ((window as unknown as W).__omherMockAgentFacts ??= {})[p] = { status: "busy", tail: { turn: "open", changedAt: -1 } };
  }, a.pty);
  await expect(row(page, a.id)).toHaveAttribute("data-agent-state", "working", { timeout: 6_000 });
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await expect(dialog).toHaveAttribute("data-step", "ready");
  await expect(dialog.getByTestId("cmove-busy")).toHaveText("Claude Code is working. Move it once its turn ends.");
  await expect(dialog.getByTestId("cmove-yes")).toBeDisabled();
  // its turn ends: Move is offered
  await page.evaluate((p) => {
    (window as unknown as W).__omherMockAgentFacts![p] = { status: "idle", tail: { turn: "done", changedAt: Date.now() - 60_000 } };
  }, a.pty);
  await expect(dialog.getByTestId("cmove-yes")).toBeEnabled({ timeout: 6_000 });
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveCount(0);
  // the shell was handed the row's own terminal to stop before the copy; the row here is gone
  expect(await calls(page, "move.send")).toEqual([{ op: "move.send", on: "mini", conv: a.conv, pty: a.pty }]);
  await expect(row(page, a.id)).toHaveCount(0);
  // a row on the Mac mini continues it, with only its id and folder added to rule 68's start
  await expect.poll(async () => (await list(page)).find((r) => r.on === "mini")?.moved ?? null).toEqual({ conv: a.conv, cwd: CWD });
  const there = (await list(page)).find((r) => r.on === "mini")!;
  await expect.poll(async () => (await calls(page, "rterm.start")).length).toBe(1);
  expect((await calls(page, "rterm.start"))[0]).toMatchObject({ on: "mini", moved: { conv: a.conv, cwd: CWD } });
  await expect(row(page, there.id)).toHaveAttribute("data-remote", "connected");
  // after a reload it comes back with the same conversation
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.resume") ?? "")).toContain(`"moved":{"conv":"${a.conv}"`);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await row(page, there.id).locator(".ss-open").click();
  await expect.poll(async () => (await calls(page, "rterm.start")).length).toBe(1);
  expect((await calls(page, "rterm.start"))[0]).toMatchObject({ on: "mini", moved: { conv: a.conv, cwd: CWD } });
});

test("a check that refuses offers no Move and moves nothing", async ({ page }) => {
  await open(page, { refuse: { code: "not_same_folder", folder: CWD, why: "/Users/demo/web-app is not a folder on that computer at that same path" } });
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await expect(dialog).toHaveAttribute("data-step", "refused");
  // the shell's code, in the person's words (the English line is only the fallback for a code the page does not know)
  await expect(dialog.getByTestId("cmove-why")).toHaveText(
    "Not moved to Mac mini; nothing changed. The folder /Users/demo/web-app is not there at that same path. Clone or move the project to that path there first.",
  );
  await expect(dialog.getByTestId("cmove-yes")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  expect(await calls(page, "move.send")).toHaveLength(0);
});

test("a copy that fails leaves the row here ended with why, nothing there, and Restart continues it here", async ({ page }) => {
  await open(page, { fail: { code: "arrived_wrong", why: "the copy on that computer did not match this file (its size or hash); nothing of it was kept there" } });
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveAttribute("data-step", "failed");
  await expect(dialog.getByTestId("cmove-why")).toHaveText(
    "Not moved to Mac mini. The copy there did not match this file; nothing of it was kept there. The row here is stopped; Restart continues it here.",
  );
  // the keyboard is on the card again: Esc closes it, and goes back to the row
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(row(page, a.id).locator(".ss-open")).toBeFocused();
  const r = (await list(page)).find((x) => x.id === a.id)!;
  expect(r.status).toBe("exited");
  expect(r.error).toBe("Not moved to Mac mini: The copy there did not match this file; nothing of it was kept there.");
  expect(r.agentSession).toBe(a.conv);
  // an ended row offers no move: the shell ties a move to a running terminal
  const ended = await menuOf(page, a.id);
  await expect(ended.getByTestId("session-move")).toHaveCount(0);
  await page.keyboard.press("Escape");
  expect((await list(page)).filter((x) => x.on === "mini")).toHaveLength(0);
  expect(await calls(page, "rterm.start")).toHaveLength(0);
  // Restart continues the same conversation here
  const before = (await calls(page, "start")).length;
  await page.evaluate((i) => (window as unknown as { __omherSessions: { restart(id: string): Promise<void> } }).__omherSessions.restart(i), a.id);
  await expect.poll(async () => (await calls(page, "start")).length).toBe(before + 1);
  // (the mock has no file of it, and nobody typed in it: Claude Code had not written it yet, so it starts again under the
  // same id, as any such row's Restart does; with its file there it is `--resume`)
  const again = (await calls(page, "start")).at(-1)!;
  expect(again.agent).toBe("claude");
  expect([again.resume, again.sessionId]).toContain(a.conv);
  await expect.poll(async () => (await list(page)).find((x) => x.id === a.id)?.status).toBe("running");
});

test("with Settings › Terminal's switch off the menu offers none; the switch is a Terminal row search finds", async ({ page }) => {
  await open(page, { off: true });
  const a = await claudeRow(page);
  const menu = await menuOf(page, a.id);
  await expect(menu.getByTestId("session-move")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.keyboard.press(`${(await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta" : "Control"}+,`);
  await page.getByTestId("settings-search").fill("continue conversation");
  await page.getByTestId("settings-result").filter({ hasText: "Continue on other computers" }).click();
  const r = page.getByTestId("term-move-conv-row");
  await expect(r).toBeInViewport();
  await expect(r.locator("xpath=preceding-sibling::*[1]")).toHaveAttribute("data-testid", "term-remote-terms-row");
});

test("a row kept running across an update cannot be moved until it is restarted, and the dialog says so", async ({ page }) => {
  await open(page);
  const a = await claudeRow(page);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.resume") ?? "")).toContain(a.conv);
  const link = (await page.evaluate((i) => (window as unknown as { __omherSessions: { getState(): { list: { id: string; linkId?: string }[] } } }).__omherSessions.getState().list.find((r) => r.id === i)?.linkId, a.id))!;
  // Restart to update kept its program: after the reload it is attached to it, and nothing was started for it
  await page.evaluate((l) => sessionStorage.setItem("__keptLinks", JSON.stringify([l])), link);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await row(page, a.id).locator(".ss-open").click();
  await expect.poll(async () => (await calls(page, "kept.attach")).length).toBe(1);
  await expect.poll(async () => (await list(page)).find((r) => r.id === a.id)?.status).toBe("running");
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await expect(dialog).toHaveAttribute("data-step", "refused");
  await expect(dialog.getByTestId("cmove-why")).toHaveText(
    "Not moved to Mac mini; nothing changed. This row kept running across the update, so omher cannot tell which conversation it holds. Restart the row, then move it.",
  );
  await expect(dialog.getByTestId("cmove-yes")).toHaveCount(0);
  // the shell was not even asked
  expect(await calls(page, "move.check")).toHaveLength(0);
});

test("Restart during a move starts nothing here; the row says it is moving and only the move decides how it ends", async ({ page }) => {
  await open(page, { moveMs: 6_000 });
  const b = await claudeRow(page);
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveAttribute("data-step", "moving");
  await expect(row(page, a.id).getByTestId("term-line")).toHaveText("Moving to Mac mini…");
  expect((await list(page)).find((r) => r.id === a.id)?.status).not.toBe("exited");
  const starts = (await calls(page, "start")).length;
  // Restart and Resume while it moves: nothing is started here
  await page.evaluate((i) => {
    const s = (window as unknown as { __omherSessions: { restart(id: string): Promise<void>; resume(id: string): Promise<void> } }).__omherSessions;
    void s.restart(i);
    void s.resume(i);
  }, a.id);
  // another row's "Continue on another computer…" opens no second card while it runs
  // (the card may cover b's row: the menu is opened and picked by its events, as a person's click would reach them)
  const box = (await row(page, b.id).boundingBox())!;
  await row(page, b.id).dispatchEvent("contextmenu", { clientX: box.x + 20, clientY: box.y + 8, button: 2 });
  await page.getByTestId("session-row-menu").getByTestId("session-move").dispatchEvent("click");
  await expect(page.getByTestId("cmove-dialog")).toHaveCount(1);
  await expect(dialog).toHaveAttribute("data-step", "moving");
  // the move ends: the row there opens, the row here closes, nothing was started here meanwhile
  await expect(dialog).toHaveCount(0, { timeout: 15_000 });
  await expect(row(page, a.id)).toHaveCount(0);
  await expect.poll(async () => (await calls(page, "rterm.start")).length).toBe(1);
  expect((await calls(page, "start")).length).toBe(starts);
});

test("a refusal before the row was stopped leaves it running with nothing changed", async ({ page }) => {
  await open(page, { fail: { code: "now_other", stopped: false, why: "this row's Claude Code now holds another conversation (after /clear or /resume)" } });
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveAttribute("data-step", "refused");
  await expect(dialog.getByTestId("cmove-why")).toHaveText(
    "Not moved to Mac mini; nothing changed. This row's Claude Code now holds another conversation (after /clear or /resume).",
  );
  const r = (await list(page)).find((x) => x.id === a.id)!;
  expect(r.status).toBe("running");
  expect(r.error).toBeUndefined();
  // its terminal was neither stopped nor closed here, and it still takes keys
  expect((await calls(page, "close")).filter((c) => c.id === a.pty)).toHaveLength(0);
  await page.keyboard.press("Escape");
  await page.locator(`[data-testid="terminal"][data-session="${a.id}"] .xterm-helper-textarea`).focus();
  await page.keyboard.type("hi");
  await expect.poll(async () => (await calls(page, "write")).filter((c) => c.id === a.pty).length).toBeGreaterThan(0);
});

test("a copy that may have landed says to look there before Restart here, not that it did not move", async ({ page }) => {
  await open(page, { fail: { code: "unconfirmed", stopped: true, maybeThere: true, why: "that computer did not confirm the copy; the conversation may now be on that computer" } });
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveAttribute("data-step", "failed");
  await expect(dialog.getByTestId("cmove-why")).toHaveText(
    "The copy may have reached Mac mini. That computer did not confirm the copy. Look there before you press Restart here: continuing in both places makes two separate conversations.",
  );
  const r = (await list(page)).find((x) => x.id === a.id)!;
  expect(r.status).toBe("exited");
  expect(r.error).toBe("May have been copied to Mac mini: look there before Restart here. That computer did not confirm the copy.");
});

test("a row closed while its move ran, then undone after the move was refused, is not left moving", async ({ page }) => {
  // review X1: the refusal comes before the stop while the row waits in its undo window
  await open(page, { moveMs: 2_500, fail: { code: "now_other", stopped: false, why: "this row's Claude Code now holds another conversation" } });
  await page.evaluate(() => ((window as unknown as { __omherCloseGraceMs: number }).__omherCloseGraceMs = 20_000));
  const a = await claudeRow(page);
  await (await menuOf(page, a.id)).getByTestId("session-move").click();
  const dialog = page.getByTestId("cmove-dialog");
  await dialog.getByTestId("cmove-yes").click();
  await expect(dialog).toHaveAttribute("data-step", "moving");
  // the row's x while it moves: into its undo window
  await row(page, a.id).dispatchEvent("mouseover");
  await row(page, a.id).getByTestId("session-close").dispatchEvent("click");
  await expect(row(page, a.id)).toHaveCount(0);
  await expect(dialog).toHaveAttribute("data-step", "refused", { timeout: 10_000 });
  await page.keyboard.press("Escape");
  await page.getByTestId(`close-toast-${a.id}`).getByTestId("close-toast-undo").click();
  await expect(row(page, a.id)).toBeVisible();
  const r = (await list(page)).find((x) => x.id === a.id)!;
  expect(r.moving).toBeUndefined();
  expect(r.status).toBe("running");
  // and the row takes its menu's move again
  await expect((await menuOf(page, a.id)).getByTestId("session-move")).toBeVisible();
});
