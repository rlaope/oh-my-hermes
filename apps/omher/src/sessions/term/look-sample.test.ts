// @vitest-environment node
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { SAMPLE_WIDE_COLS, termSample } from "./look-sample";

it("`omher theme preview` draws this sample: run scripts/theme-preview-letters.mjs after a change", () => {
  const kept = readFileSync(new URL("../../../src-tauri/theme-preview/sample.txt", import.meta.url), "utf8");
  expect(kept.replace(/\r/g, "")).toBe(termSample(SAMPLE_WIDE_COLS).replace(/\r/g, ""));
});
