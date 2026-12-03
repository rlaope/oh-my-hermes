// The Diff tab's patch, line by line, as what each line is (diffComments.ts comments on them). A pure parser of
// `git diff` text: every hunk header `@@ -a,b +c,d @@` sets where the next lines start, and each line inside the
// hunk gets its number in the new file (an added or a context line) or in the old file (a removed line, `old`). A
// file's path is its `diff --git` header's b-side, overridden by `rename to` and `+++ b/<path>`; a deleted file
// keeps the old path. Lines outside a hunk (headers, a commit message of the last-commit view, `Binary files … differ`,
// a `GIT binary patch` body) and `\ No newline at end of file` are never lines to comment on. An untracked file has
// no patch at all (the bridge lists it by name, `files[].untracked`), so it has no line here either.

export type DiffRow =
  /** `diff --git` header: a file starts */
  | { kind: "file"; path: string }
  /** `index`, `---`, `+++`, `new file`, `rename …` and the like: not drawn */
  | { kind: "meta" }
  /** `@@ … @@` */
  | { kind: "hunk" }
  /** a line inside a hunk: `side` new for an added or context line, old for a removed one */
  | { kind: "line"; path: string; side: "new" | "old"; line: number; sign: "+" | "-" | " "; text: string }
  /** anything else (a commit message line, `\ No newline`, a binary note) */
  | { kind: "other" };

const FILE = /^diff --git (?:"a\/.*"|a\/.+?) (?:"b\/(.*)"|b\/(.+))$/;
const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
const META = /^(---|\+\+\+|index |new file|deleted file|old mode|new mode|similarity|dissimilarity|rename |copy )/;

/** A path as git writes it after `a/` or `b/`: a quoted one loses its quotes (`"b/a b.txt"`). */
const unquote = (p: string) => (p.length > 1 && p.startsWith('"') && p.endsWith('"') ? p.slice(1, -1) : p);

/** One row per line of `patch.split("\n")`, in order. */
export function parseDiff(patch: string): DiffRow[] {
  const out: DiffRow[] = [];
  let path = "";
  let oldN = 0;
  let newN = 0;
  /** lines the open hunk still holds, old side and new side; both 0: outside a hunk */
  let oldLeft = 0;
  let newLeft = 0;
  for (const l of patch.split("\n")) {
    const inHunk = oldLeft > 0 || newLeft > 0;
    if (inHunk) {
      const c = l[0];
      if (c === " " && oldLeft > 0 && newLeft > 0) {
        out.push({ kind: "line", path, side: "new", line: newN, sign: " ", text: l.slice(1) });
        oldN++;
        newN++;
        oldLeft--;
        newLeft--;
        continue;
      }
      if (c === "-" && oldLeft > 0) {
        out.push({ kind: "line", path, side: "old", line: oldN, sign: "-", text: l.slice(1) });
        oldN++;
        oldLeft--;
        continue;
      }
      if (c === "+" && newLeft > 0) {
        out.push({ kind: "line", path, side: "new", line: newN, sign: "+", text: l.slice(1) });
        newN++;
        newLeft--;
        continue;
      }
      if (c === "\\") {
        out.push({ kind: "other" });
        continue;
      }
      // a line that does not fit the hunk's counts ends it (a cut patch, a commit message after it)
      oldLeft = newLeft = 0;
    }
    const f = FILE.exec(l);
    if (f) {
      path = f[1] ?? f[2] ?? "";
      out.push({ kind: "file", path });
      continue;
    }
    const h = HUNK.exec(l);
    if (h) {
      oldN = Number(h[1]);
      newN = Number(h[3]);
      oldLeft = h[2] === undefined ? 1 : Number(h[2]);
      newLeft = h[4] === undefined ? 1 : Number(h[4]);
      out.push({ kind: "hunk" });
      continue;
    }
    if (META.test(l)) {
      if (l.startsWith("rename to ")) path = unquote(l.slice("rename to ".length));
      else if (l.startsWith("+++ b/")) path = l.slice("+++ b/".length);
      else if (l.startsWith('+++ "b/')) path = unquote(l.slice("+++ ".length)).slice(2);
      out.push({ kind: "meta" });
      continue;
    }
    out.push({ kind: "other" });
  }
  return out;
}
