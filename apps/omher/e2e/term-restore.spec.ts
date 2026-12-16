// TERMINALS restore (mock host): a Claude Code terminal starts under an id omher made (`--session-id`), and after
// omher restarts (a reload with the same storage; the mock host starts empty, as the shell does) it continues that
// conversation (`--resume <same id>`) in the same folder, once (one nobody typed in: e2e/term-resume-fail.spec.ts);
// a Codex terminal asks the shell which conversation its own Codex holds open (5 s after it starts, then every 15 s)
// and continues it (`codex resume <id>`) the same way; no other terminal's conversation ever comes to it, whatever order Codex writes in or rows close or exit; an Antigravity
// terminal learns the conversation file its own Antigravity holds open the same way (`agy --conversation <id>`), two in one folder each their own; an agent without its own conversation comes back
// paused as before. A Shell row where the person ran Claude Code (or Codex, or omh) keeps that CLI and the conversation
// the shell names for it, and after a restart its fresh shell types `claude --resume <id>` once; a plain Shell row
// types nothing. Each terminal's scrollback is kept by the shell (`history.*` calls; the mock keeps it in this
// page's storage) and written back, dimmed, under a "--- restored <time> ---" line before the new output; closing
// removes it; Settings > Terminal turns it off. The bottom panel's tabs come back with their folders and scrollback.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const FOLDER = "/home/you/code/web-app";
const UUID4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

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

type Call = { op: string; agent?: string; cwd?: string; resume?: string; sessionId?: string; account?: string; key?: string; data?: string; keep?: string[] };
const calls = (page: Page) => page.evaluate(() => ((window as unknown as { __omherSessionCalls?: Call[] }).__omherSessionCalls ?? []));
const starts = async (page: Page) => (await calls(page)).filter((c) => c.op === "start");
const saved = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.resume") || "null"));

async function open(page: Page) {
  await page.addInitScript((folder) => {
    if (!sessionStorage.getItem("__kept")) {
      for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.termpanel.tabs", "__omherMockHistory", "omher.term"]) localStorage.removeItem(k);
      sessionStorage.setItem("__kept", "1");
    }
    const w = window as unknown as Record<string, unknown>;
    w.__omherPickFolder = folder;
    w.__omherMockAgents = ["claude", "codex", "grok", "omh", "pi", "agy", "omp", "copilot", "gemini"];
    if (sessionStorage.getItem("__oldGemini")) w.__omherMockNoSessionId = ["gemini"];
  }, FOLDER);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** Start `agent` from the TERMINALS + menu in FOLDER; its session id. */
async function newTerm(page: Page, agent: string): Promise<string> {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  return (await page.getByTestId("terminal").getAttribute("data-session"))!;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a Claude Code terminal starts under an id omher made and continues it after a restart, once", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "claude");
  const first = await starts(page);
  expect(first).toHaveLength(1);
  expect(first[0]).toMatchObject({ agent: "claude", cwd: FOLDER });
  expect(first[0].resume).toBeUndefined();
  const conv = first[0].sessionId!;
  expect(conv).toMatch(UUID4);
  // the person says something, so Claude Code writes the conversation (it writes nothing before the first message)
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("hello");
  await page.keyboard.press("Enter");
  await expect(page.locator(".xterm-rows").last()).toContainText("you said");
  // the id is kept with the session, and it was running
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)).toMatchObject({ agent: "claude", agentSession: conv, running: true });

  await page.reload();
  await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  // it starts by itself, continuing the same conversation in the same folder: no new id, no Resume button
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", cwd: FOLDER, resume: conv })]);
  expect((await starts(page))[0].sessionId).toBeUndefined();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.getByTestId("session-paused")).toHaveCount(0);
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  await page.waitForTimeout(300);
  expect(await starts(page)).toHaveLength(1);
  // the id stays the same across a second restart
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)?.agentSession).toBe(conv);
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", resume: conv })]);
});

const A = "01a1f29c-c5b1-7301-a199-2dd07ff4b024";
const B = "01a1f29c-c5b1-7301-a199-2dd07ff4b025";
const C = "01a1f29c-c5b1-7301-a199-2dd07ff4b026";
const ptyOf = (page: Page, id: string) => page.evaluate((i) => (window as unknown as { __omherSessions: { ptyOf(id: string): number | null } }).__omherSessions.ptyOf(i), id);
/** The Codex now running in session `id`'s terminal holds conversation `conv`'s rollout open, as a real one does once
 *  it answered its first prompt. */
async function holds(page: Page, id: string, conv: string) {
  const pty = await ptyOf(page, id);
  expect(pty).not.toBeNull();
  await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockCodexOwn?: Record<number, string> }).__omherMockCodexOwn ??= {})[p as number] = c as string), [pty, conv] as const);
}
/** What the page asked the shell about its Codex terminals' conversations. */
const asks = (page: Page) => page.evaluate(() => ((window as unknown as { __omherPastReads?: { op: string; agent: string; pty?: number }[] }).__omherPastReads ?? []).filter((r) => r.op === "own"));
const conv = async (page: Page, id: string) => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)?.agentSession;
async function closeRow(page: Page, id: string) {
  const card = page.getByTestId(`session-${id}`);
  await card.hover();
  await card.getByTestId("session-close").click();
  await page.getByTestId(`session-confirm-${id}`).getByTestId("session-stop").click();
  await expect(card).toHaveCount(0);
}

test("a Codex terminal learns its conversation from its own Codex and continues it after a restart", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const id = await newTerm(page, "codex");
  const first = await starts(page);
  expect(first).toEqual([expect.objectContaining({ agent: "codex", cwd: FOLDER })]);
  expect(first[0].resume).toBeUndefined();
  expect(first[0].sessionId).toBeUndefined();
  // its Codex answers the first prompt and holds its rollout open; 5 s after the start the page asks the shell
  await holds(page, id, A);
  await expect.poll(() => conv(page, id), { timeout: 15_000 }).toBe(A);
  // the ask named only this terminal's pty
  const pty = await ptyOf(page, id);
  await page.waitForTimeout(300);
  expect(await asks(page)).toEqual([{ op: "own", agent: "codex", pty }]);

  await page.reload();
  await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  // it starts by itself as `codex resume <id>` in the same folder, and keeps tracking its conversation for /resume or /new
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "codex", cwd: FOLDER, resume: A })]);
  const resumedPty = await ptyOf(page, id);
  expect(resumedPty).not.toBeNull();
  // switching to another conversation in the resumed Codex updates the kept id; a null answer never clears it
  await expect.poll(async () => (await asks(page)).filter((r) => r.pty === resumedPty).length, { timeout: 15_000 }).toBeGreaterThanOrEqual(1);
  expect(await conv(page, id)).toBe(A);
  await holds(page, id, B);
  await expect.poll(() => conv(page, id), { timeout: 20_000 }).toBe(B);
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "codex", cwd: FOLDER, resume: B })]);
});

test("two Codex terminals in one folder each learn only their own conversation, whichever Codex writes first", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const a = await newTerm(page, "codex");
  const b = await newTerm(page, "codex");
  // the second terminal's Codex answers first; the first one's has no rollout yet when both ask
  await holds(page, b, B);
  await expect.poll(() => conv(page, b), { timeout: 15_000 }).toBe(B);
  await expect.poll(async () => (await asks(page)).length, { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  await flush(page);
  expect(await conv(page, a)).toBeUndefined();
  // then the first one's writes its own: it learns that one at its next ask, never the other's
  await holds(page, a, A);
  await expect.poll(() => conv(page, a), { timeout: 20_000 }).toBe(A);
  expect(await conv(page, b)).toBe(B);
  // each ask named one of the two terminals' own ptys, nothing else
  const ptys = [await ptyOf(page, a), await ptyOf(page, b)];
  expect([...new Set((await asks(page)).map((r) => r.pty))].sort()).toEqual([...ptys].sort());
  await page.reload();
  await expect.poll(async () => (await starts(page)).length).toBe(2);
  expect((await starts(page)).map((c) => c.resume).sort()).toEqual([A, B]);
  expect([await conv(page, a), await conv(page, b)]).toEqual([A, B]);
});

test("closing one of two Codex terminals in a folder never hands its conversation to the other", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const a = await newTerm(page, "codex");
  const b = await newTerm(page, "codex");
  // the second one's Codex wrote its conversation, and that terminal is closed before it asked
  await holds(page, b, B);
  const closedPty = await ptyOf(page, b);
  await closeRow(page, b);
  await expect.poll(async () => (await asks(page)).length, { timeout: 15_000 }).toBeGreaterThanOrEqual(1);
  await flush(page);
  expect(await conv(page, a)).toBeUndefined();
  // the one left learns its own once its Codex writes it
  await holds(page, a, A);
  await expect.poll(() => conv(page, a), { timeout: 20_000 }).toBe(A);
  expect((await asks(page)).map((r) => r.pty)).not.toContain(closedPty);
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "codex", resume: A })]);
});

test("a Codex that exits to the shell gives its conversation to no other terminal, and its shell row is not resumed", async ({ page }) => {
  await open(page);
  const a = await newTerm(page, "codex");
  const b = await newTerm(page, "codex");
  // the second one's Codex wrote its conversation, then ends (/exit) before it asked: its row goes on as its shell
  await holds(page, b, B);
  const codexPty = await ptyOf(page, b);
  await page.evaluate(async (p) => {
    const m = await import("/src/sessions/host.ts" as string);
    await m.getHost().write(p, "/exit\r");
  }, codexPty);
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === b)?.agent).toBe("shell");
  await expect.poll(() => ptyOf(page, b)).not.toBe(codexPty);
  // the person types codex in that shell: the row shows Codex, and as a Shell row asks only about its own new Codex
  const shellPty = await ptyOf(page, b);
  await page.evaluate((p) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string }): void }).__omherEmitSessionFg({ id: p!, agent: "codex" }), shellPty);
  await expect(page.getByTestId(`session-${b}`).getByTestId("term-row-mark")).toHaveAttribute("data-agent", "codex");
  // the first one asks after 5 s: its Codex holds nothing yet, so it learns nothing, and never the other's
  await expect.poll(async () => (await asks(page)).length, { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  await flush(page);
  expect([await conv(page, a), await conv(page, b)]).toEqual([undefined, undefined]);
  expect((await saved(page))?.sessions?.find((s: { id: string }) => s.id === b)).toMatchObject({ agent: "shell", fgCli: "codex" });
  expect((await saved(page))?.sessions?.find((s: { id: string }) => s.id === b)?.fgSession).toBeUndefined();
  expect(new Set((await asks(page)).map((r) => r.pty))).toEqual(new Set([await ptyOf(page, a), shellPty]));
  // after a restart neither continues anything: both come back paused
  await page.reload();
  await expect(page.getByTestId(`session-${a}`)).toBeVisible();
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
});

test("a Codex terminal started after another closed in its folder learns its own conversation", async ({ page }) => {
  await open(page);
  // the first one never wrote a conversation and is closed
  const first = await newTerm(page, "codex");
  await closeRow(page, first);
  const second = await newTerm(page, "codex");
  expect(second).not.toBe(first);
  await holds(page, second, B);
  await expect.poll(() => conv(page, second), { timeout: 15_000 }).toBe(B);
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "codex", resume: B })]);
});

test("Resume right after a restart learns only the new Codex's own conversation", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const a = await newTerm(page, "codex");
  const b = await newTerm(page, "codex");
  // the second one's Codex wrote a conversation and was closed; the first never learned one
  await holds(page, b, B);
  await closeRow(page, b);
  await flush(page);
  expect(await conv(page, a)).toBeUndefined();
  await page.reload();
  await page.getByTestId(`session-${a}`).locator(".ss-open").click();
  await expect(page.getByTestId("session-paused")).toBeVisible();
  expect(await starts(page)).toEqual([]);
  // Resume at once: a new Codex, which holds nothing until it answers, so nothing is learned
  await page.getByTestId("session-resume").click();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "codex" })]);
  expect((await starts(page))[0].resume).toBeUndefined();
  await expect.poll(async () => (await asks(page)).length, { timeout: 15_000 }).toBe(1);
  await flush(page);
  expect(await conv(page, a)).toBeUndefined();
  // once it answers, its own conversation is the one kept
  await holds(page, a, C);
  await expect.poll(() => conv(page, a), { timeout: 20_000 }).toBe(C);
});

/** The Antigravity now running in session `id`'s terminal holds conversation `conv`'s file open, as a real one does
 *  once it got its first prompt. */
async function agyOn(page: Page, id: string, conv: string) {
  const pty = await ptyOf(page, id);
  expect(pty).not.toBeNull();
  await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockAgyOwn?: Record<number, string> }).__omherMockAgyOwn ??= {})[p as number] = c as string), [pty, conv] as const);
}

test("an Antigravity terminal learns its conversation and continues it by itself after a restart, no Resume", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "agy");
  const first = await starts(page);
  expect(first).toEqual([expect.objectContaining({ agent: "agy", cwd: FOLDER })]);
  expect(first[0].resume).toBeUndefined();
  expect(first[0].sessionId).toBeUndefined();
  await agyOn(page, id, A);
  await expect.poll(() => conv(page, id), { timeout: 15_000 }).toBe(A);
  const pty = await ptyOf(page, id);
  await page.waitForTimeout(300);
  expect(await asks(page)).toEqual([{ op: "own", agent: "agy", pty }]);

  await page.reload();
  await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  // it starts by itself as `agy --conversation <id>` in the same folder: no Resume button
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "agy", cwd: FOLDER, resume: A })]);
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.getByTestId("session-paused")).toHaveCount(0);
  await expect(screen(page)).toContainText(/--- restored .+ ---/);
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
});

test("two Antigravity terminals in one folder each learn their own conversation and continue it after a restart", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const a = await newTerm(page, "agy");
  const b = await newTerm(page, "agy");
  // the second one's Antigravity got its first prompt and holds its conversation open; the first one's holds none yet
  await agyOn(page, b, B);
  await expect.poll(() => conv(page, b), { timeout: 15_000 }).toBe(B);
  await expect.poll(async () => (await asks(page)).length, { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  await flush(page);
  // another row's conversation in the same folder never comes to it
  expect(await conv(page, a)).toBeUndefined();
  await agyOn(page, a, A);
  await expect.poll(() => conv(page, a), { timeout: 20_000 }).toBe(A);
  expect(await conv(page, b)).toBe(B);
  // each ask named one of the two terminals' own ptys, nothing else
  const ptys = [await ptyOf(page, a), await ptyOf(page, b)];
  expect([...new Set((await asks(page)).map((r) => r.pty))].sort()).toEqual([...ptys].sort());
  expect((await asks(page)).every((r) => r.agent === "agy")).toBe(true);

  // after a restart each starts by itself as `agy --conversation <its own id>`, in the same folder
  await page.reload();
  await expect.poll(async () => (await starts(page)).length).toBe(2);
  expect((await starts(page)).map((c) => [c.agent, c.cwd, c.resume]).sort()).toEqual([["agy", FOLDER, A], ["agy", FOLDER, B]]);
  expect([await conv(page, a), await conv(page, b)]).toEqual([A, B]);
  // each row's new program is its own: row a's terminal runs the one started with A, b's the one with B
  for (const [id, c] of [[a, A], [b, B]] as const) {
    await expect.poll(() => ptyOf(page, id)).not.toBeNull();
    const pty = await ptyOf(page, id);
    const own = await page.evaluate((p) => ((window as unknown as { __omherSessionCalls?: { op: string; id?: number; resume?: string }[] }).__omherSessionCalls ?? []).find((x) => x.op === "start" && x.id === p)?.resume, pty);
    expect(own).toBe(c);
  }
});

test("a Grok terminal starts under an id omher made: used, it continues by --resume after a restart; unused, a new one starts", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "grok");
  const first = await starts(page);
  expect(first).toEqual([expect.objectContaining({ agent: "grok", cwd: FOLDER })]);
  expect(first[0].resume).toBeUndefined();
  const made = first[0].sessionId!;
  expect(made).toMatch(UUID4);
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)).toMatchObject({ agentSession: made, running: true });
  // nobody typed in it: after a restart it starts by itself, under a new id (Grok has nothing to continue)
  await page.reload();
  await expect.poll(async () => (await starts(page)).length).toBe(1);
  const fresh = (await starts(page))[0];
  expect(fresh).toMatchObject({ agent: "grok", cwd: FOLDER });
  expect(fresh.resume).toBeUndefined();
  expect(fresh.sessionId).toMatch(UUID4);
  expect(fresh.sessionId).not.toBe(made);
  // the person says something in it: the next restart continues that conversation, by itself, with no Resume
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("hello");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)).toMatchObject({ agentSession: fresh.sessionId, used: true });
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "grok", cwd: FOLDER, resume: fresh.sessionId })]);
  expect((await starts(page))[0].sessionId).toBeUndefined();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("session-paused")).toHaveCount(0);
});

test("a Gemini CLI from before --session-id starts once more without it, keeps no id, and comes back paused", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("__oldGemini", "1"));
  await open(page);
  const id = await newTerm(page, "gemini");
  // it refused the option and ended at once: started again, without an id, and it runs
  await expect.poll(async () => (await starts(page)).length).toBe(2);
  const [first, second] = await starts(page);
  expect(first).toMatchObject({ agent: "gemini", cwd: FOLDER });
  expect(first.sessionId).toMatch(UUID4);
  expect(second).toMatchObject({ agent: "gemini", cwd: FOLDER });
  expect(second.sessionId).toBeUndefined();
  await expect(screen(page)).toContainText("did not take a conversation id");
  await expect(page.locator("[data-testid=terminal] .xterm-rows").last()).toContainText("(mock)");
  // the first start's save (with its id) can still be the one stored: wait for the retry's save, which drops it
  await expect
    .poll(async () => {
      const row = (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id);
      return row && { agent: row.agent, running: row.running, agentSession: row.agentSession ?? null };
    })
    .toEqual({ agent: "gemini", running: true, agentSession: null });
  // the next Gemini terminal of this page gets no id at all
  await newTerm(page, "gemini");
  expect((await starts(page)).slice(2)).toEqual([expect.not.objectContaining({ sessionId: expect.anything() })]);
  // with no id it comes back paused after a restart, as before
  await page.reload();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("session-paused")).toBeVisible();
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
});

test("a Copilot CLI terminal opens the same --session-id again after a restart, by itself", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "copilot");
  const made = (await starts(page))[0].sessionId!;
  expect(made).toMatch(UUID4);
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)).toMatchObject({ agentSession: made, running: true });
  await page.reload();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "copilot", cwd: FOLDER, sessionId: made })]);
  expect((await starts(page))[0].resume).toBeUndefined();
});

test("oh-my-pi comes back paused and Enter on the focused pane resumes it once", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "omp");
  expect((await starts(page))[0].sessionId).toBeUndefined();
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id)?.running).toBe(true);
  await page.reload();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("session-paused")).toBeVisible();
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
  await page.getByTestId("session-idle").press("Enter");
  await expect(screen(page)).toContainText("(mock)");
  await expect(page.getByTestId("session-paused")).toHaveCount(0);
  expect(await starts(page)).toEqual([expect.objectContaining({ agent: "omp", cwd: FOLDER })]);
});

test("a paused terminal keeps dimmed history readable above Resume and starts nothing until asked", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "omp");
  await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
  await expect.poll(async () => (await calls(page)).some((c) => c.op === "history.save" && c.key === id && !!c.data?.includes("(mock)"))).toBe(true);
  await page.reload();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  const footer = page.getByTestId("session-paused");
  const scrollback = page.getByTestId("session-paused-history");
  const kept = scrollback.locator(".xterm-rows");
  await expect(kept).toContainText("(mock)");
  await expect(kept).toContainText(/--- restored .+ ---/);
  const resume = footer.getByRole("button", { name: "Resume", exact: true });
  await expect(resume).toBeInViewport({ ratio: 1 });
  const historyBox = (await scrollback.boundingBox())!;
  const footerBox = (await footer.boundingBox())!;
  expect(historyBox.y + historyBox.height).toBeLessThanOrEqual(footerBox.y + 0.5);
  const dim = await page.evaluate(() => {
    const span = [...document.querySelectorAll("[data-testid=session-paused-history] .xterm-rows span")].find((s) => s.textContent?.includes("(mock)"));
    return span ? span.className : "";
  });
  expect(dim).toContain("xterm-dim");
  // nothing started and no session terminal was made; typing there goes nowhere
  await scrollback.click();
  await page.keyboard.type("ls\r");
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
  expect((await calls(page)).filter((c) => c.op === "write")).toEqual([]);
  // Resume starts it, with the same history written back first
  await resume.click();
  await expect.poll(async () => (await starts(page)).length).toBe(1);
  await expect(screen(page)).toContainText(/--- restored .+ ---/);
  expect(await starts(page)).toEqual([expect.objectContaining({ agent: "omp", cwd: FOLDER })]);
});

const history = async (page: Page) => (await calls(page)).filter((c) => c.op.startsWith("history."));
/** The page saves history every 30 s and when it goes away; the test asks for it now, as the page going away does. */
const flush = (page: Page) => page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
const screen = (page: Page) => page.locator("[data-testid=terminal] .xterm-rows");
/** Rows of the open terminal, top to bottom, with text; none while its rows are not in the page yet (a slow
 *  computer mounts the terminal after the row opens). */
const rows = (page: Page, sel = "[data-testid=terminal] .xterm-rows") =>
  page.evaluate((s) => [...(document.querySelector(s)?.children ?? [])].map((r) => (r.textContent ?? "").replace(/\u00a0/g, " ").trimEnd()).filter(Boolean), sel);

test("the scrollback comes back dimmed, under a divider, before the program's new output; closing removes it", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "claude");
  const pty = await page.evaluate((i) => (window as unknown as { __omherSessions: { ptyOf(id: string): number | null } }).__omherSessions.ptyOf(i), id);
  await page.evaluate((p) => (window as unknown as { __omherMockOut(id: number, d: string): boolean }).__omherMockOut(p!, "\x1b[32mbefore-restart-line\x1b[0m\r\n"), pty);
  await expect(screen(page)).toContainText("before-restart-line");
  await flush(page);
  await expect.poll(async () => (await history(page)).filter((c) => c.op === "history.save" && c.key === id).pop()?.data ?? "").toContain("before-restart-line");

  // a slow computer: the shell answers the history read late, and the program still starts only after it is in
  await page.addInitScript(() => ((window as unknown as Record<string, unknown>).__omherMockHistoryDelay = 400));
  await page.reload();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(screen(page)).toBeAttached();
  // the kept text holds the old banner too: wait for the new program's own banner, below the divider
  const below = (r: string[]) => r.findLastIndex((l) => l.includes("(mock)")) > r.findIndex((l) => /^--- restored .+ ---$/.test(l));
  await expect.poll(async () => below(await rows(page))).toBe(true);
  const r = await rows(page);
  const old = r.findIndex((l) => l.includes("before-restart-line"));
  const line = r.findIndex((l) => /^--- restored .+ ---$/.test(l));
  const fresh = r.findLastIndex((l) => l.includes("(mock)"));
  expect(old).toBeGreaterThanOrEqual(0);
  expect(line).toBeGreaterThan(old);
  expect(fresh).toBeGreaterThan(line);
  // the old text is drawn faint
  const dim = await page.evaluate(() => {
    const span = [...document.querySelectorAll("[data-testid=terminal] .xterm-rows span")].find((s) => s.textContent?.includes("before-restart-line"));
    return span ? span.className : "";
  });
  expect(dim).toContain("xterm-dim");
  // read once, as the startup prune kept it
  expect((await history(page)).filter((c) => c.op === "history.read").map((c) => c.key)).toEqual([id]);
  // and before the program started
  const order = (await calls(page)).filter((c) => c.op === "history.read" || c.op === "start").map((c) => c.op);
  expect(order).toEqual(["history.read", "start"]);
  expect((await history(page)).find((c) => c.op === "history.prune")?.keep).toContain(id);

  // closing the row removes its kept text
  await page.getByTestId(`session-${id}`).hover();
  await page.evaluate((i) => (window as unknown as { __omherSessions: { close(id: string): void } }).__omherSessions.close(i), id);
  await expect.poll(async () => (await history(page)).filter((c) => c.op === "history.remove").map((c) => c.key)).toEqual([id]);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("__omherMockHistory") || "{}"))).not.toHaveProperty(id);
});

test("Keep terminal history off: one clear, and no history call after it", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "claude");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  const sw = page.getByTestId("term-keep-history");
  await expect(page.getByTestId("term-keep-history-row")).toContainText("Keep history across restarts");
  await expect(sw.getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
  await sw.getByRole("radio", { name: "Off" }).click();
  await expect.poll(async () => (await history(page)).filter((c) => c.op === "history.clear")).toHaveLength(1);
  const before = (await history(page)).length;
  await flush(page);
  await page.reload();
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(screen(page)).toContainText("(mock)");
  await page.waitForTimeout(300);
  expect(await history(page)).toEqual([]);
  expect(await rows(page)).not.toContainEqual(expect.stringMatching(/restored/));
  expect(before).toBeGreaterThan(0);
});

test("a save already on its way when history is turned off does not make the file again", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "claude");
  // hold the next save at the host's door, as a slow disk would, with the real history controller and Settings
  await page.evaluate(async () => {
    const w = window as unknown as Record<string, unknown>;
    const h = ((await import("/src/sessions/host.ts" as string)) as { getHost(): { historySave(k: string, t: string, s: number): Promise<void> } }).getHost();
    const real = h.historySave.bind(h);
    h.historySave = async (k, t, s) => {
      h.historySave = real;
      w.__savePending = true;
      await new Promise<void>((r) => (w.__releaseSave = r));
      try {
        await real(k, t, s);
      } finally {
        w.__saveDone = true;
      }
    };
    window.dispatchEvent(new Event("pagehide"));
  });
  await expect.poll(() => page.evaluate(() => !!(window as unknown as { __savePending?: boolean }).__savePending)).toBe(true);
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  await page.getByTestId("term-keep-history").getByRole("radio", { name: "Off" }).click();
  await expect.poll(async () => (await history(page)).some((c) => c.op === "history.clear")).toBe(true);
  await page.evaluate(() => (window as unknown as { __releaseSave(): void }).__releaseSave());
  await expect.poll(() => page.evaluate(() => !!(window as unknown as { __saveDone?: boolean }).__saveDone)).toBe(true);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("__omherMockHistory") || "{}"))).not.toHaveProperty(id);
  // turned on again, the next save is kept
  await page.getByTestId("term-keep-history").getByRole("radio", { name: "On" }).click();
  await flush(page);
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("__omherMockHistory") || "{}"))).toHaveProperty(id);
});

test("the bottom panel's tabs come back after a restart in their folders, with their scrollback", async ({ page }) => {
  await open(page);
  await page.evaluate(async () => {
    const m = (await import("/src/terminal/state.ts" as string)) as { setTerminalCwd(p: string | null): void };
    m.setTerminalCwd("/home/you/code/api");
  });
  await page.keyboard.press("Control+Backquote");
  const shown = page.locator('[data-testid="termpanel-terminal"]:not([hidden]) .xterm-rows');
  await expect(shown).toContainText("login shell in /home/you/code/api");
  await page.keyboard.type("echo panel-before\r");
  await expect(shown).toContainText("echo panel-before");
  await page.getByTestId("termpanel-new").click();
  await expect(page.getByTestId("termpanel-tab")).toHaveCount(2);
  await flush(page);
  await expect.poll(async () => (await history(page)).filter((c) => c.op === "history.save" && c.key === "panel-1").pop()?.data ?? "").toContain("panel-before");

  // a slow computer: the shell answers the history read late
  await page.addInitScript(() => ((window as unknown as Record<string, unknown>).__omherMockHistoryDelay = 400));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  // nothing starts until the panel shows; the only call is Program Resume keeping the records of the tabs put back
  await page.waitForTimeout(300);
  expect(await page.evaluate(() => (window as unknown as { __omherShellCalls?: unknown[] }).__omherShellCalls ?? [])).toEqual([{ op: "resume-records", keep: ["panel-1", "panel-2"] }]);
  await page.keyboard.press("Control+Backquote");
  await expect(page.getByTestId("termpanel-tab")).toHaveText(["api", "api"]);
  await page.getByTestId("termpanel-tab").first().getByRole("tab").click();
  // the kept text holds the old shell's first line too: wait for the new shell's, below the divider
  const sel = '[data-testid="termpanel-terminal"]:not([hidden]) .xterm-rows';
  await expect
    .poll(async () => {
      const r = await rows(page, sel);
      return r.findLastIndex((l) => l.includes("login shell in")) > r.findIndex((l) => /^--- restored .+ ---$/.test(l));
    })
    .toBe(true);
  const r = await rows(page, sel);
  const old = r.findIndex((l) => l.includes("echo panel-before"));
  const line = r.findIndex((l) => /^--- restored .+ ---$/.test(l));
  const fresh = r.findLastIndex((l) => l.includes("login shell in"));
  expect(old).toBeGreaterThanOrEqual(0);
  expect(line).toBeGreaterThan(old);
  expect(fresh).toBeGreaterThan(line);
  const starts = await page.evaluate(() => ((window as unknown as { __omherShellCalls?: { op: string; cwd: string | null }[] }).__omherShellCalls ?? []).filter((c) => c.op === "start"));
  // a fresh login shell per tab, in its own folder
  expect(starts.map((c) => c.cwd)).toEqual(["/home/you/code/api", "/home/you/code/api"]);
  // closing a tab removes its kept text
  await page.getByTestId("termpanel-tab-close").first().click();
  await expect.poll(async () => (await history(page)).filter((c) => c.op === "history.remove").map((c) => c.key)).toEqual(["panel-1"]);
});

/** What the page typed into the mock shell of pty `pty`. */
const shellWrites = (page: Page, pty: number) =>
  page.evaluate((p) => ((window as unknown as { __omherShellCalls?: { op: string; id?: number; data?: string }[] }).__omherShellCalls ?? []).filter((c) => c.op === "write" && c.id === p).map((c) => c.data), pty);
const shellStarts = (page: Page) =>
  page.evaluate(() => ((window as unknown as { __omherShellCalls?: { op: string; id: number; link?: string }[] }).__omherShellCalls ?? []).filter((c) => c.op === "start"));
const row = async (page: Page, id: string) => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === id);

test("a Shell row with Claude Code in front puts it back after a restart, once; a plain Shell row types nothing", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const withClaude = await newTerm(page, "shell");
  const plain = await newTerm(page, "shell");
  // each Shell row's shell is told its row's link (an `omh` typed there reopens what it dropped)
  await expect.poll(async () => (await saved(page))?.sessions?.length).toBe(2);
  const links = (await saved(page)).sessions.map((s: { linkId: string }) => s.linkId);
  expect((await shellStarts(page)).map((c) => c.link).sort()).toEqual([...links].sort());
  // the person runs `claude` in the first one; the shell names the conversation that Claude Code runs
  const pty = (await ptyOf(page, withClaude))!;
  await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockFgOwn?: Record<number, string> }).__omherMockFgOwn ??= {})[p as number] = c as string), [pty, C] as const);
  await page.evaluate((p) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string }): void }).__omherEmitSessionFg({ id: p, agent: "claude" }), pty);
  await expect.poll(() => row(page, withClaude), { timeout: 15_000 }).toMatchObject({ agent: "shell", running: true, fgCli: "claude", fgSession: C });
  // only that terminal's pty was asked about, and asking stopped once it was answered
  await page.waitForTimeout(300);
  expect((await asks(page)).filter((r) => r.pty === pty)).toEqual([{ op: "own", agent: "claude", pty }]);
  expect(await row(page, plain)).not.toHaveProperty("fgCli");

  await page.reload();
  await expect(page.getByTestId(`session-${withClaude}`)).toBeVisible();
  // it starts a fresh shell by itself, which types the line once it is ready
  await expect.poll(async () => (await shellStarts(page)).length).toBe(1);
  const again = (await shellStarts(page))[0].id;
  await expect.poll(() => shellWrites(page, again), { timeout: 10_000 }).toEqual([`claude --resume ${C}\r`]);
  // the shell was asked, right before, whether it is itself in front
  expect((await page.evaluate(() => ((window as unknown as { __omherShellCalls?: { op: string; id?: number }[] }).__omherShellCalls ?? []).filter((c) => c.id !== undefined && (c.op === "front" || c.op === "write")).map((c) => [c.op, c.id])))).toEqual([["front", again], ["write", again]]);
  await page.waitForTimeout(2_500);
  expect(await shellWrites(page, again)).toEqual([`claude --resume ${C}\r`]);
  // until the CLI it typed is in front, the row still keeps what it puts back (a second restart soon after keeps it);
  // once Claude Code reports in, it runs that conversation
  await flush(page);
  expect(await row(page, withClaude)).toMatchObject({ fgCli: "claude", fgSession: C });
  await page.evaluate((p) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string }): void }).__omherEmitSessionFg({ id: p, agent: "claude" }), again);
  await expect.poll(() => row(page, withClaude), { timeout: 3_000 }).toMatchObject({ fgCli: "claude", fgSession: C });
  // the plain one comes back paused, and Resume starts a shell that is typed nothing
  await page.getByTestId(`session-${plain}`).locator(".ss-open").click();
  await page.getByTestId("session-resume").click();
  await expect.poll(async () => (await shellStarts(page)).length).toBe(2);
  const plainPty = (await shellStarts(page))[1].id;
  await page.waitForTimeout(2_500);
  expect(await shellWrites(page, plainPty)).toEqual([]);
  expect(await shellWrites(page, again)).toEqual([`claude --resume ${C}\r`]);
});

test("a Claude Code that leaves a Shell row's foreground takes its conversation with it", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const id = await newTerm(page, "shell");
  const pty = (await ptyOf(page, id))!;
  const emit = (agent: string | null) => page.evaluate(([p, a]) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string | null }): void }).__omherEmitSessionFg({ id: p as number, agent: a as string | null }), [pty, agent] as const);
  await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockFgOwn?: Record<number, string> }).__omherMockFgOwn ??= {})[p as number] = c as string), [pty, C] as const);
  await emit("claude");
  await expect.poll(() => row(page, id), { timeout: 15_000 }).toMatchObject({ fgCli: "claude", fgSession: C });
  // the same Claude Code moves to another conversation (/resume, /clear): the next ask keeps the new one
  await page.evaluate(([p, c]) => void ((window as unknown as { __omherMockFgOwn: Record<number, string> }).__omherMockFgOwn[p as number] = c as string), [pty, B] as const);
  await expect.poll(async () => (await row(page, id))?.fgSession, { timeout: 20_000 }).toBe(B);
  // back at the shell's prompt: nothing of it is kept, and after a restart the row is a plain shell, paused
  await emit(null);
  await expect.poll(async () => [(await row(page, id))?.fgCli, (await row(page, id))?.fgSession]).toEqual([undefined, undefined]);
  await flush(page);
  await page.reload();
  await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  await page.waitForTimeout(1_500);
  expect(await shellStarts(page)).toEqual([]);
});

/** Start a Shell row, run `cli` in it (with conversation `conv` when given) and wait until that is saved. */
async function shellWith(page: Page, cli: string, conv?: string): Promise<string> {
  const id = await newTerm(page, "shell");
  const pty = (await ptyOf(page, id))!;
  if (conv) await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockFgOwn?: Record<number, string> }).__omherMockFgOwn ??= {})[p as number] = c as string), [pty, conv] as const);
  await page.evaluate(([p, a]) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string }): void }).__omherEmitSessionFg({ id: p as number, agent: a as string }), [pty, cli] as const);
  await expect.poll(() => row(page, id), { timeout: 15_000 }).toMatchObject(conv ? { fgCli: cli, fgSession: conv } : { fgCli: cli });
  await flush(page);
  return id;
}

test("a Shell row with oh-my-hermes in front types `omh` after a restart, once", async ({ page }) => {
  await open(page);
  const id = await shellWith(page, "omh");
  expect((await row(page, id))?.fgSession).toBeUndefined();
  await page.reload();
  await expect.poll(async () => (await shellStarts(page)).length).toBe(1);
  const pty = (await shellStarts(page))[0].id;
  await expect.poll(() => shellWrites(page, pty), { timeout: 10_000 }).toEqual(["omh\r"]);
  await page.waitForTimeout(1_500);
  expect(await shellWrites(page, pty)).toEqual(["omh\r"]);
});

test("a Shell row with Antigravity in front types `agy --conversation <id>` after a restart, once", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const id = await shellWith(page, "agy", C);
  expect(await row(page, id)).toMatchObject({ agent: "shell", running: true, fgCli: "agy", fgSession: C });
  await page.reload();
  await expect.poll(async () => (await shellStarts(page)).length).toBe(1);
  const pty = (await shellStarts(page))[0].id;
  await expect.poll(() => shellWrites(page, pty), { timeout: 10_000 }).toEqual([`agy --conversation ${C}\r`]);
  await page.waitForTimeout(1_500);
  expect(await shellWrites(page, pty)).toEqual([`agy --conversation ${C}\r`]);
});

test("dedicated Claude Code and Antigravity terminals track conversation switches and keep their id while idle", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  // Claude Code starts with a generated id, gets used, then switches via /clear to a fresh conversation B
  const claude = await newTerm(page, "claude");
  const claudePty = (await ptyOf(page, claude))!;
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("hello");
  await page.keyboard.press("Enter");
  await expect(page.locator(".xterm-rows").last()).toContainText("you said");
  await expect.poll(async () => (await row(page, claude))?.used).toBe(true);
  // Claude Code switches to conversation B (which has no file yet: convState "absent")
  await page.evaluate(
    ([p, c]) => {
      const w = window as unknown as { __omherMockFgOwn?: Record<number, string>; __omherMockConvStates?: Record<string, string> };
      (w.__omherMockFgOwn ??= {})[p as number] = c as string;
      (w.__omherMockConvStates ??= {})[c as string] = "absent";
    },
    [claudePty, B] as const,
  );
  await expect.poll(() => conv(page, claude), { timeout: 20_000 }).toBe(B);
  expect((await row(page, claude))?.used).toBeUndefined();

  // Antigravity learns A, goes idle (null answer never clears A), then switches to C
  const agy = await newTerm(page, "agy");
  await agyOn(page, agy, A);
  await expect.poll(() => conv(page, agy), { timeout: 15_000 }).toBe(A);
  const agyPty = (await ptyOf(page, agy))!;
  await page.evaluate((p) => delete (window as unknown as { __omherMockAgyOwn?: Record<number, string> }).__omherMockAgyOwn?.[p], agyPty);
  const asksBefore = (await asks(page)).filter((r) => r.pty === agyPty).length;
  await expect.poll(async () => (await asks(page)).filter((r) => r.pty === agyPty).length, { timeout: 20_000 }).toBeGreaterThan(asksBefore);
  expect(await conv(page, agy)).toBe(A);
  await agyOn(page, agy, C);
  await expect.poll(() => conv(page, agy), { timeout: 20_000 }).toBe(C);

  // After reload: unused cleared Claude Code B starts fresh with `--session-id B` (not "gone"); Antigravity resumes C
  await page.addInitScript((b) => void (((window as unknown as { __omherMockConvStates?: Record<string, string> }).__omherMockConvStates ??= {})[b] = "absent"), B);
  await page.reload();
  await expect.poll(async () => (await starts(page)).length).toBe(2);
  expect(await starts(page)).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ agent: "claude", cwd: FOLDER, sessionId: B }),
      expect.objectContaining({ agent: "agy", cwd: FOLDER, resume: C }),
    ]),
  );
});

test("a CLI in the fresh shell's foreground before the line goes (the rc's own auto-resume) gets nothing typed", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const id = await shellWith(page, "claude", C);
  // the person's rc starts a program at the first prompt: the shell's fresh look finds it in front
  await page.addInitScript(() => ((window as unknown as Record<string, unknown>).__omherMockShellBusy = true));
  await page.reload();
  await expect.poll(async () => (await shellStarts(page)).length).toBe(1);
  const pty = (await shellStarts(page))[0].id;
  const fronts = () => page.evaluate((p) => ((window as unknown as { __omherShellCalls?: { op: string; id?: number }[] }).__omherShellCalls ?? []).filter((c) => c.op === "front" && c.id === p).length, pty);
  await expect.poll(fronts, { timeout: 10_000 }).toBe(1);
  await page.waitForTimeout(1_500);
  expect(await shellWrites(page, pty)).toEqual([]);
  // the line is dropped for good: the row keeps nothing for it, so the next restart types nothing either
  await expect.poll(async () => (await row(page, id))?.fgCli).toBeUndefined();
});

test("a key the person presses before the line goes cancels it", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  const id = await shellWith(page, "claude", C);
  await page.reload();
  // the person opens the row and types at once, inside the shell's quiet wait
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(screen(page).last()).toContainText("(mock)");
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("ls");
  const pty = (await shellStarts(page))[0].id;
  await page.waitForTimeout(4_500);
  expect(await shellWrites(page, pty)).toEqual(["l", "s"]);
  await expect.poll(async () => (await row(page, id))?.fgCli).toBeUndefined();
});
