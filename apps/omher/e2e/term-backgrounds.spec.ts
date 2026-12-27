// Terminal themes kept as files, and Settings › Terminal › Background: a gradient or a picture behind the terminals. The
// pictures are drawn here (a bright, a dark and a busy one). A stand-in for the shell's theme host keeps the folders, so
// a test edits a theme as an agent does, from outside the page. What the person sees is read from the screen's pixels. Screenshots go to e2e/__shots__ (or OMHER_SHOTS=<dir>).
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { crc32, deflateSync } from "node:zlib";
import { feed, mock, newTerminal, openApp, platformIsMac } from "./term-find-helpers";
import { termSample } from "../src/sessions/term/look-sample";

const SHOTS = process.env.OMHER_SHOTS || join(dirname(fileURLToPath(import.meta.url)), "__shots__");
const PICTURES = ["bright", "dark", "busy"] as const;
/** Thin bright detail: 6 px stripes every 40 px, white but for a dark line every 10 px, and a small picture of two greys,
 *  which the browser enlarges (smoothing must not make a spot brighter than any pixel measured). */
const DETAIL = ["stripes", "nearly-white", "small"] as const;
type Picture = (typeof PICTURES)[number] | (typeof DETAIL)[number];
type Gpu = "on" | "off";
type Rgb = [number, number, number];
type Win = {
  __omherTerms?: Set<{ element?: HTMLElement; options: { allowTransparency?: boolean; theme?: { background?: string } } }>;
  __pick: string | null;
  /** The disk takes no new folder. */
  __full?: boolean;
  __disk: Record<string, Record<string, string | number[]>>;
  __draw(name: string): Promise<ArrayBuffer>;
  __keep(): void;
  __omherThemeHost?: unknown;
  __apply: (id: string, tell: boolean, look?: "dark" | "light") => void;
};

test.use({ colorScheme: "dark" });
test.beforeAll(() => mkdirSync(SHOTS, { recursive: true }));
test.beforeEach(async () => {
  await mock("mock.reset");
});

/** The themes that come with omher, as the shell has them (bundled_themes.rs). */
const THEMES = join(dirname(fileURLToPath(import.meta.url)), "../src-tauri/themes");
const BUNDLED = readdirSync(THEMES, { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith("__"))
  .map(({ name: id }) => {
    const theme = JSON.parse(readFileSync(join(THEMES, id, "theme.json"), "utf8")) as { id: string; name: string; kind: string; background: { type: string; file?: string } };
    return { id, theme, picture: theme.background.file ? readFileSync(join(THEMES, id, theme.background.file)).toString("base64") : "" };
  });

/** The colours a theme's file may name, from the shell's own list. */
const COLOURS = [.../COLORS: [^=]*= \[([^\]]*)\]/.exec(readFileSync(join(THEMES, "../src/term_themes.rs"), "utf8"))![1].matchAll(/"(\w+)"/g)].map((m) => m[1]);

/** The shell's side: `__pick` names the picture the "dialog" gives (null: closed), `__disk` holds the theme folders and
 *  their files, over a reload too, and `__keep` is what the watcher does after a change. */
async function shell(page: Page, bundled: typeof BUNDLED = []) {
  await page.addInitScript(([ours, colours]) => {
    const w = window as unknown as Win;
    w.__disk = JSON.parse(sessionStorage.getItem("__disk") ?? "{}") as Win["__disk"];
    const told = new Set<() => void>();
    const changed = () => told.forEach((fn) => fn());
    const keep = () => sessionStorage.setItem("__disk", JSON.stringify(w.__disk));
    w.__keep = () => (keep(), changed());
    let n = 0;
    const last = (id: string) => (w.__disk[id][String(w.__disk[id][".last-picture"])] ? String(w.__disk[id][".last-picture"]) : null);
    const check = (id: string) => {
      const files = w.__disk[id];
      const e = { id, theme: null as null | { background: { type: string; file: string } }, problems: [] as unknown[], stamp: String(files["theme.json"]), picture: "", spare: null as string | null };
      try {
        const theme = JSON.parse(files["theme.json"] as string);
        const { type, file } = theme.background;
        if (type === "image" && !files[file]) e.problems.push({ field: "background.file", wrong: "missing", accepted: `the picture ${file} to the theme's folder` });
        else if (theme.fontSize > 24) e.problems.push({ field: "fontSize", wrong: "refused", accepted: "a number from 9 to 24" });
        else [e.theme, e.picture, e.spare] = [theme, type === "image" ? `${file}${files[file].length}` : "", type === "image" ? null : last(id)];
      } catch {
        e.problems.push({ field: "theme.json", wrong: "refused", accepted: "valid JSON (line 1, column 9)" });
      }
      return e;
    };
    const draw = (w.__draw = async (name: string): Promise<ArrayBuffer> => {
      if (name === "broken") return new TextEncoder().encode("not a picture").buffer as ArrayBuffer;
      const c = document.createElement("canvas");
      const x = c.getContext("2d")!;
      if (name === "stripes" || name === "nearly-white") {
        [c.width, c.height] = [2560, 1600];
        const [every, at, wide] = name === "stripes" ? [40, 7, 6] : [10, 5, 9];
        x.fillStyle = "#05060a";
        x.fillRect(0, 0, 2560, 1600);
        x.fillStyle = "#ffffff";
        for (let i = at - every; i < 2560; i += every) x.fillRect(i, 0, wide, 1600);
        return (await new Promise<Blob>((res) => c.toBlob((b) => res(b!), "image/png"))).arrayBuffer();
      }
      if (name === "small") {
        [c.width, c.height] = [60, 40];
        for (let i = 0; i < 2400; i++) ((x.fillStyle = (i % 60 >> 2) % 2 === (Math.floor(i / 60) >> 2) % 2 ? "#a0a0a0" : "#101010"), x.fillRect(i % 60, Math.floor(i / 60), 1, 1));
        return (await new Promise<Blob>((res) => c.toBlob((b) => res(b!), "image/png"))).arrayBuffer();
      }
      [c.width, c.height] = [3200, 1800];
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
    });
    type Choice = { version: 1; dark: string | null; light: string | null; mode: null; undo: { slot: "dark" | "light"; id: string; was: string | null }[] };
    const choice = () => JSON.parse(sessionStorage.getItem("__choice") ?? '{"version":1,"dark":null,"light":null,"mode":null,"undo":[]}') as Choice;
    w.__apply = (id, tell, look = "dark") => {
      const c = choice();
      c.undo.push({ slot: look, id: `file:${id}`, was: c[look] });
      c[look] = `file:${id}`;
      sessionStorage.setItem("__choice", JSON.stringify(c));
      if (tell) changed();
    };
    w.__omherThemeHost = {
      read: async () => [
        ...Object.keys(w.__disk).sort().map(check),
        ...ours.filter((b) => !w.__disk[b.id]).map((b) => ({ id: b.id, theme: b.theme, problems: [], stamp: b.id, picture: b.picture && b.id, spare: null, bundled: true })),
      ],
      onChange: (fn: () => void) => void told.add(fn),
      // term_choice.rs: the choice, kept over a reload; `__apply` is `omher theme apply`
      choice: async (act: { act: string; slot: "dark" | "light"; id: string; dark: string; light: string }) => {
        const c = choice();
        if (act.act === "read" && !sessionStorage.getItem("__choice")) return c;
        if (act.act === "read") (c.dark ??= act.dark), (c.light ??= act.light), c.undo.forEach((u) => (u.was ??= act[u.slot]));
        else if (act.act === "pick") (c[act.slot] = act.id), (c.undo = c.undo.filter((u) => u.slot !== act.slot));
        else if (act.act === "keep") c.undo = [];
        else {
          const u = c.undo.pop();
          if (u) c[u.slot] = u.was;
        }
        sessionStorage.setItem("__choice", JSON.stringify(c));
        return c;
      },
      save: async (theme: { id: string; colors?: Record<string, string>; background: { file?: string } }, stamp: string | null, drop: string | null) => {
        const other = Object.keys(theme.colors ?? {}).find((c) => !colours.includes(c));
        if (other) throw `colors.${other}: not a field here`;
        const files = w.__disk[theme.id];
        if (stamp === null && files) throw "exists";
        if (stamp === null && w.__full) throw "theme unavailable";
        if (stamp !== null && files?.["theme.json"] !== stamp) throw "changed";
        if (theme.background.file && !files?.[theme.background.file]) throw "background.file: missing";
        const next = { ...files, "theme.json": JSON.stringify(theme) };
        const was = files && (JSON.parse(files["theme.json"] as string).background as { file?: string }).file;
        if (was && !theme.background.file) next[".last-picture"] = drop === was ? "" : was;
        if (drop && /^background-\d+\.jpg$/.test(drop)) delete next[drop]; // omher's own only
        w.__disk[theme.id] = next;
        keep();
        return check(theme.id);
      },
      picture: async (id: string) => !w.__disk[id] ? Uint8Array.from(atob(ours.find((b) => b.id === id)!.picture), (c) => c.charCodeAt(0)).buffer : new Uint8Array(w.__disk[id][check(id).theme!.background.file] as number[]).buffer,
      pickPicture: async () => (w.__pick ? draw(w.__pick) : null),
      putPicture: async (id: string, jpeg: Uint8Array) => {
        const name = `background-${++n}.jpg`;
        w.__disk[id][name] = [...jpeg];
        return name;
      },
    };
  }, [bundled, COLOURS] as const);
}

type Theme = { background: Record<string, unknown> } & Record<string, unknown>;
const disk = (page: Page) => page.evaluate(() => (window as unknown as Win).__disk);
const theme = async (page: Page, id: string) => JSON.parse((await disk(page))[id]["theme.json"] as string) as Theme;
const pictures = async (page: Page, id: string) => Object.keys((await disk(page))[id] ?? {}).filter((f) => /\.(png|jpg)$/.test(f));
/** A file in a theme's folder written from outside, as an agent or an editor does. */
const outside = (page: Page, id: string, text: string) =>
  page.evaluate(
    ([i, t]) => {
      const w = window as unknown as Win;
      w.__disk[i] = { ...w.__disk[i], "theme.json": t };
      w.__keep();
    },
    [id, text] as const,
  );
const stored = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.term") ?? "{}") as Record<string, unknown>);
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

/** The theme "t" with this background, written from outside and picked for both app themes: for the tests that are about
 *  the terminal. What `b` leaves out stays; `none` picks omher's own again. */
async function background(page: Page, b: Record<string, unknown> | "none", more: Record<string, unknown> = {}) {
  await page.evaluate(
    async ([patch, rest]) => {
      const w = window as unknown as Win;
      const { writeTermSettings } = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings: (p: unknown) => void };
      const { onThemeFiles, themeFile } = (await import("/src/sessions/term/theme-files.ts" as string)) as { onThemeFiles: (fn: () => void) => () => void; themeFile: (id: string) => { theme: { background: unknown } } | undefined };
      if (patch === "none") writeTermSettings({ ...rest, themeDark: "omher-dark", themeLight: "omher-light" });
      else {
        const light = document.documentElement.dataset.theme === "light";
        const was = w.__disk.t ? (JSON.parse(w.__disk.t["theme.json"] as string).background as object) : {};
        const next = { ...was, ...patch } as { type: string; name?: string; file?: string };
        const files = { ...w.__disk.t };
        if (next.name) {
          next.file = `${next.name}.png`;
          files[next.file] = [...new Uint8Array(await w.__draw(next.name))];
          delete next.name;
        }
        files["theme.json"] = JSON.stringify({ version: 1, id: "t", name: "Test", kind: light ? "light" : "dark", background: next });
        w.__disk.t = files;
        writeTermSettings({ ...rest, themeDark: "file:t", themeLight: "file:t" });
        themeFile("t");
        w.__keep();
        while (JSON.stringify(themeFile("t")?.theme?.background) !== JSON.stringify(next)) await new Promise<void>((res) => { const off = onThemeFiles(() => (off(), res())); });
        const image = () => next.type !== "image" || document.documentElement.style.getPropertyValue("--term-backdrop").includes("blob:");
        for (let i = 0; i < 200 && !image(); i++) await new Promise((res) => setTimeout(res, 25));
      }
      // the new look has its own frame: xterm's GPU renderer keeps the old cell boxes when a theme change and a cleared
      // screen fall into one (nothing to do with a background)
      await new Promise<void>((res) => requestAnimationFrame(() => requestAnimationFrame(() => res())));
    },
    [b, more] as const,
  );
}
const GRADIENT = { type: "gradient", from: "#6c48b5", to: "#a84e73", angle: 135, veil: 0.8 };
const choose = (page: Page, name: Picture, more: Record<string, unknown> = {}) => background(page, { type: "image", name, fit: "cover", soften: "none", veil: 0.8 }, more);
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

/** The worst contrast of body text against any one device pixel of the box, as it is on the screen now. */
async function leastIn(page: Page, box: { x: number; y: number; w: number; h: number }, text = FOREGROUND): Promise<number> {
  const clip = { x: Math.ceil(box.x), y: Math.ceil(box.y), width: Math.floor(box.w), height: Math.floor(box.h) };
  const png = (await page.screenshot({ animations: "disabled", caret: "initial", clip })).toString("base64");
  const seen = await page.evaluate(async (data) => {
    const img = new Image();
    img.src = `data:image/png;base64,${data}`;
    await img.decode();
    const c = document.createElement("canvas");
    [c.width, c.height] = [img.width, img.height];
    const x = c.getContext("2d", { willReadFrequently: true })!;
    x.drawImage(img, 0, 0);
    const px = new Uint32Array(x.getImageData(0, 0, c.width, c.height).data.buffer);
    return [...new Set(px)].map((v) => [v & 255, (v >> 8) & 255, (v >> 16) & 255] as [number, number, number]);
  }, png);
  return Math.min(...seen.map((c) => contrast(text, c)));
}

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
  await background(page, GRADIENT);
  expect(await inForce(page)).toMatchObject({ clear: true, attr: true });
  await wait();
  expect((await terminal.screenshot({ animations: "disabled", caret: "initial" })).equals(before)).toBe(false);
  await background(page, "none");
  await wait();
  expect(await inForce(page)).toMatchObject(none);
  expect(await page.evaluate(() => document.documentElement.style.getPropertyValue("--term-backdrop"))).toBe("");
  expect((await terminal.screenshot({ animations: "disabled", caret: "initial" })).equals(before)).toBe(true);
});

test("Settings: a gradient, then a picture, live in the preview and in the terminal; both go to the theme's file, the settings hold its id", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await newTerminal(page);
  await settings(page);
  const preview = page.getByTestId("term-preview");
  const ID = "my-omher-dark";
  await expect(seg(page, "term-bg", "None")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("term-bg-visible")).toHaveCount(0);
  expect(await disk(page)).toEqual({});
  await seg(page, "term-bg", "Gradient").click();
  await expect(preview).toHaveCSS("background-image", /linear-gradient\(135deg, rgb\(108, 72, 181\), rgb\(168, 78, 115\)\)/);
  // the person's own copy of the theme was made and picked; it follows omher's colours
  await expect(page.getByTestId(`term-theme-file:${ID}`)).toHaveAttribute("aria-checked", "true");
  expect(await theme(page, ID)).toEqual({ version: 1, id: ID, name: "My omher Dark", kind: "dark", colors: {}, background: GRADIENT });
  expect(await stored(page)).toMatchObject({ themeDark: `file:${ID}`, themeLight: "omher-light" });
  await expect(page.getByRole("slider", { name: "Gradient visibility" })).toHaveValue("20");
  await page.getByTestId("term-bg-to").fill("#00aa88");
  await expect(preview).toHaveCSS("background-image", /rgb\(0, 170, 136\)/);
  await expect.poll(async () => (await theme(page, ID)).background.to).toBe("#00aa88");
  await page.getByTestId("term-bg-row").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "term-bg-settings-gradient.png"), animations: "disabled" });

  await seg(page, "term-bg", "Picture").click();
  await pick(page, null); // the dialog was closed
  await pick(page, "broken");
  await expect(page.getByTestId("term-bg-problem")).toHaveText("This picture could not be used. Try another file.");
  expect(await pictures(page, ID)).toEqual([]);
  expect((await theme(page, ID)).background.type).toBe("gradient");
  await pick(page, "bright");
  await expect(page.getByTestId("term-bg-problem")).toHaveCount(0);
  await expect(preview).toHaveCSS("background-image", /url\("blob:/);
  await expect(preview).toHaveCSS("background-size", /cover/);

  // what is kept: one JPEG of 2560 px, with nothing of the file but its picture
  const [first] = await pictures(page, ID);
  expect(await pictures(page, ID)).toHaveLength(1);
  const copy = await page.evaluate(
    async ([i, f]) => {
      const bytes = new Uint8Array((window as unknown as Win).__disk[i][f] as number[]);
      const img = await createImageBitmap(new Blob([bytes]));
      return { start: [...bytes.slice(0, 3)], w: img.width, h: img.height, exif: new TextDecoder("latin1").decode(bytes).includes("Exif") };
    },
    [ID, first] as const,
  );
  expect(copy).toEqual({ start: [0xff, 0xd8, 0xff], w: 2560, h: 1440, exif: false });
  expect((await theme(page, ID)).background).toEqual({ type: "image", file: first, fit: "cover", soften: "none", veil: 0.8 });
  expect(await page.evaluate(() => localStorage.getItem("omher.term"))).not.toMatch(/blob:|data:|\.png|\.jpg/);

  // the file's veil of 0.8 is 20% to a person; the slider ends where the text would get hard to read
  const visible = page.getByRole("slider", { name: "Picture visibility" });
  await expect(visible).toHaveValue("20");
  await expect(visible).toHaveAttribute("min", "5");
  await expect(visible).toHaveAttribute("max", "33");
  await expect(page.getByTestId("term-bg-visible-row")).toContainText("At more than 33% the text would be hard to read here.");
  await visible.fill("30");
  await expect(preview).toHaveCSS("background-image", /rgba\(13, 14, 17, 0\.7\)/);
  await expect.poll(async () => (await theme(page, ID)).background.veil).toBe(0.7);
  await visible.focus();
  await page.keyboard.press("End");
  await expect(page.getByTestId("term-bg-visible-n")).toHaveText("33%");
  await expect.poll(async () => (await theme(page, ID)).background.veil).toBe(0.67);
  await visible.fill("20");

  await seg(page, "term-bg-fit", "Repeat").click();
  await expect(preview).toHaveCSS("background-repeat", /repeat/);
  await expect(preview).toHaveCSS("background-size", /2560px/);
  await seg(page, "term-bg-fit", "Whole").click();
  await expect(preview).toHaveCSS("background-size", /contain/);
  await seg(page, "term-bg-fit", "Fill").click();
  await page.getByTestId("term-bg-row").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "term-bg-settings-picture.png"), animations: "disabled" });

  // Soften draws the picture once more, blurred; the file keeps the clear one, and nothing is a live filter
  const clear = await preview.evaluate((e) => getComputedStyle(e).backgroundImage);
  await seg(page, "term-bg-soften", "A lot").click();
  await expect.poll(async () => (await theme(page, ID)).background.soften).toBe("strong");
  await expect.poll(() => preview.evaluate((e) => getComputedStyle(e).backgroundImage)).not.toBe(clear);
  expect(await pictures(page, ID)).toEqual([first]);
  expect(await page.evaluate(() => [...document.querySelectorAll("*")].some((e) => getComputedStyle(e).filter.includes("blur") || (getComputedStyle(e).backdropFilter || "none") !== "none"))).toBe(false);
  await seg(page, "term-bg-soften", "Off").click();

  // None keeps the picture for later; another one takes its place; Remove leaves nothing
  await seg(page, "term-bg", "None").click();
  await expect(preview).toHaveCSS("background-image", "none");
  expect(await pictures(page, ID)).toEqual([first]);
  await seg(page, "term-bg", "Picture").click();
  await expect(preview).toHaveCSS("background-image", /url\("blob:/);
  await pick(page, "dark");
  await expect.poll(() => pictures(page, ID)).toHaveLength(1);
  expect(await pictures(page, ID)).not.toContain(first);
  await back(page);
  expect(await inForce(page)).toMatchObject({ clear: true, attr: true });
  await settings(page);
  await page.getByTestId("term-bg-remove").click();
  await expect(seg(page, "term-bg", "None")).toHaveAttribute("aria-checked", "true");
  await expect.poll(() => pictures(page, ID)).toEqual([]);
  expect((await theme(page, ID)).background).toEqual({ type: "none" });
});

test("an edit from outside shows in the open terminal; a half-written or refused file keeps the last look and Settings says why", async ({ page }) => {
  await shell(page);
  await openApp(page, { term: { themeDark: "file:harbour", fontSize: 13, padding: 6 } });
  await newTerminal(page);
  const look = () =>
    page.evaluate(() => {
      const host = document.querySelector('[data-testid="terminal"] .xterm');
      const o = [...((window as unknown as Win).__omherTerms ?? [])].find((x) => x.element === host)!.options as Record<string, unknown> & { theme: Record<string, string> };
      return { red: o.theme.red, size: o.fontSize, cursor: o.cursorStyle, pad: getComputedStyle(document.querySelector('[data-testid="terminal"]')!).getPropertyValue("--term-pad"), veil: document.documentElement.style.getPropertyValue("--term-backdrop") };
    });
  expect(await look()).toMatchObject({ size: 13, pad: "6px", veil: "" });
  const file = (more: object) => JSON.stringify({ version: 1, id: "harbour", name: "Night harbour", kind: "dark", background: { type: "none" }, ...more });
  await outside(page, "harbour", file({ colors: { red: "#ff0066" }, fontSize: 16, cursorStyle: "bar" }));
  await expect.poll(look).toMatchObject({ red: "#ff0066", size: 16, cursor: "bar", pad: "6px" });
  // a veil of 0 over white: the app keeps the text readable whatever the file says
  await outside(page, "harbour", file({ fontSize: 16, background: { type: "gradient", from: "#ffffff", to: "#ffffff", angle: 0, veil: 0 } }));
  await expect.poll(async () => Number(/rgba\(13, 14, 17, (0\.\d+)\)/.exec((await look()).veil)?.[1] ?? 0)).toBeGreaterThan(0.6);
  const good = await look();

  await outside(page, "harbour", '{"version": 1, "id":');
  await outside(page, "other", JSON.stringify({ version: 1, id: "other", name: "Other", kind: "dark", fontSize: 99, background: { type: "none" } }));
  await settings(page);
  await expect(page.getByTestId("term-file-bad-harbour").first()).toHaveText("harbour: this theme file has a problem. The last version that worked is still in use.theme.json is not accepted. Accepted: valid JSON (line 1, column 9)");
  await expect(page.getByTestId("term-file-bad-other")).toContainText("fontSize is not accepted. Accepted: a number from 9 to 24");
  await expect(page.getByTestId("term-bg")).toHaveCount(0); // a file being written is not written over
  await page.getByTestId("term-file-bad-other").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "term-theme-file-problem.png"), animations: "disabled" });
  await back(page);
  expect(await look()).toEqual(good);

  // put right again; then the size the theme decides is changed in Settings and by the zoom key, in the file
  await outside(page, "harbour", file({ fontSize: 15 }));
  await expect.poll(look).toMatchObject({ size: 15, veil: "" });
  await settings(page);
  await expect(page.getByTestId("term-font-size-row")).toContainText("Set by the theme Night harbour.");
  await page.getByTestId("term-font-size").getByRole("button").last().click();
  await expect.poll(async () => (await theme(page, "harbour")).fontSize).toBe(15.5);
  await back(page);
  await page.locator(".xterm-helper-textarea").first().focus();
  await page.keyboard.press((await platformIsMac(page)) ? "Meta+Equal" : "Control+Equal");
  await expect.poll(async () => Number((await theme(page, "harbour")).fontSize)).toBeGreaterThan(15.5);
  expect((await stored(page)).fontSize).toBe(13);
});

test("a theme file comes back after a reload; one that is gone is omher's own theme, with no dialog", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await choose(page, "dark");
  // openApp stores its own terminal settings on every load; this test's come after them
  await page.addInitScript(() => localStorage.setItem("omher.term", JSON.stringify({ themeDark: "file:t" })));
  await page.reload();
  await newTerminal(page);
  await expect.poll(async () => (await inForce(page)).image).toContain("blob:");
  await page.evaluate(() => sessionStorage.removeItem("__disk"));
  const dialogs: string[] = [];
  page.on("dialog", (d) => (dialogs.push(d.message()), void d.dismiss()));
  await page.reload();
  await newTerminal(page);
  await page.waitForTimeout(300);
  expect(await inForce(page)).toMatchObject({ clear: false, theme: "#0d0e11", image: "none", attr: false });
  expect(dialogs).toEqual([]);
});

test("without the shell there is no Background, and a picked file is omher's own theme", async ({ page }) => {
  await openApp(page, { term: { themeDark: "file:t" } });
  await newTerminal(page);
  expect(await inForce(page)).toMatchObject({ clear: false, theme: "#0d0e11", image: "none", attr: false });
  await settings(page);
  await expect(page.getByTestId("term-bg-row")).toHaveCount(0);
  await expect(page.getByTestId("term-theme-omher-dark")).toHaveAttribute("aria-checked", "true");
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
        await choose(page, name, { gpu });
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
        // a dim, italic or underlined cell with no background of its own shows the picture, as a plain one does
        expect(box, "the corner of a dim cell against the bare picture").toBeLessThanOrEqual(2);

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

test("GPU on: a picture shows even when the plain colour was drawn just before it", async ({ page }) => {
  await shell(page);
  await openApp(page, { term: { gpu: "off", cursorBlink: false } });
  await newTerminal(page);
  await feed(page, SCREEN);
  await background(page, { type: "image", name: "busy", fit: "cover", soften: "none", veil: 0.5 }, { gpu: "on" });
  await expect.poll(async () => { const f = await inForce(page); return [f.clear, f.gpu]; }).toEqual([true, true]);
  // the theme's plain colour and then the clear one, both before a frame is shown, as when the picture is read quickly
  await page.evaluate(() => {
    type Term = { element?: HTMLElement; rows: number; options: { allowTransparency?: boolean; theme?: { background?: string } }; _core: { _renderService: { _renderer: { value: { renderRows(a: number, b: number): void } } } } };
    const host = document.querySelector('[data-testid="terminal"] .xterm');
    const term = [...(window as unknown as { __omherTerms: Set<Term> }).__omherTerms].find((t) => t.element === host)!;
    const clear = term.options.theme!;
    for (const theme of [{ ...clear, background: clear.background!.slice(0, 7) }, clear]) {
      term.options.allowTransparency = theme === clear;
      term.options.theme = theme;
      term._core._renderService._renderer.value.renderRows(0, term.rows - 1);
    }
  });
  await page.waitForTimeout(700);
  // the rows under the text: one flat colour is no picture
  const g = await grid(page);
  const clip = { x: g.x, y: g.y + g.h * (g.rows - 6), width: g.w * g.cols, height: g.h * 5 };
  const at = Array.from({ length: 60 }, (_, i) => ({ x: (((i * 37) % 97) / 97) * clip.width, y: (i / 60) * clip.height }));
  const seen = await pixels(page, at, await page.screenshot({ animations: "disabled", clip }));
  expect(new Set(seen.map(String)).size).toBeGreaterThan(4);
});

for (const name of DETAIL) {
  test(`${name}: no single pixel under the text falls below 4.5:1, filled, whole or repeated`, async ({ page }) => {
    await shell(page);
    await page.setViewportSize({ width: 1600, height: 900 });
    await openApp(page, { term: { cursorBlink: false } });
    await newTerminal(page);
    await choose(page, name, {});
    await feed(page, CLEAR);
    const g = await grid(page);
    for (const fit of ["cover", "contain", "tile"]) {
      await background(page, { fit, veil: 0 });
      await page.waitForTimeout(250);
      const least = await leastIn(page, { x: g.x, y: g.y, w: g.w * g.cols, h: g.h * g.rows });
      console.log(`MEASURED ${name} ${fit}: least contrast of any pixel at the floor ${least.toFixed(2)}`);
      expect(least, fit).toBeGreaterThanOrEqual(4.45);
    }
  });
}

/** An animated PNG, 64 by 64, that goes between red and blue five times a second. */
function moving(): number[] {
  const part = (name: string, ...body: Buffer[]) => {
    const b = Buffer.concat([Buffer.from(name), ...body]);
    const [size, sum] = [Buffer.alloc(4), Buffer.alloc(4)];
    size.writeUInt32BE(b.length - 4);
    sum.writeUInt32BE(crc32(b));
    return Buffer.concat([size, b, sum]);
  };
  const u32 = (...n: number[]) => Buffer.from(n.flatMap((v) => [0, 0, v >> 8, v & 255]));
  const frame = (rgb: number[]) => deflateSync(Buffer.concat(Array.from({ length: 64 }, () => Buffer.from([0, ...Array.from({ length: 64 }, () => rgb).flat()]))));
  const control = (n: number) => part("fcTL", u32(n, 64, 64, 0, 0), Buffer.from([0, 1, 0, 5, 0, 0]));
  return [
    ...Buffer.concat([
      Buffer.from("89504e470d0a1a0a", "hex"),
      part("IHDR", u32(64, 64), Buffer.from([8, 2, 0, 0, 0])),
      part("acTL", u32(2, 0)),
      control(0),
      part("IDAT", frame([255, 0, 0])),
      control(1),
      part("fdAT", u32(2), frame([0, 0, 255])),
      part("IEND"),
    ]),
  ];
}

test("a picture that moves is never drawn as it is, even when the shell lets one by", async ({ page }) => {
  await shell(page);
  await openApp(page, { term: { cursorBlink: false } });
  await newTerminal(page);
  await choose(page, "dark", {});
  const drawn = async () => /blob:[^"]+/.exec((await inForce(page)).image)?.[0];
  const first = await drawn();
  await page.evaluate((bytes) => {
    const w = window as unknown as Win;
    const t = JSON.parse(w.__disk.t["theme.json"] as string) as Theme;
    w.__disk.t = { "moving.png": bytes, "theme.json": JSON.stringify({ ...t, background: { ...t.background, file: "moving.png", veil: 0 } }) };
    w.__keep();
  }, moving());
  await expect.poll(drawn).not.toBe(first);
  await page.waitForTimeout(100);
  const g = await grid(page);
  const seen = new Set<string>();
  for (let i = 0; i < 6; i++) {
    seen.add(String(await pixels(page, [{ x: g.x + 20.5 * g.w, y: g.y + 10.5 * g.h }])));
    await page.waitForTimeout(130);
  }
  expect([...seen]).toHaveLength(1);
});

test("a picture placed by hand stays in the folder when it is replaced or removed, and the theme stays in use", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await newTerminal(page);
  await choose(page, "dark");
  await settings(page);
  await pick(page, "bright");
  await expect.poll(async () => (await theme(page, "t")).background.file).toBe("background-1.jpg");
  expect(await pictures(page, "t")).toEqual(["dark.png", "background-1.jpg"]);
  await page.getByTestId("term-bg-remove").click();
  await expect.poll(() => pictures(page, "t")).toEqual(["dark.png"]);
  await expect(page.getByTestId("term-file-bad-t")).toHaveCount(0);
  await expect(page.getByTestId("term-theme-file:t")).toHaveAttribute("aria-checked", "true");
  // Picture asks for one now: the file left in the folder is not what the person used last
  await seg(page, "term-bg", "Picture").click();
  await expect(page.getByTestId("term-bg-choose")).toHaveText("Choose picture…");
  expect((await theme(page, "t")).background).toEqual({ type: "none" });
});

test("a last picture that broke since it was offered is said, with Choose beside it", async ({ page }) => {
  await shell(page);
  await openApp(page);
  await newTerminal(page);
  await choose(page, "dark");
  await settings(page);
  await seg(page, "term-bg", "None").click();
  await expect.poll(async () => (await theme(page, "t")).background.type).toBe("none");
  // gone, and the watcher has not looked yet
  await page.evaluate(() => void delete (window as unknown as Win).__disk.t["dark.png"]);
  await seg(page, "term-bg", "Picture").click();
  await expect(page.getByTestId("term-bg-problem")).toBeVisible();
  await expect(page.getByTestId("term-bg-choose")).toHaveText("Choose picture…");
  await pick(page, "bright");
  await expect.poll(async () => (await theme(page, "t")).background.type).toBe("image");
  await expect(page.getByTestId("term-bg-problem")).toHaveCount(0);
});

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

  await choose(page, "busy", {});
  const clear = await page.evaluate(() => document.documentElement.style.getPropertyValue("--term-backdrop"));
  await background(page, { soften: "strong", veil: 0.6 });
  await expect.poll(() => page.evaluate(() => /blob:[^"]+/.exec(document.documentElement.style.getPropertyValue("--term-backdrop"))![0])).not.toBe(/blob:[^"]+/.exec(clear)![0]);
  await feed(page, SCREEN);
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "term-bg-light-softened.png"), animations: "disabled" });
  // OSC 11: the program's colour is drawn, opaque, over the picture
  await feed(page, `${CLEAR}\x1b]11;#203040\x07`);
  await page.waitForTimeout(300);
  expect(new Set((await pixels(page, cells.slice(0, 200))).map(String))).toEqual(new Set(["32,48,64"]));
});

test("a theme applied from outside shows at once and at the next start, and Settings says so with an Undo", async ({ page }) => {
  await shell(page);
  await page.setViewportSize({ width: 1600, height: 900 });
  await openApp(page);
  await newTerminal(page);
  await expect.poll(async () => (await inForce(page)).image).toBe("none");
  await outside(page, "rain", JSON.stringify({ version: 1, id: "rain", name: "Rainy night", kind: "dark", background: GRADIENT }));
  await page.evaluate(() => (window as unknown as Win).__apply("rain", true));
  await expect.poll(async () => (await inForce(page)).image).toContain("linear-gradient(135deg");
  await settings(page);
  await expect(page.getByTestId("term-outside")).toContainText("Rainy night was applied by an agent or a command, not from here.");
  await expect(page.getByTestId("term-theme-file:rain")).toHaveAttribute("aria-checked", "true");
  await page.screenshot({ path: join(SHOTS, "term-applied-outside.png"), animations: "disabled" });
  await page.getByTestId("term-outside-undo").click();
  await expect(page.getByTestId("term-outside")).toHaveCount(0);
  await expect(page.getByTestId("term-theme-omher-dark")).toHaveAttribute("aria-checked", "true");

  // while omher is closed
  await page.evaluate(() => (window as unknown as Win).__apply("rain", false));
  await page.reload();
  await settings(page);
  await expect(page.getByTestId("term-theme-file:rain")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("term-outside-keep").click();
  await expect(page.getByTestId("term-outside")).toHaveCount(0);
  expect((await stored(page)).themeDark).toBe("file:rain");
  // a pick of the person's own is what a later undo would go back to
  await page.getByTestId("term-theme-omher-dark").click();
  await expect.poll(() => page.evaluate(() => JSON.parse(sessionStorage.getItem("__choice")!).dark as string)).toBe("omher-dark");
});

test("a dark theme applied while omher is in its light look shows there, and Settings offers the Undo", async ({ page }) => {
  await shell(page);
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  await openApp(page, { theme: "light" });
  await newTerminal(page);
  await outside(page, "rain", JSON.stringify({ version: 1, id: "rain", name: "Rainy night", kind: "dark", background: GRADIENT }));
  await page.evaluate(() => (window as unknown as Win).__apply("rain", true, "light"));
  await expect.poll(async () => (await inForce(page)).image).toContain("linear-gradient(135deg");
  await page.screenshot({ path: join(SHOTS, "term-dark-in-light-look.png"), animations: "disabled" });
  await settings(page);
  await expect(page.getByTestId("term-outside")).toContainText("Rainy night was applied by an agent or a command, not from here.");
  await expect(page.getByTestId("term-theme-file:rain")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("term-outside-undo").click();
  await expect(page.getByTestId("term-theme-omher-light")).toHaveAttribute("aria-checked", "true");
  expect((await stored(page)).themeDark).not.toBe("file:rain");
});

test("the themes that come with omher have a group with what is behind them; a change to one makes the person's own copy", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await shell(page, BUNDLED);
  await openApp(page);
  await newTerminal(page);
  await feed(page, SCREEN);
  await settings(page);
  const group = page.getByTestId("term-themes-bundled");
  await expect(group.getByRole("radio")).toHaveCount(BUNDLED.length);
  await expect(page.getByTestId("term-themes-custom")).toHaveCount(0);
  // each row shows its own: a picture that is there, or a gradient
  const strips = await group.locator(".tm-sw").evaluateAll((all) =>
    Promise.all(all.map(async (e) => {
      const css = getComputedStyle(e).backgroundImage;
      const url = /url\("([^"]+)"\)/.exec(css)?.[1];
      const img = new Image();
      if (url) await ((img.src = url), img.decode());
      return url ? `${url.slice(-60)} ${img.naturalWidth}` : css;
    })),
  );
  expect(new Set(strips).size).toBe(BUNDLED.length);
  await page.getByTestId("term-themes").scrollIntoViewIfNeeded();
  await group.screenshot({ path: join(SHOTS, "term-bundled-rows.png"), animations: "disabled" });

  await page.getByTestId("term-theme-file:moonlit-ridge").click();
  await expect(page.getByTestId("term-preview")).toHaveCSS("background-image", /blob:/);
  await expect(page.getByTestId("term-bg-row")).toContainText("Comes with omher");
  expect(await disk(page)).toEqual({});
  // dragged: many changes, one copy, and the last one holds
  await page.getByTestId("term-bg-visible").evaluate((e) => {
    const input = e as HTMLInputElement;
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    for (const v of ["60", "50", "40"]) (set.call(input, v), input.dispatchEvent(new Event("input", { bubbles: true })));
  });
  await expect(page.getByTestId("term-theme-file:my-moonlit-ridge")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("term-bg-visible")).toHaveValue("40");
  expect(Object.keys(await disk(page))).toEqual(["my-moonlit-ridge"]);
  const ours = BUNDLED.find((b) => b.id === "moonlit-ridge")!;
  const copy = await theme(page, "my-moonlit-ridge");
  expect(copy).toMatchObject({ name: "My Moonlit Ridge", kind: "dark", background: { type: "image", fit: "cover", veil: 0.6 } });
  expect(copy.colors).toEqual((ours.theme as unknown as Theme).colors);
  expect(Buffer.from((await disk(page))["my-moonlit-ridge"][copy.background.file as string] as number[]).toString("base64")).toBe(ours.picture);
  await expect(group.getByRole("radio")).toHaveCount(BUNDLED.length);

  // a colour of one that is a gradient, and it stays a gradient
  await page.getByTestId("term-theme-file:ember").click();
  await page.getByTestId("term-colors-open").click();
  await page.getByTestId("term-color-cursor-hex").fill("#00ff00");
  await expect(page.getByTestId("term-theme-file:my-ember")).toHaveAttribute("aria-checked", "true");
  await expect.poll(async () => ((await theme(page, "my-ember")).colors as Record<string, string>).cursor).toBe("#00ff00");
  expect((await theme(page, "my-ember")).background).toEqual(BUNDLED.find((b) => b.id === "ember")!.theme.background);

  // no copy can be made: the colours say so, and the theme stays as it is
  await page.getByTestId("term-theme-file:deep-tide").click();
  await page.evaluate(() => void ((window as unknown as Win).__full = true));
  await expect(page.getByTestId("term-colors-unsaved")).toHaveCount(0);
  await page.getByTestId("term-color-cursor-hex").fill("#00ff00");
  await expect(page.getByTestId("term-colors-unsaved")).toHaveText("The change could not be saved to the theme’s file.");
  await expect(page.getByTestId("term-theme-file:deep-tide")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("term-colors").screenshot({ path: join(SHOTS, "term-colors-unsaved.png"), animations: "disabled" });
  await page.evaluate(() => void ((window as unknown as Win).__full = false));
  await page.getByTestId("term-color-cursor-hex").fill("#00ff11");
  await expect(page.getByTestId("term-theme-file:my-deep-tide")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("term-colors-unsaved")).toHaveCount(0);

  // a removed picture does not stay in the copy
  await page.getByTestId("term-theme-file:northern-lights").click();
  await page.getByTestId("term-bg-remove").click();
  await expect(page.getByTestId("term-theme-file:my-northern-lights")).toHaveAttribute("aria-checked", "true");
  await expect.poll(async () => (await theme(page, "my-northern-lights")).background).toEqual({ type: "none" });
  expect(await pictures(page, "my-northern-lights")).toEqual([]);

  // the person's own by the same name takes its place
  await outside(page, "deep-tide", JSON.stringify({ version: 1, id: "deep-tide", name: "Mine", kind: "dark", background: { type: "none" } }));
  await expect(page.getByTestId("term-themes-custom").getByTestId("term-theme-file:deep-tide")).toContainText("Mine");
  await expect(group.getByRole("radio")).toHaveCount(BUNDLED.length - 1);
  await page.getByTestId("term-search").fill("harbour");
  await expect(page.getByTestId("term-themes").getByRole("radio")).toHaveCount(1);
});

for (const gpu of ["on", "off"] as const)
  test(`GPU ${gpu}: from one picture theme to another, each picture shows behind the text`, async ({ page }) => {
    await shell(page, BUNDLED);
    await openApp(page, { term: { gpu: "off", cursorBlink: false } });
    await newTerminal(page);
    await feed(page, SCREEN);
    const pickTheme = (id: string) =>
      page.evaluate(
        async ([theme, g]) => {
          const { writeTermSettings } = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings: (p: unknown) => void };
          writeTermSettings({ themeDark: `file:${theme}`, gpu: g });
        },
        [id, gpu] as const,
      );
    const seen: Buffer[] = [];
    for (const id of ["moonlit-ridge", "harbour-lights", "northern-lights", "moonlit-ridge"]) {
      await pickTheme(id);
      await expect.poll(async () => { const f = await inForce(page); return [f.clear, f.gpu]; }).toEqual([true, gpu === "on"]);
      await page.waitForTimeout(700);
      const g = await grid(page);
      const clip = { x: g.x, y: g.y + g.h * (g.rows - 6), width: g.w * g.cols, height: g.h * 5 };
      const png = await page.screenshot({ animations: "disabled", clip });
      if (process.env.OMHER_SHOTS) await page.screenshot({ path: join(SHOTS, `term-switch-${gpu}-${seen.length}.png`) });
      // the rows under the text: one flat colour is no picture
      const at = Array.from({ length: 60 }, (_, i) => ({ x: ((i * 37) % 97) / 97 * clip.width, y: (i / 60) * clip.height }));
      expect(new Set((await pixels(page, at, png)).map(String)).size, id).toBeGreaterThan(4);
      seen.push(png);
    }
    expect(seen[1].equals(seen[0])).toBe(false);
    expect(seen[3].equals(seen[0])).toBe(true);
  });
