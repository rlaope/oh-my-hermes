// Settings › Terminal › Background: a gradient or a picture behind the terminals. The pictures are drawn here (a
// bright, a dark and a busy one), picked through a stand-in for the shell's picture host, and what the person sees is
// read from the screen's own pixels. Screenshots go to e2e/__shots__ (or OMHER_SHOTS=<dir>).
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { feed, mock, newTerminal, openApp, platformIsMac } from "./term-find-helpers";
import { termSample } from "../src/sessions/term/look-sample";

const SHOTS = process.env.OMHER_SHOTS || join(dirname(fileURLToPath(import.meta.url)), "__shots__");
const PICTURES = ["bright", "dark", "busy"] as const;
type Picture = (typeof PICTURES)[number];
type Gpu = "on" | "off";
type Rgb = [number, number, number];
type Win = {
  __omherTerms?: Set<{ element?: HTMLElement; options: { allowTransparency?: boolean; theme?: { background?: string } } }>;
  __pick: string | null;
  __copies: Record<string, number[]>;
  __omherPictureHost?: unknown;
};

test.use({ colorScheme: "dark" });
test.beforeAll(() => mkdirSync(SHOTS, { recursive: true }));
test.beforeEach(async () => {
  await mock("mock.reset");
});

/** The shell's side: `__pick` names the picture the "dialog" gives (null: closed), `__copies` holds what was kept,
 *  over a reload too. */
async function shell(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Win;
    w.__copies = JSON.parse(sessionStorage.getItem("__copies") ?? "{}") as Record<string, number[]>;
    const keep = () => sessionStorage.setItem("__copies", JSON.stringify(w.__copies));
    let n = Object.keys(w.__copies).length;
    const draw = async (name: string): Promise<ArrayBuffer> => {
      if (name === "broken") return new TextEncoder().encode("not a picture").buffer as ArrayBuffer;
      const c = document.createElement("canvas");
      [c.width, c.height] = [3200, 1800];
      const x = c.getContext("2d")!;
      const sky = x.createLinearGradient(0, 0, 0, 1800);
      const stops = name === "bright" ? ["#ffffff", "#cfe8ff", "#fff3d0"] : ["#02030a", "#0a1030", "#1a1030"];
      stops.forEach((s, i) => sky.addColorStop(i / 2, s));
      x.fillStyle = sky;
      x.fillRect(0, 0, 3200, 1800);
      let seed = 11;
      const r = (m: number) => ((seed = (seed * 1103515245 + 12345) % 2147483648) >> 8) % m;
      if (name === "bright") for (let i = 0; i < 9; i++) ((x.fillStyle = `hsl(${r(360)} 80% 78%)`), x.beginPath(), x.arc(r(3200), r(1800), 120 + r(260), 0, 7), x.fill());
      if (name === "dark") for (let i = 0; i < 500; i++) ((x.fillStyle = `rgb(${120 + r(130)} ${120 + r(130)} 255)`), x.fillRect(r(3200), r(1800), 2 + r(4), 2 + r(4)));
      if (name === "busy") for (let i = 0; i < 4200; i++) ((x.fillStyle = `hsl(${r(360)} 90% ${15 + r(80)}%)`), x.fillRect(r(3200), r(1800), 20 + r(110), 20 + r(110)));
      return (await new Promise<Blob>((res) => c.toBlob((b) => res(b!), "image/png"))).arrayBuffer();
    };
    w.__omherPictureHost = {
      pick: async () => (w.__pick ? draw(w.__pick) : null),
      save: async (jpeg: Uint8Array) => {
        const id = (++n).toString(16).padStart(32, "0");
        w.__copies[id] = [...jpeg];
        keep();
        return id;
      },
      read: async (id: string) => {
        if (!w.__copies[id]) throw new Error("gone");
        return new Uint8Array(w.__copies[id]).buffer;
      },
      remove: async (id: string) => {
        delete w.__copies[id];
        keep();
      },
    };
  });
}

const saved = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.term") ?? "{}").background as Record<string, unknown> | undefined);
const copies = (page: Page) => page.evaluate(() => Object.keys((window as unknown as Win).__copies));
const seg = (page: Page, id: string, name: string) => page.getByTestId(id).getByRole("radio", { name, exact: true });

async function settings(page: Page) {
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  await expect(page.getByTestId("term-preview").locator(".xterm-rows")).toContainText("42 passed");
}
const back = (page: Page) => page.getByRole("button", { name: "Close settings" }).click();

async function pick(page: Page, name: string | null) {
  await page.evaluate((p) => void ((window as unknown as Win).__pick = p), name);
  await page.getByTestId("term-bg-choose").click();
  await expect(page.getByTestId("term-bg-choose")).toBeEnabled();
}

/** The background from code, as the settings page writes it: for the tests that are about the terminal. */
async function background(page: Page, b: Record<string, unknown>, more: Record<string, unknown> = {}) {
  await page.evaluate(
    async ([patch, rest]) => {
      const { setBackground } = (await import("/src/sessions/term/picture.ts" as string)) as { setBackground: (p: unknown) => void };
      const { writeTermSettings } = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings: (p: unknown) => void };
      writeTermSettings(rest);
      setBackground(patch);
      // the new look has its own frame: xterm's GPU renderer keeps the old cell boxes when a theme change and a cleared
      // screen fall into one (nothing to do with a background)
      await new Promise<void>((res) => requestAnimationFrame(() => requestAnimationFrame(() => res())));
    },
    [b, more] as const,
  );
}
async function choose(page: Page, name: Picture) {
  await page.evaluate(async (p) => {
    (window as unknown as Win).__pick = p;
    const { choosePicture } = (await import("/src/sessions/term/picture.ts" as string)) as { choosePicture: (t: string, b: string) => Promise<boolean> };
    if (!(await choosePicture("", "#000000"))) throw new Error("not taken");
  }, name);
}
/** What the shown terminal has in force. */
const inForce = (page: Page) =>
  page.evaluate(() => {
    const host = document.querySelector('[data-testid="terminal"] .xterm');
    const t = [...((window as unknown as Win).__omherTerms ?? [])].find((x) => x.element === host)!;
    const box = getComputedStyle(document.querySelector('[data-testid="terminal"]')!);
    return { clear: !!t.options.allowTransparency, theme: t.options.theme?.background, image: box.backgroundImage, colour: box.backgroundColor, attr: document.documentElement.hasAttribute("data-term-backdrop"), gpu: !!host!.querySelector("canvas") };
  });

/** Pixels of the page at device positions, read from a screenshot. */
async function pixels(page: Page, points: { x: number; y: number }[], shot?: Buffer): Promise<Rgb[]> {
  const png = (shot ?? (await page.screenshot({ animations: "disabled", caret: "initial" }))).toString("base64");
  return page.evaluate(
    async ([data, at]) => {
      const img = new Image();
      img.src = `data:image/png;base64,${data}`;
      await img.decode();
      const c = document.createElement("canvas");
      [c.width, c.height] = [img.width, img.height];
      const x = c.getContext("2d", { willReadFrequently: true })!;
      x.drawImage(img, 0, 0);
      const px = x.getImageData(0, 0, c.width, c.height).data;
      return at.map(({ x: a, y: b }) => [...px.slice((Math.round(b) * c.width + Math.round(a)) * 4, (Math.round(b) * c.width + Math.round(a)) * 4 + 3)] as [number, number, number]);
    },
    [png, points] as const,
  );
}
const lum = (c: Rgb) => {
  const [r, g, b] = c.map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: Rgb, b: Rgb) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);
const apart = (a: Rgb, b: Rgb) => Math.max(...a.map((v, i) => Math.abs(v - b[i])));
const FOREGROUND: Rgb = [0xd6, 0xd9, 0xe0]; // omher Dark's text

/** The screen's top left cell and the size of a cell, in page px. */
const grid = (page: Page) =>
  page.evaluate(() => {
    const host = document.querySelector('[data-testid="terminal"] .xterm')!;
    const t = [...((window as unknown as Win).__omherTerms ?? [])].find((x) => x.element === host) as unknown as { cols: number; rows: number };
    const r = host.querySelector(".xterm-screen")!.getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width / t.cols, h: r.height / t.rows, cols: t.cols, rows: t.rows };
  });

const CLEAR = "\x1b[2J\x1b[3J\x1b[H\x1b[?25l";
/** Every kind of text a program prints, for the eye: the Settings sample, then plain, dim, bold, inverse and set backgrounds. */
const SCREEN =
  CLEAR +
  termSample(92) +
  "\r\n\r\nPlain body text: the quick brown fox jumps over the lazy dog. 다람쥐 헌 쳇바퀴에 타고파. 日本語の文章。\r\n" +
  "\x1b[2mDim text: a quieter line, as agents print their notes. 흐린 글자. 薄い文字。\x1b[0m\r\n" +
  "\x1b[1mBold text\x1b[0m  \x1b[7m inverse \x1b[0m  \x1b[44;97m white on blue \x1b[0m  \x1b[48;5;236m set background \x1b[0m  \x1b[90mbright black\x1b[0m  \x1b[30mblack\x1b[0m\r\n" +
  Array.from({ length: 8 }, (_, i) => `\x1b[3${i}mansi ${i}\x1b[0m \x1b[2;3${i}mdim ${i}\x1b[0m \x1b[9${i}mbright ${i}\x1b[0m`).join("  ") +
  "\r\n\r\n┌──────── box ────────┐\r\n│ ███▓▓▒▒░░ ▁▂▃▄▅▆▇█  │\r\n└─────────────────────┘\r\n\x1b[?25h";

test("None is as before: no option, attribute or style of its own, and the same pixels after a background came and went", async ({ page }) => {
  await shell(page);
  await openApp(page, { term: { cursorBlink: false } });
  await newTerminal(page);
  await feed(page, SCREEN);
  const wait = () => page.waitForTimeout(250);
  await wait();
  const terminal = page.getByTestId("terminal");
  const before = await terminal.screenshot({ animations: "disabled", caret: "initial" });
  const none = { clear: false, theme: "#0d0e11", image: "none", colour: "rgb(13, 14, 17)", attr: false };
  expect(await inForce(page)).toMatchObject(none);
  await background(page, { kind: "gradient" });
  expect(await inForce(page)).toMatchObject({ clear: true, attr: true });
  await wait();
  expect((await terminal.screenshot({ animations: "disabled", caret: "initial" })).equals(before)).toBe(false);
  await background(page, { kind: "none" });
  await wait();
  expect(await inForce(page)).toMatchObject(none);
  expect(await page.evaluate(() => document.documentElement.style.getPropertyValue("--term-backdrop"))).toBe("");
  expect((await terminal.screenshot({ animations: "disabled", caret: "initial" })).equals(before)).toBe(true);
});

test("Settings: a gradient, then a picture, live in the preview and in the terminal; only an id is saved; Remove deletes the copy", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await newTerminal(page);
  await settings(page);
  const preview = page.getByTestId("term-preview");
  await expect(seg(page, "term-bg", "None")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("term-bg-strength")).toHaveCount(0);
  await seg(page, "term-bg", "Gradient").click();
  await expect(preview).toHaveCSS("background-image", /linear-gradient\(135deg, rgb\(108, 72, 181\), rgb\(168, 78, 115\)\)/);
  await page.getByTestId("term-bg-to").fill("#00aa88");
  await expect(preview).toHaveCSS("background-image", /rgb\(0, 170, 136\)/);
  await page.getByTestId("term-bg-row").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "term-bg-settings-gradient.png"), animations: "disabled" });

  await seg(page, "term-bg", "Picture").click();
  await expect(preview).toHaveCSS("background-image", "none");
  await pick(page, null); // the dialog was closed
  expect(await copies(page)).toEqual([]);
  await pick(page, "broken");
  await expect(page.getByTestId("term-bg-problem")).toHaveText("This picture could not be used. Try another file.");
  expect(await copies(page)).toEqual([]);
  await pick(page, "bright");
  await expect(page.getByTestId("term-bg-problem")).toHaveCount(0);
  await expect(preview).toHaveCSS("background-image", /url\("blob:/);
  await expect(preview).toHaveCSS("background-size", /cover/);

  // what is kept: one JPEG of 2560 px, with nothing of the file but its picture; what is saved: its id
  const [id] = await copies(page);
  expect(await copies(page)).toHaveLength(1);
  const copy = await page.evaluate(async (i) => {
    const bytes = new Uint8Array((window as unknown as Win).__copies[i]);
    const img = await createImageBitmap(new Blob([bytes]));
    return { start: [...bytes.slice(0, 3)], w: img.width, h: img.height, exif: new TextDecoder("latin1").decode(bytes).includes("Exif") };
  }, id);
  expect(copy).toEqual({ start: [0xff, 0xd8, 0xff], w: 2560, h: 1440, exif: false });
  expect(await saved(page)).toMatchObject({ kind: "image", image: id, source: "", veil: 0.8 });
  expect(await page.evaluate(() => localStorage.getItem("omher.term"))).not.toMatch(/blob:|data:|\.png|\.jpg/);

  await seg(page, "term-bg-fit", "Repeat").click();
  await expect(preview).toHaveCSS("background-repeat", /repeat/);
  await seg(page, "term-bg-fit", "Whole").click();
  await expect(preview).toHaveCSS("background-size", /contain/);
  await seg(page, "term-bg-fit", "Fill").click();
  await page.getByTestId("term-bg-row").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "term-bg-settings-picture.png"), animations: "disabled" });

  // Soften makes a blurred copy beside the clear one, and goes back to the clear one without picking again
  await seg(page, "term-bg-soften", "A lot").click();
  await expect.poll(async () => (await saved(page))?.soften).toBe("strong");
  const soft = (await saved(page))!;
  expect(soft).toMatchObject({ source: id });
  await expect.poll(() => copies(page)).toEqual([id, soft.image]);
  expect(await page.evaluate(() => [...document.querySelectorAll("*")].some((e) => getComputedStyle(e).filter.includes("blur") || (getComputedStyle(e).backdropFilter || "none") !== "none"))).toBe(false);
  await seg(page, "term-bg-soften", "A little").click();
  await expect.poll(async () => (await saved(page))?.soften).toBe("light");
  await expect.poll(() => copies(page)).toHaveLength(2);
  await seg(page, "term-bg-soften", "Off").click();
  await expect.poll(async () => (await saved(page))?.image).toBe(id);
  await expect.poll(() => copies(page)).toEqual([id]);

  // None keeps the picture for later; another one takes its place; Remove leaves nothing
  await seg(page, "term-bg", "None").click();
  await expect(preview).toHaveCSS("background-image", "none");
  expect(await copies(page)).toEqual([id]);
  await seg(page, "term-bg", "Picture").click();
  await expect(preview).toHaveCSS("background-image", /url\("blob:/);
  await pick(page, "dark");
  await expect.poll(() => copies(page)).toHaveLength(1);
  expect(await copies(page)).not.toContain(id);
  await back(page);
  expect(await inForce(page)).toMatchObject({ clear: true, attr: true });
  await settings(page);
  await page.getByTestId("term-bg-remove").click();
  await expect(seg(page, "term-bg", "None")).toHaveAttribute("aria-checked", "true");
  await expect.poll(() => copies(page)).toEqual([]);
  expect(await saved(page)).toMatchObject({ kind: "none", image: "", source: "" });
});

test("a picture comes back after a reload; one whose copy is gone looks like None and only Settings says so", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await choose(page, "dark");
  const picture = (await saved(page))!;
  // openApp stores its own terminal settings on every load; this test's come after them
  await page.addInitScript((b) => localStorage.setItem("omher.term", JSON.stringify({ background: b })), picture);
  await page.reload();
  await newTerminal(page);
  await expect.poll(async () => (await inForce(page)).image).toContain("blob:");
  await page.evaluate(() => sessionStorage.removeItem("__copies"));
  const dialogs: string[] = [];
  page.on("dialog", (d) => (dialogs.push(d.message()), void d.dismiss()));
  await page.reload();
  await newTerminal(page);
  await page.waitForTimeout(300);
  expect(await inForce(page)).toMatchObject({ clear: false, theme: "#0d0e11", image: "none", attr: false });
  expect(dialogs).toEqual([]);
  await settings(page);
  await expect(page.getByTestId("term-bg-problem")).toHaveText("The picture is no longer there. Choose it again.");
});

test("without the shell there is no Picture choice, and a saved one is None", async ({ page }) => {
  await openApp(page, { term: { background: { kind: "image", image: "0".repeat(32) } } });
  await newTerminal(page);
  expect(await inForce(page)).toMatchObject({ clear: false, image: "none", attr: false });
  await settings(page);
  await expect(page.getByTestId("term-bg").getByRole("radio")).toHaveText(["None", "Gradient"]);
  await expect(seg(page, "term-bg", "None")).toHaveAttribute("aria-checked", "true");
});

test("one picture runs across every pane of a split, and the bottom panel draws its own", async ({ page }) => {
  await shell(page);
  await page.setViewportSize({ width: 1600, height: 900 });
  await openApp(page, { term: { cursorBlink: false } });
  await newTerminal(page);
  await choose(page, "busy");
  await feed(page, SCREEN);
  await page.locator(".xterm-helper-textarea").first().focus();
  await page.keyboard.press((await platformIsMac(page)) ? "Meta+d" : "Control+Shift+D");
  await expect(page.getByTestId("split-pane")).toHaveCount(2);
  await page.keyboard.press("Control+Backquote");
  await expect(page.locator('[data-testid="termpanel-terminal"]:not([hidden]) .xterm-rows')).toContainText("login shell");
  await page.waitForTimeout(400);
  const drawn = await page.evaluate(() => {
    const bg = (sel: string) => [...document.querySelectorAll(sel)].map((e) => getComputedStyle(e).backgroundImage.includes("blob:"));
    return { split: bg('[data-testid="session-split"]'), panel: bg(".termpanel-bodies"), panes: bg(".term-wrap") };
  });
  expect(drawn).toEqual({ split: [true], panel: [true], panes: drawn.panes.map(() => false) });
  expect(drawn.panes).toHaveLength(3);
  await page.screenshot({ path: join(SHOTS, "term-bg-split-panel.png"), animations: "disabled" });
  // with the panes taken away the picture under them is the same: nothing of it starts again at a pane's edge
  const split = (await page.getByTestId("session-split").boundingBox())!;
  const gaps = (await page.getByTestId("terminal").evaluateAll((els) => els.map((e) => e.getBoundingClientRect()).map((r) => ({ x: r.x, y: r.bottom - 3, w: r.width })))).flatMap((r) => [4, r.w / 2, r.w - 6].map((d) => ({ x: r.x + d, y: r.y })));
  const seen = await pixels(page, gaps);
  await page.evaluate(() => document.querySelectorAll<HTMLElement>('[data-testid="session-split"] > *').forEach((e) => (e.style.visibility = "hidden")));
  expect(await pixels(page, gaps)).toEqual(seen);
  expect(split.width).toBeGreaterThan(900);
});

for (const gpu of ["on", "off"] as Gpu[]) {
  test.describe(`GPU ${gpu}`, () => {
    for (const name of PICTURES) {
      test(`${name}: text reads at 4.5:1 on the picture's worst spot, dim text has no box, and the marks show`, async ({ page }) => {
        await shell(page);
        await page.setViewportSize({ width: 1600, height: 900 });
        // opened without the GPU: newTerminal reads the rows' text, which the GPU renderer leaves empty
        await openApp(page, { term: { gpu: "off", cursorBlink: false } });
        await newTerminal(page);
        await background(page, {}, { gpu });
        await choose(page, name);
        await expect.poll(async () => (await inForce(page)).gpu).toBe(gpu === "on");
        const g = await grid(page);
        const every = Array.from({ length: g.rows }, (_, r) => Array.from({ length: g.cols }, (_, c) => ({ x: g.x + (c + 0.5) * g.w, y: g.y + (r + 0.5) * g.h }))).flat();

        // the least veil there is: still readable everywhere on the bare picture
        await background(page, { veil: 0 });
        await feed(page, CLEAR);
        await page.waitForTimeout(250);
        const bare = await pixels(page, every);
        const least = Math.min(...bare.map((c) => contrast(FOREGROUND, c)));
        const veil = await page.evaluate(() => Number(/0\.\d+|1|0(?=\))/.exec(document.documentElement.style.getPropertyValue("--term-backdrop").split("rgba(13, 14, 17, ")[1])![0]));
        expect(least, "body text on the brightest spot").toBeGreaterThanOrEqual(4.4);

        // the default veil: what a dim word changes around itself
        await background(page, { veil: 0.8 });
        await page.waitForTimeout(250);
        const corners = Array.from({ length: 10 }, (_, r) => Array.from({ length: 60 }, (_, c) => ({ x: g.x + c * g.w + 1, y: g.y + r * g.h + 1 }))).flat();
        const empty = await pixels(page, corners);
        await feed(page, "\x1b[2m" + Array.from({ length: 10 }, () => "nnnnn ".repeat(10)).join("\r\n") + "\x1b[0m");
        await page.waitForTimeout(250);
        const dim = await pixels(page, corners);
        const box = Math.max(...dim.map((c, i) => apart(c, empty[i])));
        console.log(`MEASURED ${name} gpu=${gpu}: floor ${veil}, least contrast at the floor ${least.toFixed(2)}, dim box at 0.8 ${box}/255`);
        // the GPU renderer paints a dim or italic cell's box in the terminal's own background: with a picture that is
        // the one colour the text stands on, never the theme's bare background; without the GPU there is no box
        const solid = await page.evaluate(() => getComputedStyle(document.querySelector('[data-testid="terminal"]')!).getPropertyValue("--term-bg"));
        const flat = [1, 3, 5].map((i) => parseInt(solid.trim().slice(i, i + 2), 16)) as Rgb;
        if (gpu === "off") expect(box, "the corner of a dim cell against the bare picture").toBeLessThanOrEqual(2);
        else expect(Math.max(...dim.map((c, i) => Math.min(apart(c, empty[i]), apart(c, flat))))).toBeLessThanOrEqual(2);

        // for the eye: every kind of text, a selection and find's marks
        await feed(page, SCREEN);
        const mac = await platformIsMac(page);
        await page.locator(".xterm-helper-textarea").first().focus();
        await page.keyboard.press(mac ? "Meta+f" : "Control+Shift+F");
        await expect.poll(() => page.evaluate(() => document.activeElement?.tagName)).toBe("INPUT");
        await page.keyboard.type("text");
        await page.waitForTimeout(400);
        await page.screenshot({ path: join(SHOTS, `term-bg-${name}-gpu-${gpu}-find.png`), animations: "disabled", caret: "initial" });
        await page.keyboard.press("Escape");
        await page.mouse.move(g.x + 2, g.y + 11.5 * g.h);
        await page.mouse.down();
        await page.mouse.move(g.x + 40 * g.w, g.y + 13.5 * g.h, { steps: 4 });
        await page.mouse.up();
        await page.waitForTimeout(250);
        await page.screenshot({ path: join(SHOTS, `term-bg-${name}-gpu-${gpu}.png`), animations: "disabled", caret: "initial" });
      });
    }
  });
}

test("a light theme, softened pictures and a program's own background", async ({ page }) => {
  await shell(page);
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  await openApp(page, { theme: "light", term: { cursorBlink: false } });
  await newTerminal(page);
  await choose(page, "dark");
  await feed(page, SCREEN);
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "term-bg-light-theme.png"), animations: "disabled" });
  await background(page, { veil: 0 });
  await feed(page, CLEAR);
  await page.waitForTimeout(250);
  const g = await grid(page);
  const cells = Array.from({ length: g.rows * g.cols }, (_, i) => ({ x: g.x + ((i % g.cols) + 0.5) * g.w, y: g.y + (Math.floor(i / g.cols) + 0.5) * g.h }));
  expect(Math.min(...(await pixels(page, cells)).map((c) => contrast([0x27, 0x2b, 0x35], c)))).toBeGreaterThanOrEqual(4.4);

  await choose(page, "busy");
  await page.evaluate(async () => {
    const { softenPicture } = (await import("/src/sessions/term/picture.ts" as string)) as { softenPicture: (s: string) => Promise<void> };
    await softenPicture("strong");
  });
  await background(page, { veil: 0.6 });
  await feed(page, SCREEN);
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "term-bg-light-softened.png"), animations: "disabled" });
  // OSC 11: the program's colour is drawn, opaque, over the picture
  await feed(page, `${CLEAR}\x1b]11;#203040\x07`);
  await page.waitForTimeout(300);
  expect(new Set((await pixels(page, cells.slice(0, 200))).map(String))).toEqual(new Set(["32,48,64"]));
});
