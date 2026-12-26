// What the terminal draws after xterm's lift (`minimumContrastRatio`, at omher's default), read from the screen's pixels.
// `omher theme check` (theme_check.rs) is held to the same numbers, themes.vectors.json. When xterm or a theme changes,
// this fails first; then run it with OMHER_WRITE_VECTORS=1 --workers=1, which writes what is drawn now.
import { expect, test } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { openApp } from "./term-find-helpers";

const file = new URL("../src/sessions/term/themes.vectors.json", import.meta.url);
type Drawn = Record<string, string>;
interface Row {
  id: string;
  kind: "dark" | "light";
  colors: Record<string, string>;
  background?: { type: "gradient"; from: string; to: string; angle: number; veil: number };
  drawn: Drawn;
}
const rows = JSON.parse(readFileSync(file, "utf8")) as Row[];

for (const gpu of [true, false])
  test(`text is lifted as themes.vectors.json says, drawn by ${gpu ? "the GPU" : "the page"}`, async ({ page }) => {
    test.setTimeout(180_000);
    await openApp(page);
    const drawn: Record<string, Drawn> = {};
    for (const row of rows) {
      const box = await page.evaluate(
        async ({ row, gpu }) => {
          const at = (p: string) => import(/* @vite-ignore */ p);
          const [{ Terminal }, { WebglAddon }, look, themes, settings] = await Promise.all(["/@id/@xterm/xterm", "/@id/@xterm/addon-webgl", "/src/sessions/term/look.ts", "/src/sessions/term/themes.ts", "/src/sessions/term/settings.ts"].map(at));
          await at("/node_modules/@xterm/xterm/css/xterm.css");
          document.getElementById("lift")?.remove();
          const el = document.body.appendChild(Object.assign(document.createElement("div"), { id: "lift" }));
          const { theme } = themes.fileTermTheme({ id: row.id, theme: { version: 1, id: row.id, name: row.id, kind: row.kind, colors: row.colors, background: { type: "none" } } });
          const s = { ...settings.TERM_DEFAULTS, fontSize: 32, lineHeight: 1, cursorStyle: "block", cursorBlink: false, background: row.background ?? { type: "none" } };
          const term = new Terminal({ ...look.termOptions(theme, s), cols: 24, rows: 5 });
          const css = (await at("/src/sessions/term/backdrop.ts")).backdropFor(theme, s)?.css;
          el.style.cssText = `position:fixed;inset:0;z-index:99999;background:${css ?? theme.background}`;
          term.open(el);
          if (gpu) {
            const addon = new WebglAddon();
            term.loadAddon(addon);
            look.seeThroughCells(addon);
            look.trueOpacity(addon);
          }
          const cells = (from: number) => Array.from({ length: 8 }, (_, i) => `\x1b[${from + i}mM\x1b[0m `).join("");
          await new Promise<void>((done) => term.write(`${cells(30)}\r\n${cells(90)}\r\nM \x1b[2mM\x1b[0m\r\nMMMM\r\nM\x1b[D`, done));
          term.focus();
          term.select(0, 3, 4);
          for (let i = 0; i < 4; i++) await new Promise((r) => requestAnimationFrame(r));
          await new Promise((r) => setTimeout(r, 60));
          const { x, y, width, height } = el.querySelector(".xterm-screen")!.getBoundingClientRect();
          return { x, y, width, height };
        },
        { row, gpu },
      );
      const png = (await page.screenshot({ animations: "disabled", caret: "initial", clip: box })).toString("base64");
      drawn[row.id] = await page.evaluate(async ({ png, gpu }) => {
        const img = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob());
        const c = Object.assign(document.createElement("canvas"), { width: img.width, height: img.height });
        const x = c.getContext("2d")!;
        x.drawImage(img, 0, 0);
        const [w, h] = [img.width / 24, img.height / 5];
        // the commonest colour of a cell's corner is what is behind, the commonest other one is the letter's stem
        const cell = (col: number, line: number) => {
          const px = x.getImageData(Math.ceil(col * w), Math.ceil(line * h), Math.floor(w) - 1, Math.floor(h) - 1);
          const hex = (i: number) => `#${[0, 1, 2].map((k) => px.data[i + k].toString(16).padStart(2, "0")).join("")}`;
          const under = hex(4 * (px.width + 1));
          const near = (a: string, b: string) => [1, 3, 5].every((k) => Math.abs(parseInt(a.slice(k, k + 2), 16) - parseInt(b.slice(k, k + 2), 16)) < 8);
          const n = new Map<string, number>();
          for (let i = 0; i < px.data.length; i += 4) if (!near(hex(i), under)) n.set(hex(i), (n.get(hex(i)) ?? 0) + 1);
          return { under, ink: [...n].sort((a, b) => b[1] - a[1])[0]?.[0] ?? under };
        };
        const names = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"];
        const out: Record<string, string> = {};
        names.forEach((name, i) => {
          out[name] = cell(i * 2, 0).ink;
          out[`bright${name[0].toUpperCase()}${name.slice(1)}`] = cell(i * 2, 1).ink;
        });
        out.foreground = cell(0, 2).ink;
        out.dim = cell(2, 2).ink;
        out.selected = cell(1, 3).ink;
        out.selection = cell(1, 3).under;
        out.cursor = cell(0, 4).under;
        // the one thing the two draw differently: only the GPU renderer lifts it
        out[gpu ? "gpuLetter" : "cursorLetter"] = cell(0, 4).ink;
        return out;
      }, { png, gpu });
    }
    if (process.env.OMHER_WRITE_VECTORS) {
      const now = (JSON.parse(readFileSync(file, "utf8")) as Row[]).map((r) => ({ ...r, drawn: { ...r.drawn, ...drawn[r.id] } }));
      writeFileSync(file, `[\n${now.map((r) => ` ${JSON.stringify(r)}`).join(",\n")}\n]\n`);
      return;
    }
    const channels = (hex: string) => [1, 3, 5].map((k) => parseInt(hex.slice(k, k + 2), 16));
    for (const row of rows)
      for (const [what, hex] of Object.entries(drawn[row.id]!)) {
        const off = channels(hex).map((v, k) => Math.abs(v - channels(row.drawn[what]!)[k]!));
        expect(Math.max(...off), `${row.id}: ${what} is ${hex}, was ${row.drawn[what]}`).toBeLessThanOrEqual(2);
      }
  });
