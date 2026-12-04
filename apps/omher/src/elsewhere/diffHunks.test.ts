// The Diff tab's patch parsed line by line (diffHunks.ts): new and old line numbers from the hunk headers, the path
// from the headers (a rename, a quoted name, a deleted file), and the lines that are never commented on.
import { describe, expect, it } from "vitest";
import { parseDiff, type DiffRow } from "./diffHunks";

const lines = (rows: DiffRow[]) => rows.filter((r): r is Extract<DiffRow, { kind: "line" }> => r.kind === "line");

describe("parseDiff", () => {
  it("numbers context and added lines in the new file, removed lines in the old one", () => {
    const patch = [
      "diff --git a/gateway/upstream.py b/gateway/upstream.py",
      "--- a/gateway/upstream.py",
      "+++ b/gateway/upstream.py",
      "@@ -38,7 +38,7 @@ class Upstream:",
      "     pool_size = 32",
      "-    idle_timeout = 75",
      "+    idle_timeout = 55",
      "     retries = 2",
    ].join("\n");
    const rows = parseDiff(patch);
    expect(rows).toHaveLength(8);
    expect(rows.slice(0, 4).map((r) => r.kind)).toEqual(["file", "meta", "meta", "hunk"]);
    expect(lines(rows).map((r) => [r.side, r.line, r.sign, r.text])).toEqual([
      ["new", 38, " ", "    pool_size = 32"],
      ["old", 39, "-", "    idle_timeout = 75"],
      ["new", 39, "+", "    idle_timeout = 55"],
      ["new", 40, " ", "    retries = 2"],
    ]);
    expect(lines(rows).every((r) => r.path === "gateway/upstream.py")).toBe(true);
  });

  it("reads hunk headers without counts, several hunks, and several files", () => {
    const patch = [
      "diff --git a/README.md b/README.md",
      "@@ -1 +1,2 @@",
      " # gateway",
      "+Upstream closes idle connections after 60s.",
      "diff --git a/a.ts b/a.ts",
      "--- a/a.ts",
      "+++ b/a.ts",
      "@@ -1,2 +1,2 @@",
      "-one",
      "+uno",
      " two",
      "@@ -10,2 +10,3 @@ fn()",
      " ten",
      "+ten and a half",
      " eleven",
    ].join("\n");
    expect(lines(parseDiff(patch)).map((r) => `${r.path}:${r.line}${r.side === "old" ? " old" : ""}`)).toEqual([
      "README.md:1",
      "README.md:2",
      "a.ts:1 old",
      "a.ts:1",
      "a.ts:2",
      "a.ts:10",
      "a.ts:11",
      "a.ts:12",
    ]);
  });

  it("takes a renamed file's new name, a quoted name without its quotes, and a deleted file's old name", () => {
    const patch = [
      "diff --git a/old/name.ts b/new/name.ts",
      "similarity index 90%",
      "rename from old/name.ts",
      "rename to new/name.ts",
      "--- a/old/name.ts",
      "+++ b/new/name.ts",
      "@@ -3,1 +3,1 @@",
      "-a",
      "+b",
      'diff --git "a/sp ace.txt" "b/sp ace.txt"',
      '--- "a/sp ace.txt"',
      '+++ "b/sp ace.txt"',
      "@@ -0,0 +1 @@",
      "+hi",
      "diff --git a/gone.txt b/gone.txt",
      "deleted file mode 100644",
      "--- a/gone.txt",
      "+++ /dev/null",
      "@@ -1 +0,0 @@",
      "-bye",
    ].join("\n");
    expect(lines(parseDiff(patch)).map((r) => [r.path, r.side, r.line])).toEqual([
      ["new/name.ts", "old", 3],
      ["new/name.ts", "new", 3],
      ["sp ace.txt", "new", 1],
      ["gone.txt", "old", 1],
    ]);
  });

  it("never offers `\\ No newline`, a binary file, a commit message or text after a hunk as a line", () => {
    const patch = [
      "a91b0c2 docs: note the limit",
      "",
      "+ not a diff line: no hunk is open",
      "diff --git a/x.txt b/x.txt",
      "@@ -1 +1 @@",
      "-old",
      "\\ No newline at end of file",
      "+new",
      "\\ No newline at end of file",
      "diff --git a/logo.png b/logo.png",
      "index 1111111..2222222 100644",
      "Binary files a/logo.png and b/logo.png differ",
      "diff --git a/y.bin b/y.bin",
      "GIT binary patch",
      "literal 12",
      "+zcmZ?wbhEHbRA",
    ].join("\n");
    const rows = parseDiff(patch);
    expect(rows).toHaveLength(patch.split("\n").length);
    expect(lines(rows).map((r) => `${r.path}:${r.line}:${r.sign}`)).toEqual(["x.txt:1:-", "x.txt:1:+"]);
  });

  it("gives an untracked file nothing to comment on: it has no patch, and an empty patch has no lines", () => {
    expect(lines(parseDiff(""))).toEqual([]);
    expect(parseDiff("")).toEqual([{ kind: "other" }]);
  });
});
