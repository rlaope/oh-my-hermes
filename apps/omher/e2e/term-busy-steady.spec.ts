// A TERMINALS row's spinner stays on for the whole time its program works, through the few quiet seconds a CLI's
// output pauses mid-run (a tool call that prints nothing, a model waiting on its first token). The owner saw the
// lane and spinner of running sessions turn off and on while they were still working (2026-12-02); the row read work
// only from output in the last 2.2 s, so every pause longer than that dropped it.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type W = { __omherMockOut(p: number, d: string): boolean; __omherSessions: { startTerminal(a: string, f: string): string; ptyOf(id: string): number | null } };

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await openApp(page);
});

async function start(page: Page, folder: string): Promise<string> {
  const id = await page.evaluate((f) => (window as unknown as W).__omherSessions.startTerminal("claude", f), folder);
  await expect(page.locator(`[data-testid="terminal"][data-session="${id}"] .xterm-rows`)).toContainText("(mock)");
  return id;
}

/** Print a log line every 300 ms for `ms`, as a build or an agent's tool output does. */
async function work(page: Page, id: string, ms: number) {
  await page.evaluate(
    async ([i, total]) => {
      const w = window as unknown as W;
      for (let t = 0, n = 0; t <= total; t += 300, n++) {
        w.__omherMockOut(w.__omherSessions.ptyOf(i)!, `step ${n} ok\r\n`);
        await new Promise((r) => setTimeout(r, 300));
      }
    },
    [id, ms] as const,
  );
}

/** The row's status every 100 ms for `ms`. */
const sample = (page: Page, id: string, ms: number) =>
  page.evaluate(
    async ([i, total]) => {
      const out: string[] = [];
      for (let t = 0; t < total; t += 100) {
        out.push(document.querySelector(`[data-testid="session-${i}"]`)?.getAttribute("data-term-status") ?? "gone");
        await new Promise((r) => setTimeout(r, 100));
      }
      return out;
    },
    [id, ms] as const,
  );

test("a running row keeps its spinner through a quiet pause in its output", async ({ page }) => {
  const a = await start(page, "/w/steady");
  await work(page, a, 2_400);
  await expect(page.getByTestId(`session-${a}`)).toHaveAttribute("data-term-status", "busy");
  // the program goes quiet for 4 s (a tool call that prints nothing), then prints again
  const seen = await sample(page, a, 4_000);
  expect(seen.filter((s) => s !== "busy")).toEqual([]);
  await work(page, a, 1_200);
  await expect(page.getByTestId(`session-${a}`)).toHaveAttribute("data-term-status", "busy");
});

test("the spinner still stops once the output has been quiet past the hold, and a key ends it at once", async ({ page }) => {
  const a = await start(page, "/w/stops");
  await work(page, a, 2_400);
  await expect(page.getByTestId(`session-${a}`)).toHaveAttribute("data-term-status", "busy");
  await expect(page.getByTestId(`session-${a}`)).not.toHaveAttribute("data-term-status", "busy", { timeout: 9_000 });
  // working again, then the person types at its prompt: the program is waiting on them, not working
  await work(page, a, 2_400);
  await expect(page.getByTestId(`session-${a}`)).toHaveAttribute("data-term-status", "busy");
  await page.locator(`[data-testid="terminal"][data-session="${a}"] .xterm-helper-textarea`).focus();
  await page.keyboard.type("y");
  await expect(page.getByTestId(`session-${a}`)).not.toHaveAttribute("data-term-status", "busy", { timeout: 2_000 });
});
