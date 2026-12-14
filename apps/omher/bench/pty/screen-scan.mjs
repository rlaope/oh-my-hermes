// Node 24+ with the locked omher dependencies. Run in apps/omher.
// Pass the earlier screenAsk.ts source as the sole argument. Both classifiers
// see the same real xterm buffer. No renderer, network or model participates.
import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { cpus } from "node:os";
import { performance } from "node:perf_hooks";

const require = createRequire(import.meta.url);
const { Terminal } = require("@xterm/xterm");
const original = pathToFileURL(resolve(process.argv[2]));
const current = new URL("../../src/sessions/term/screenAsk.ts", import.meta.url);
function blob(url) {
  const bytes = readFileSync(url);
  return createHash("sha1").update("blob " + bytes.length + "\0").update(bytes).digest("hex");
}
assert.equal(blob(original), "fee5e4c07d02bdb1985dc8faa173b1d2d4fadbf7", "Expected the detector from 2ab733f8e");
const baseline = (await import(original.href)).screenAsk;
const candidate = (await import(current.href)).screenAsk;
const runs = [];
const iterations = 1000;
const order = ["base", "new", "new", "base", "base", "new", "new", "base", "base", "new", "new", "base"];

for (const rows of [30, 96]) {
  const term = new Terminal({ cols: 120, rows, allowProposedApi: true });
  try {
    const output = Array.from({ length: 2 * rows }, (_, i) =>
      "\x1b[32mPASS\x1b[0m  tests/" + i + ".ts   빌드 완료  " + "ok ".repeat(20)
    ).join("\r\n");
    await new Promise((done) => term.write(output, done));
    const b = term.buffer.active;
    let reads = 0;
    function at(y) {
      reads++;
      return b.getLine(b.baseY + y)?.translateToString(true) ?? "";
    }
    const scan = {
      base() {
        const lines = [];
        for (let y = 0; y < term.rows; y++) lines.push(at(y));
        return baseline(lines, "codex");
      },
      new() {
        // Match the per-scan cache in sessions.ts dialogRows.
        const length = term.rows;
        const tail = [];
        return candidate({ length, at: (y) => (tail[length - 1 - y] ??= at(y)) }, "codex");
      },
    };
    function measure(arm, count) {
      const fn = scan[arm];
      reads = 0;
      const start = performance.now();
      for (let i = 0; i < count; i++) {
        if (fn() !== null) throw new Error("Misclassified output");
      }
      const ms = performance.now() - start;
      assert.equal(reads, count * (arm === "base" ? rows : 1));
      return { rows, arm, reads, ms: Number(ms.toFixed(4)) };
    }
    for (const arm of ["base", "new"]) measure(arm, 500);
    for (const arm of order) runs.push(measure(arm, iterations));
  } finally {
    term.dispose();
  }
}
console.log(JSON.stringify({
  baseline: blob(original), candidate: blob(current), node: process.version, cpu: cpus()[0].model,
  columns: 120, iterations, warmup: 500, runs,
}, null, 2));
