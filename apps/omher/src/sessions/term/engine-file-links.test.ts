import { afterEach, describe, expect, it, vi } from "vitest";
import { activateFileLink, fileLinkHint, fileLinksAt, findFilePaths, FILE_PATH_MAX, FILE_PROBE_KEEP_MS, keep, keyOf } from "./engine-file-links";
import type { CellRow } from "./engine-cell-links";

const one = (text: string) => findFilePaths(text).map((f) => ({ covers: text.slice(f.start, f.end), path: f.path, line: f.line, col: f.col }));
const paths = (text: string) => findFilePaths(text).map((f) => f.path);

describe("file links: what is a path (docs/OMHER-BOUNDARY.md rule 59)", () => {
  it("absolute, home and relative paths, with the punctuation a sentence puts after them left out", () => {
    expect(paths("cat /etc/hosts")).toEqual(["/etc/hosts"]);
    expect(paths("see ~/notes/plan.md.")).toEqual(["~/notes/plan.md"]);
    expect(paths("run ./build.sh, then ../x/y.txt!")).toEqual(["./build.sh", "../x/y.txt"]);
    expect(paths("(see /tmp/a.txt)")).toEqual(["/tmp/a.txt"]);
    expect(paths("wrote src/app/main.ts and README.md")).toEqual(["src/app/main.ts", "README.md"]);
    expect(paths("C:\\Users\\you\\a.txt")).toEqual(["C:\\Users\\you\\a.txt"]);
    expect(paths("error:/abs/x.c")).toEqual(["/abs/x.c"]);
  });

  it("a line and column after it: the link covers them and they are kept apart from the path", () => {
    expect(one("  --> src/main.rs:42:7")).toEqual([{ covers: "src/main.rs:42:7", path: "src/main.rs", line: 42, col: 7 }]);
    expect(one("a.c:12:5: error: x")).toEqual([{ covers: "a.c:12:5", path: "a.c", line: 12, col: 5 }]);
    expect(one("src/a.ts(12,5): error TS2322")).toEqual([{ covers: "src/a.ts(12,5)", path: "src/a.ts", line: 12, col: 5 }]);
    expect(one("C:\\x\\b.cs(3): warning")).toEqual([{ covers: "C:\\x\\b.cs(3)", path: "C:\\x\\b.cs", line: 3, col: undefined }]);
    expect(one("C:\\x\\a.txt:3")).toEqual([{ covers: "C:\\x\\a.txt:3", path: "C:\\x\\a.txt", line: 3, col: undefined }]);
    // Python names the line after the quoted path; the link is the path
    expect(one('  File "/x/y.py", line 42, in <module>')).toEqual([{ covers: "/x/y.py", path: "/x/y.py", line: 42, col: undefined }]);
  });

  it("a quoted path keeps its spaces; a Korean particle after an extension or a line is not part of it", () => {
    expect(paths("`/tmp/한글 폴더/시안 A.png`")).toEqual(["/tmp/한글 폴더/시안 A.png"]);
    expect(paths("파일은 ~/Desktop/a/index.html이야. 바로 열어봐")).toEqual(["~/Desktop/a/index.html"]);
    expect(one("src/main.rs:42에서")).toEqual([{ covers: "src/main.rs:42", path: "src/main.rs", line: 42, col: undefined }]);
    expect(paths("/tmp/이야.png")).toEqual(["/tmp/이야.png"]);
  });

  it("no path: web addresses, network paths, globs, variables, numbers, `~user`, the root alone, too long", () => {
    for (const text of [
      "https://example.com/a/b.html",
      "see http://localhost:3000/x/y.js now",
      "//server/share/x",
      "\\\\server\\share\\x.txt",
      "*.ts",
      "$HOME/x.txt",
      "v1.2 and 3.14",
      "~root/x",
      "/",
      "~",
      "hello world",
      `/${"a".repeat(FILE_PATH_MAX)}`,
    ]) {
      expect(paths(text), text).toEqual([]);
    }
    expect(paths(`/${"a".repeat(FILE_PATH_MAX - 1)}`)).toHaveLength(1);
  });
});

const rows = (...lines: [string, boolean][]): ((y: number) => CellRow | undefined) => {
  const made = lines.map(([text, wrapped]) => {
    const cols: string[] = [];
    for (const ch of text) {
      cols.push(ch);
      if (/[\uac00-\ud7af]/.test(ch)) cols.push(""); // a wide character's right half
    }
    return { cols, wrapped };
  });
  return (y) => made[y];
};

describe("file links: from the screen's cells", () => {
  it("a path that wraps onto the next row is one link, found from either row", () => {
    const r = rows(["see /tmp/aaaa", false], ["bbbb.txt done", true]);
    const want = { start: { x: 4, y: 0 }, end: { x: 7, y: 1 } };
    for (const y of [0, 1]) {
      const [l] = fileLinksAt(r, y);
      expect(l?.found.path).toBe("/tmp/aaaabbbb.txt");
      expect({ start: l?.start, end: l?.end }).toEqual(want);
    }
  });

  it("wide characters take two cells and the link ends on the right one", () => {
    const [l] = fileLinksAt(rows(["가 /tmp/한.txt", false]), 0);
    expect(l?.found.path).toBe("/tmp/한.txt");
    expect(l?.start).toEqual({ x: 3, y: 0 });
    expect(l?.end).toEqual({ x: 13, y: 0 });
  });

  it("a row with no path gives nothing", () => {
    expect(fileLinksAt(rows(["nothing here", false]), 0)).toEqual([]);
    expect(fileLinksAt(rows(), 0)).toEqual([]);
  });
});

const click = (o: Partial<{ metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean }> = {}) => ({ metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...o }) as MouseEvent;

describe("file links: the click", () => {
  afterEach(() => vi.useRealTimers());
  const place = { pty: 7, cwd: "/work" };

  it("opens only with the modifier and only a path the shell said is there, while that answer stands", () => {
    vi.useFakeTimers();
    const open = vi.fn(async () => "open" as const);
    const key = keyOf(place, "src/a.ts");
    // no answer yet: nothing
    expect(activateFileLink(click({ metaKey: true }), key, place, "src/a.ts", open, true)).toBe(false);
    keep(key, "open");
    // no modifier, the wrong one, or another one held too: nothing
    expect(activateFileLink(click(), key, place, "src/a.ts", open, true)).toBe(false);
    expect(activateFileLink(click({ ctrlKey: true }), key, place, "src/a.ts", open, true)).toBe(false);
    expect(activateFileLink(click({ metaKey: true, shiftKey: true }), key, place, "src/a.ts", open, true)).toBe(false);
    expect(open).not.toHaveBeenCalled();
    expect(activateFileLink(click({ metaKey: true }), key, place, "src/a.ts", open, true)).toBe(true);
    expect(activateFileLink(click({ ctrlKey: true }), key, place, "src/a.ts", open, false)).toBe(true);
    expect(open).toHaveBeenCalledWith(7, "src/a.ts", "/work");
    // the answer is old: nothing until it is asked again
    vi.advanceTimersByTime(FILE_PROBE_KEEP_MS);
    expect(activateFileLink(click({ metaKey: true }), key, place, "src/a.ts", open, true)).toBe(false);
    expect(open).toHaveBeenCalledTimes(2);
  });

  it("a path the shell said is no link is never opened", () => {
    const open = vi.fn(async () => "open" as const);
    const key = keyOf(place, "gone.txt");
    keep(key, null);
    expect(activateFileLink(click({ metaKey: true }), key, place, "gone.txt", open, true)).toBe(false);
    expect(open).not.toHaveBeenCalled();
  });

  it("the hint says what a click does and names the line", () => {
    expect(fileLinkHint("open", {}, true)).toBe("⌘+click to open");
    expect(fileLinkHint("folder", { line: 3 }, false)).toBe("Ctrl+click to show in the file manager · line 3");
    expect(fileLinkHint("reveal", { line: 3, col: 9 }, true)).toBe("⌘+click to show in the file manager (it could run, so it is not opened) · line 3, column 9");
  });
});
