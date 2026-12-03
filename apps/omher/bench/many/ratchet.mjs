#!/usr/bin/env node
// CI ratchet for the many-terminals bench: fails when the hidden-terminal or the parking fix regresses.
// Reads bench.mjs output files (raw/<label>-chromium.json for bg, raw/<label>-park-chromium.json for park) and fails
// when, at the median of the runs:
//   bg:   `updates` > 0    (hidden output re-renders the sessions list again)
//         `selHidden` > 0  (a hidden terminal redraws its rows on a selection refresh again)
//         `rendersHidden` > 0, or missing  (a hidden terminal renders its rows by any other path)
//   park: `parked` < N-1   (the hidden terminals are not parked)
//         total after the wait (`bufParkMB + snapMB + heapParkMB`) > the ceiling for that size
// Both a bg and a park file must be given.
//
// Ceiling: 2x today's value for the CI size (--n 8 --mb 1 --secs 4 --runs 1). Measured on 2026-12-03 at 4972156 on an
// Apple M4 Pro (macOS 26.6.2), Playwright Chromium, vite dev + mock host:
//   node bench/many/bench.mjs --n 8 --mb 1 --secs 4 --runs 1 --label ci --park --port 5315 --mock 5415
//   -> bufParkMB 8.7 + snapMB 4 + heapParkMB 18.3 = 31.0 MB (parked 7). Ceiling 62 MB.
// Without parking the same size keeps about 66 MB of xterm buffers alone (bufMB after fill), so the ceiling catches a
// build that stops parking even when `parked` were miscounted.
//
// usage: node bench/many/ratchet.mjs bench/many/raw/ci-*
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

/** MB ceiling of the total after the park wait, by `${n}x${mb}`. */
export const CEILINGS = { "8x1": 62 };

const med = (s, k) => (s[k] && typeof s[k] === "object" ? s[k].median : s[k]);

/** The failures (empty: passes) for parsed bench files ({summary, runs}). */
export function check(docs) {
  const fails = [];
  const lines = [];
  const bg = docs.filter((d) => d.summary?.scenario === "bg");
  const park = docs.filter((d) => d.summary?.scenario === "park");
  if (!bg.length) fails.push("no bg bench file");
  if (!park.length) fails.push("no park bench file");
  for (const { summary: s } of bg) {
    const updates = med(s, "updates");
    const selHidden = med(s, "selHidden");
    const rendersHidden = med(s, "rendersHidden");
    lines.push(`bg n=${s.n} mb=${s.mb}: updates ${updates}, selHidden ${selHidden}, rendersHidden ${rendersHidden}`);
    if (!(updates === 0)) fails.push(`bg: store updates ${updates} > 0 (hidden output re-renders the sessions list)`);
    if (!(selHidden === 0)) fails.push(`bg: selHidden ${selHidden} > 0 (hidden terminals redraw on selection refresh)`);
    if (!(rendersHidden === 0)) fails.push(`bg: rendersHidden ${rendersHidden} > 0 (hidden terminals render their rows)`);
  }
  for (const { summary: s } of park) {
    const parked = med(s, "parked");
    const total = Math.round(((med(s, "bufParkMB") ?? NaN) + (med(s, "snapMB") ?? NaN) + (med(s, "heapParkMB") ?? NaN)) * 10) / 10;
    const ceiling = CEILINGS[`${s.n}x${s.mb}`];
    lines.push(`park n=${s.n} mb=${s.mb}: parked ${parked}, total after wait ${total} MB (ceiling ${ceiling ?? "none"})`);
    if (!(parked >= s.n - 1)) fails.push(`park: parked ${parked} < ${s.n - 1}`);
    if (ceiling === undefined) fails.push(`park: no ceiling for n=${s.n} mb=${s.mb} (CEILINGS has ${Object.keys(CEILINGS).join(", ")})`);
    else if (!(total <= ceiling)) fails.push(`park: total after wait ${total} MB > ceiling ${ceiling} MB`);
  }
  return { fails, lines };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const files = process.argv.slice(2);
  const { fails, lines } = check(files.map((f) => JSON.parse(readFileSync(f, "utf8"))));
  for (const l of lines) console.log(l);
  if (fails.length) {
    for (const f of fails) console.error(`RATCHET FAIL ${f}`);
    process.exit(1);
  }
  console.log(`ratchet ok (${files.length} files)`);
}
