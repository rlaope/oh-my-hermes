// A TERMINALS row used only as a terminal is named by its conversation, as a chat row is (titles.ts pickTitle): an
// oh-my-hermes row takes the session title its TUI writes into the terminal title (OSC 2, `<title> · <state>`), and a
// Claude Code row reads the title Claude Code wrote in its own files once a turn settles (agentState.ts). Until then
// the row reads the agent's name; a name the person gave stays first.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type W = {
  __omherSessions: {
    startTerminal(agent: string, cwd?: string): string | null;
    ptyOf(id: string): number | null;
    getState(): { list: { id: string; agentSession?: string }[] };
  };
  __omherMockOut(p: number, d: string): boolean;
  __omherMockAgentFacts?: Record<number, unknown>;
};

const POLL = { timeout: 8_000 };
const name = (page: Page, id: string) => page.getByTestId(`session-${id}`).getByTestId("session-name");

async function startRow(page: Page, agent: string, cwd: string): Promise<{ id: string; pty: number }> {
  const id = (await page.evaluate(([a, c]) => (window as unknown as W).__omherSessions.startTerminal(a, c), [agent, cwd] as const))!;
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  return { id, pty };
}
const out = (page: Page, pty: number, d: string) => page.evaluate(([p, s]) => (window as unknown as W).__omherMockOut(p as number, s as string), [pty, d] as const);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("an oh-my-hermes terminal row takes Hermes' session title from its terminal title", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "omh", "/home/you/code/oh-my-hermes");
  await expect(name(page, a.id)).toHaveText("oh-my-hermes");
  // still untitled: omh's default title names nothing
  await out(page, a.pty, "\x1b]2;Hermes · idle\x07");
  await page.waitForTimeout(300);
  await expect(name(page, a.id)).toHaveText("oh-my-hermes");
  // Hermes named the session: the row follows, the state suffix left out
  await out(page, a.pty, "\x1b]2;수상어쩌고 vl모델 공모전 · running\x07");
  await expect(name(page, a.id)).toHaveText("수상어쩌고 vl모델 공모전");
  await expect(name(page, a.id)).toHaveAttribute("data-source", "agent");
  // the state changing alone keeps the name
  await out(page, a.pty, "\x1b]2;수상어쩌고 vl모델 공모전 · idle\x07");
  await expect(name(page, a.id)).toHaveText("수상어쩌고 vl모델 공모전");
  // a program run inside it that sets another kind of title does not rename the row
  await out(page, a.pty, "\x1b]2;vim notes.md\x07");
  await page.waitForTimeout(300);
  await expect(name(page, a.id)).toHaveText("수상어쩌고 vl모델 공모전");

  // the person's own name stays first, whatever the terminal says next
  await name(page, a.id).dblclick();
  const input = page.getByTestId("session-rename-input");
  await input.fill("내가 붙인 이름");
  await input.press("Enter");
  await expect(name(page, a.id)).toHaveText("내가 붙인 이름");
  await out(page, a.pty, "\x1b]2;다른 제목 · running\x07");
  await page.waitForTimeout(300);
  await expect(name(page, a.id)).toHaveText("내가 붙인 이름");
  await expect(name(page, a.id)).toHaveAttribute("data-source", "person");
});

test("a Claude Code terminal row reads Claude Code's own title once a turn settles", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "claude", "/home/you/code/web-app");
  await expect(name(page, a.id)).toHaveText("Claude Code");
  const conv = await page.evaluate((i) => (window as unknown as W).__omherSessions.getState().list.find((r) => r.id === i)?.agentSession ?? "", a.id);
  expect(conv).toMatch(/^[0-9a-f-]{36}$/);
  // Claude Code titled the conversation in its own file; the row learns it when the turn is done
  await mock("mock.cliTitle", { agent: "claude", session: conv, title: "Fix the flaky login test" });
  await page.evaluate(
    ([p]) => {
      const w = window as unknown as W;
      (w.__omherMockAgentFacts ??= {})[p as number] = { status: "idle", tail: { turn: "done", changedAt: Date.now() - 60_000 } };
    },
    [a.pty] as const,
  );
  await expect(name(page, a.id)).toHaveText("Fix the flaky login test", POLL);
  await expect(name(page, a.id)).toHaveAttribute("data-source", "agent");
});
