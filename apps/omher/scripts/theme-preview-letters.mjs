// Makes what `omher theme preview` draws with, where no font can be read (src-tauri/src/theme_preview.rs):
//   src-tauri/theme-preview/sample.txt   the sample screen of Settings > Terminal (look-sample.ts), as its bytes (without CR)
//   src-tauri/theme-preview/letters.png  the letters in it and the rest of ASCII, 16 x 42 a cell, in the order of
//                                        letters.txt; first row JetBrains Mono Regular, second Bold (its OFL notice
//                                        is in THIRD_PARTY_NOTICES.md)
// Run it when look-sample.ts changes (look-sample.test.ts says so): node scripts/theme-preview-letters.mjs
import { readFileSync, writeFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const at = (path) => new URL(`../${path}`, import.meta.url);
const { termSample, SAMPLE_WIDE_COLS } = await import(at("src/sessions/term/look-sample.ts"));
const sample = termSample(SAMPLE_WIDE_COLS);
const ascii = Array.from({ length: 95 }, (_, i) => String.fromCharCode(32 + i));
const letters = [...new Set([...ascii, ...sample.replace(/\x1b(\[[\d;]*[A-Za-z]|[78])|[\r\n]/g, "")])];
const font = (weight) => readFileSync(at(`src/assets/fonts/JetBrainsMono-${weight}.woff2`)).toString("base64");

const browser = await chromium.launch();
const page = await browser.newPage();
const png = await page.evaluate(
  async ({ letters, fonts }) => {
    const [w, h] = [16, 42];
    const c = new OffscreenCanvas(w * letters.length, h * 2);
    const g = c.getContext("2d");
    g.fillRect(0, 0, c.width, c.height);
    g.fillStyle = "#fff";
    for (const [row, data] of fonts.entries()) {
      const face = new FontFace(`Sheet${row}`, `url(data:font/woff2;base64,${data})`);
      document.fonts.add(await face.load());
      g.font = `${w / 0.6}px Sheet${row}`;
      for (const [i, letter] of letters.entries()) {
        // every letter of this font is one cell wide: another width is another font's letter, which has no notice here
        if (Math.abs(g.measureText(letter).width - w) > 0.01) throw new Error(`JetBrains Mono has no ${letter}`);
        g.save();
        g.beginPath();
        g.rect(i * w, row * h, w, h);
        g.clip();
        g.fillText(letter, i * w, row * h + 30);
        g.restore();
      }
    }
    return [...new Uint8Array(await (await c.convertToBlob({ type: "image/png" })).arrayBuffer())];
  },
  { letters, fonts: [font("Regular"), font("Bold")] },
);
await browser.close();
writeFileSync(at("src-tauri/theme-preview/letters.png"), Buffer.from(png));
writeFileSync(at("src-tauri/theme-preview/letters.txt"), letters.join(""));
writeFileSync(at("src-tauri/theme-preview/sample.txt"), sample.replaceAll("\r", ""));
