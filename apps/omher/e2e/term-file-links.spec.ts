// File paths in a terminal's output (docs/OMHER-BOUNDARY.md rule 60), on the mock host: the engine's real feed() and
// link provider, and the mock computer of src/lib/fileLinks.ts, which records every ask (`probe`) and every open it
// was asked for (`open`, with what the shell would do: open, reveal, folder). Only the hovered path is asked about;
// it is underlined only when the computer has it; a Cmd/Ctrl+click opens a regular file, only reveals a folder or a
// file that could run, and does nothing for a missing path, in a terminal that reaches another computer, or with
// Settings › Terminal "Open file paths" off.
import { expect, test, type Page } from "@playwright/test";
import { feed, mock, modKey, newTerminal, openApp, platformIsMac, pointAt, settle } from "./term-find-helpers";

test.use({ colorScheme: "dark" });
test.beforeEach(async () => {
  await mock("mock.reset");
});

const DIR = "/home/you/code/web-app";
type Call = { op: "probe" | "open"; path: string; cwd: string | null; act: string | null };

async function ready(page: Page, term: Record<string, unknown> = {}) {
  await openApp(page, { term });
  await newTerminal(page);
  await page.evaluate((dir) => {
    (window as unknown as { __omherMockFiles: Record<string, string> }).__omherMockFiles = {
      [`${dir}/src/app.ts`]: "file",
      [`${dir}/run.sh`]: "exec",
      [`${dir}/docs`]: "dir",
    };
  }, DIR);
  await feed(page, `\r\nerror at src/app.ts:12:4 in the build\r\nthen ./run.sh   or open docs/   and src/gone.ts\r\n`);
}

const calls = (page: Page) => page.evaluate(() => ((window as unknown as { __omherFileLinkCalls?: Call[] }).__omherFileLinkCalls ?? []).map(({ op, path, cwd, act }) => ({ op, path, cwd, act })));

async function hover(page: Page, text: string) {
  const p = await pointAt(page, text, 0, Math.min(text.length, 8));
  await page.mouse.move(p.x - 3, p.y);
  await page.mouse.move(p.x, p.y);
  return p;
}

async function modClick(page: Page, p: { x: number; y: number }) {
  const key = await modKey(page);
  await page.keyboard.down(key);
  await page.mouse.click(p.x, p.y);
  await page.keyboard.up(key);
}

test("a path the computer has: only it is asked about, it is underlined with the line in the hint, and Cmd/Ctrl+click opens it", async ({ page }) => {
  await ready(page);
  const p = await hover(page, "src/app.ts:12:4");
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(1);
  const mac = await platformIsMac(page);
  await expect(page.locator(".term-linktip")).toHaveText(`${mac ? "⌘" : "Ctrl"}+click to open · line 12, column 4`);
  // the screen holds four paths; only the hovered one went to the shell, with the row's folder and without the line
  expect(await calls(page)).toEqual([{ op: "probe", path: "src/app.ts", cwd: DIR, act: "open" }]);
  // a plain click opens nothing
  await page.mouse.click(p.x, p.y);
  await settle(page);
  expect((await calls(page)).filter((c) => c.op === "open")).toEqual([]);
  await modClick(page, p);
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "open")).toEqual([{ op: "open", path: "src/app.ts", cwd: DIR, act: "open" }]);
});

test("a confirmed path stays clickable while the pointer rests on it, long after the answer came", async ({ page }) => {
  await ready(page);
  const p = await hover(page, "src/app.ts:12:4");
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(1);
  // longer than an answer is kept (FILE_PROBE_KEEP_MS): xterm calls hover once, so nothing asks again
  await page.waitForTimeout(2600);
  await modClick(page, p);
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "open")).toEqual([{ op: "open", path: "src/app.ts", cwd: DIR, act: "open" }]);
});

test("a path hovered while the shell still answers about another is asked once that answer comes, and underlined", async ({ page }) => {
  await ready(page);
  await page.evaluate(() => void ((window as unknown as { __omherMockProbeMs: number }).__omherMockProbeMs = 700));
  await hover(page, "src/gone.ts");
  await expect.poll(async () => (await calls(page)).map((c) => c.path)).toEqual(["src/gone.ts"]);
  const p = await hover(page, "src/app.ts:12:4");
  // the first answer came (no link); then the hovered path alone was asked, and it is a link
  await expect.poll(async () => (await calls(page)).map((c) => c.path)).toEqual(["src/gone.ts", "src/app.ts"]);
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(1);
  await modClick(page, p);
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "open").map((c) => c.path)).toEqual(["src/app.ts"]);
});

test("a file that could run and a folder are only revealed", async ({ page }) => {
  await ready(page);
  const mac = await platformIsMac(page);
  const run = await hover(page, "./run.sh");
  await expect(page.locator(".term-linktip")).toHaveText(`${mac ? "⌘" : "Ctrl"}+click to show in the file manager (omher opens only text, code, pictures and PDFs)`);
  await modClick(page, run);
  const docs = await hover(page, "docs/");
  await expect(page.locator(".term-linktip")).toHaveText(`${mac ? "⌘" : "Ctrl"}+click to show in the file manager`);
  await modClick(page, docs);
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "open").map((c) => [c.path, c.act])).toEqual([
    ["./run.sh", "reveal"],
    ["docs/", "folder"],
  ]);
});

test("a path the computer does not have is not underlined and a click does nothing", async ({ page }) => {
  await ready(page);
  const p = await hover(page, "src/gone.ts");
  await expect.poll(() => calls(page)).toEqual([{ op: "probe", path: "src/gone.ts", cwd: DIR, act: null }]);
  await settle(page);
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(0);
  await expect(page.locator(".term-linktip")).toHaveCount(0);
  await modClick(page, p);
  await settle(page);
  expect((await calls(page)).filter((c) => c.op === "open")).toEqual([]);
});

test("a terminal that reaches another computer has no file links", async ({ page }) => {
  await ready(page);
  await page.evaluate(() => void ((window as unknown as { __omherMockElsewhere: boolean }).__omherMockElsewhere = true));
  const p = await hover(page, "src/app.ts:12:4");
  await expect.poll(() => calls(page)).toEqual([{ op: "probe", path: "src/app.ts", cwd: DIR, act: null }]);
  await settle(page);
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(0);
  await modClick(page, p);
  await settle(page);
  expect((await calls(page)).filter((c) => c.op === "open")).toEqual([]);
});

test("with Settings › Terminal \"Open file paths\" off, nothing is asked and nothing opens", async ({ page }) => {
  await ready(page, { fileLinks: false });
  const p = await hover(page, "src/app.ts:12:4");
  await settle(page);
  await expect(page.locator(".xterm .xterm-cursor-pointer")).toHaveCount(0);
  await modClick(page, p);
  await settle(page);
  expect(await calls(page)).toEqual([]);
});

test("Settings search finds \"Open file paths\" under Terminal › More, with the terminal's other new switches", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.keyboard.press(`${(await platformIsMac(page)) ? "Meta" : "Control"}+,`);
  const field = page.getByTestId("settings-search");
  await field.fill("file path");
  await page.getByTestId("settings-result").filter({ hasText: "Open file paths" }).click();
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  const row = page.getByTestId("term-file-links-row");
  await expect(row).toBeInViewport();
  // the heading of the group the row is in: the group's own heading is the nearest one before it
  const heading = row.locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' st-grp ')][1]/preceding-sibling::div[contains(concat(' ', @class, ' '), ' st-gh ')][1]");
  await expect(heading).toHaveText("More");
  // the rows about agents stand together before it: the same-file warning, then Claude Code hooks (rule 66)
  await expect(row.locator("xpath=preceding-sibling::*[1]")).toHaveAttribute("data-testid", "term-claude-hooks-row");
  await expect(row.locator("xpath=preceding-sibling::*[2]")).toHaveAttribute("data-testid", "term-overlap-row");
});
