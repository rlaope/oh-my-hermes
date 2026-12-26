// The numbers `omher theme check` is held to (fixtures/term-pictures/page.json, theme_picture.rs): what the page itself
// measures of the same pictures. A browser that measures something else now fails here first; then make page.json again.
import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openApp } from "./term-find-helpers";

type Spots = [number, number, number][];
interface Row {
  file: string;
  soften: string;
  chromium: { size: [number, number]; bright: Spots; dark: Spots };
}
const dir = new URL("./fixtures/term-pictures/", import.meta.url);
const rows = JSON.parse(readFileSync(new URL("page.json", dir), "utf8")) as Row[];

test("the page measures a theme's picture as page.json says", async ({ page }) => {
  await openApp(page);
  for (const row of rows) {
    const bytes = [...readFileSync(new URL(row.file, dir))];
    const got = await page.evaluate(
      async ({ bytes, id, soften }) => {
        const [backdrop, picture, veil] = await Promise.all(["backdrop", "picture", "veil"].map((f) => import(/* @vite-ignore */ `/src/sessions/term/${f}.ts`)));
        (window as unknown as { __omherThemeHost: unknown }).__omherThemeHost = { picture: async () => new Uint8Array(bytes).buffer };
        const theme = { background: "#0d0e11", foreground: "#d6d9e0" };
        const look = { background: { type: "image", id, picture: id, file: id, fit: "cover", soften, veil: 0 } };
        const url = await new Promise<string>((done) => {
          const ask = () => {
            const css = backdrop.backdropFor(theme, look)?.css;
            if (css) done(/blob:[^"]+/.exec(css)![0]);
            else setTimeout(ask, 20);
          };
          ask();
        });
        const img = await picture.decodePicture(url);
        const { bright, dark } = veil.tonesOf(picture.pixelsOf(img));
        return { size: [img.naturalWidth, img.naturalHeight], bright, dark };
      },
      { bytes, id: `${row.file}-${row.soften}`, soften: row.soften },
    );
    expect(got.size, row.file).toEqual(row.chromium.size);
    // one more step than this and theme_picture.rs `SLACK` no longer covers it
    const near = (a: Spots, b: Spots) => Math.max(...a.flat().map((v, i) => Math.abs(v - b.flat()[i])));
    expect(Math.max(near(got.bright, row.chromium.bright), near(got.dark, row.chromium.dark)), `${row.file} ${row.soften}`).toBeLessThanOrEqual(1);
  }
});
