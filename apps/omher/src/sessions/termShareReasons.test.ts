// Every reason code the page can note for a bot's request reaches the bot: the shell keeps a request's last outcome
// in the status file only when its reason is in `REASONS` (src-tauri/src/term_share.rs). Both layers are read here.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8").replace(/\r\n/g, "\n");

/** The string literals of a `type X = "a" | "b";` in termDeliver.ts. */
const union = (src: string, name: string) => {
  const m = new RegExp(`export type ${name} = ([^;]+);`).exec(src);
  if (!m) throw new Error(`no type ${name}`);
  return [...m[1]!.matchAll(/"([^"]*)"/g)].map((x) => x[1]!);
};

describe("the reasons the page notes and the shell keeps", () => {
  const rust = read("../../src-tauri/src/term_share.rs");
  const shell = [.../pub const REASONS: \[&str; \d+\] = \[([\s\S]*?)\];/.exec(rust)![1]!.matchAll(/"([^"]*)"/g)].map((x) => x[1]!);
  const share = read("./termShare.ts");
  const deliver = read("./termDeliver.ts");

  it("every one is in the shell's list", () => {
    const inUse = [.../const IN_USE: readonly string\[\] = \[([^\]]*)\]/.exec(share)![1]!.matchAll(/"([^"]*)"/g)].map((x) => x[1]!);
    // a wait that tells what the person does is noted as `in_use`; every other wait, refusal and withheld paste as itself
    const waits = union(deliver, "Hold").map((h) => (inUse.includes(h) ? "in_use" : h));
    // the codes termShare.ts notes itself: `note(link, id, outcome, "<code>")`
    const own = [...share.matchAll(/note\([^,]+, [^,]+, "[a-z]+", "([a-z_]+)"\)/g)].map((x) => x[1]!);
    expect(own).toEqual(expect.arrayContaining(["ssh", "duplicate", "too_many", "person"]));
    const page = new Set(["", ...waits, ...union(deliver, "Refusal"), ...union(deliver, "Withheld"), ...own, "in_use"]);
    for (const r of page) expect(shell, r).toContain(r);
  });
});
