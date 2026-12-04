// A TERMINALS row shows the TCP ports its programs listen on (mock host; termPorts.ts, PortChips.tsx, rule 61): the
// test tells the mock shell which ports a row's pty has (`__omherMockPorts`), and the row follows within a poll. Up to
// two chips (":3000") with the program in the hover text and "+N" beyond; a click opens http://localhost:<port>
// through the link opener; the row's menu lists every port with its Stop, which asks first, naming the program and
// the port, and then asks the shell, which may say the program is gone. Settings › Terminal › Listening ports turns
// it off: no chip, no ask. Which ports are an agent CLI's own is the shell's call (ports.rs, by the process that holds
// it); a port number alone hides nothing, so a person's loopback dev server on a high port is a chip.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type Port = { port: number; wide: boolean; name: string };
type W = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null };
  __omherMockPorts?: Record<number, Port[]>;
  __omherPortAsks?: number[][];
  __omherPortStops?: { pty: number; port: number; name: string }[];
};

/** The poll runs every 2 s; a change shows within about one poll. */
const POLL = { timeout: 6_000 };
const row = (page: Page, id: string) => page.getByTestId(`session-${id}`);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
const tell = (page: Page, pty: number, ports: Port[]) =>
  page.evaluate(([p, x]) => {
    const w = window as unknown as W;
    (w.__omherMockPorts ??= {})[p as number] = x as Port[];
  }, [pty, ports] as const);
const asks = (page: Page) => page.evaluate(() => (window as unknown as W).__omherPortAsks?.length ?? 0);

async function startRow(page: Page, cwd: string): Promise<{ id: string; pty: number }> {
  const id = (await page.evaluate((c) => (window as unknown as W).__omherSessions.startTerminal("claude", c), cwd))!;
  // the program is seen running before anything else happens in it
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  return { id, pty };
}

/** What the app asked the opener to open (openApp's `window.open` stub records into `__opened`). */
const opened = (page: Page) => page.evaluate(() => ((window as unknown as { __opened: unknown[][] }).__opened ?? []).map((a) => String(a[0])));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("chips for a row's ports: hover names the program, a click opens localhost, +N past two", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "/home/you/code/web-app");
  // the page asks with the drawn row's pty id only
  await expect.poll(() => asks(page), POLL).toBeGreaterThan(0);
  expect(await page.evaluate(() => (window as unknown as W).__omherPortAsks!.at(-1))).toEqual([a.pty]);
  await expect(row(page, a.id).getByTestId("term-ports")).toHaveCount(0);

  await tell(page, a.pty, [{ port: 3000, wide: false, name: "node" }]);
  const chip = row(page, a.id).getByTestId("term-port");
  await expect(chip).toHaveCount(1, POLL);
  await expect(chip).toHaveText(":3000");
  await expect(chip).toHaveAttribute("title", /node listens on :3000/);
  await expect(chip).not.toHaveAttribute("data-wide", "true");
  await chip.click();
  await expect.poll(() => opened(page)).toEqual(["http://localhost:3000"]);
  // a click on a chip opens; it does not open the row's menu or start a drag
  await expect(page.getByTestId("session-row-menu")).toHaveCount(0);

  // five ports: two chips, "+3", and one other computers can reach is marked
  await tell(page, a.pty, [
    { port: 3000, wide: false, name: "node" },
    { port: 5173, wide: true, name: "vite" },
    { port: 8080, wide: false, name: "python3" },
    { port: 9229, wide: false, name: "node" },
    { port: 6006, wide: false, name: "storybook" },
  ]);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveCount(2, POLL);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveText([":3000", ":5173"]);
  await expect(row(page, a.id).locator('[data-port="5173"]')).toHaveAttribute("data-wide", "true");
  await expect(row(page, a.id).locator('[data-port="5173"]')).toHaveAttribute("title", /other computers can reach it/);
  const more = row(page, a.id).getByTestId("term-port-more");
  await expect(more).toHaveText("+3");
  // "+3" opens the row's menu, which lists all five
  await more.click();
  const menu = page.getByTestId("session-row-menu");
  await expect(menu).toBeVisible();
  await expect(menu.getByTestId("port-menu-open")).toHaveCount(5);
  await expect(menu.getByTestId("port-menu-stop").first()).toHaveAccessibleName("Stop node on :3000");
  // opening one from the menu
  await menu.locator('.row-port[data-port="9229"]').getByTestId("port-menu-open").click();
  await expect.poll(() => opened(page)).toEqual(["http://localhost:3000", "http://localhost:9229"]);
  await expect(menu).toHaveCount(0);

  // the program ended: its chips leave
  await tell(page, a.pty, []);
  await expect(row(page, a.id).getByTestId("term-ports")).toHaveCount(0, POLL);
});

test("a person's loopback dev server on a high port is a chip; the page hides no port by its number", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "/home/you/code/web-app");
  // `vite --host 127.0.0.1 --port 55001` in the person's shell, next to a node server: the shell sends both (an agent
  // CLI's own port, claude's :61138, never leaves the shell: ports.rs keep() drops it by the process that holds it)
  await tell(page, a.pty, [
    { port: 3000, wide: false, name: "node" },
    { port: 55001, wide: false, name: "vite" },
  ]);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveText([":3000", ":55001"], POLL);
  await expect(row(page, a.id).getByTestId("term-port").nth(1)).toHaveAttribute("title", /vite/);
  // the row's menu lists both
  await row(page, a.id).click({ button: "right" });
  await expect(page.getByTestId("session-row-menu").getByTestId("port-menu-open")).toHaveCount(2);
  await page.keyboard.press("Escape");
});

test("Stop asks first, naming the program and port; the shell ends it, or says it is gone", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "/home/you/code/api");
  await tell(page, a.pty, [
    { port: 3000, wide: false, name: "node" },
    { port: 8000, wide: false, name: "python3" },
  ]);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveCount(2, POLL);

  // Cancel sends nothing
  await row(page, a.id).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Stop node on :3000" }).click();
  const confirm = page.getByTestId("port-confirm");
  await expect(confirm).toBeVisible();
  await expect(page.getByTestId("port-confirm-text")).toHaveText("Stop node on :3000? It is asked to end, and anything unsaved in it may be lost.");
  await expect(page.getByTestId("port-cancel")).toBeFocused();
  await page.getByTestId("port-cancel").click();
  await expect(confirm).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as W).__omherPortStops ?? [])).toEqual([]);

  // Escape sends nothing either
  await row(page, a.id).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Stop node on :3000" }).click();
  await page.keyboard.press("Escape");
  await expect(confirm).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as W).__omherPortStops ?? [])).toEqual([]);

  // Stop: the page names only the pty, the port and the program; the chip leaves
  await row(page, a.id).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Stop node on :3000" }).click();
  await page.getByTestId("port-stop-yes").click();
  await expect(confirm).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as W).__omherPortStops)).toEqual([{ pty: a.pty, port: 3000, name: "node" }]);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveText([":8000"]);

  // the program let go of its port meanwhile: the shell sends nothing and the confirm says it is gone
  await row(page, a.id).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Stop python3 on :8000" }).click();
  await tell(page, a.pty, []);
  await page.getByTestId("port-stop-yes").click();
  await expect(confirm).toHaveAttribute("data-state", "gone");
  await expect(page.getByTestId("port-confirm-text")).toHaveText("python3 on :8000 is gone. Nothing was stopped.");
  await page.getByTestId("port-ok").click();
  await expect(confirm).toHaveCount(0);
  await expect(row(page, a.id).getByTestId("term-ports")).toHaveCount(0);
});

test("Settings › Terminal › Listening ports: on by default, found by search; off takes the chips away and stops asking", async ({ page }) => {
  await openApp(page);
  const a = await startRow(page, "/home/you/code/site");
  await tell(page, a.pty, [{ port: 4321, wide: false, name: "astro" }]);
  await expect(row(page, a.id).getByTestId("term-port")).toHaveCount(1, POLL);

  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-search").fill("listening ports");
  await expect(page.getByTestId("settings-result").first()).toContainText("Listening ports");
  await page.getByTestId("settings-search").fill("");
  await page.getByTestId("settings-nav-terminal").click();
  await expect(page.getByTestId("term-ports-row")).toContainText("Listening ports");
  const sw = page.getByTestId("term-ports");
  await expect(sw.getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
  await sw.getByRole("radio", { name: "Off" }).click();
  await expect(row(page, a.id).getByTestId("term-ports")).toHaveCount(0);
  const n = await asks(page);
  await page.waitForTimeout(4_500);
  expect(await asks(page)).toBe(n);
  // on again: asked again, and the chip comes back
  await sw.getByRole("radio", { name: "On" }).click();
  await expect(row(page, a.id).getByTestId("term-port")).toHaveCount(1, POLL);
});
