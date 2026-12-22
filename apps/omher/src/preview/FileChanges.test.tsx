import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WorktreeDiff } from "../lib/protocol";
import { enclosingTree, FilePatch, loadFileChanges } from "./FileChanges";

const { trees, diff } = vi.hoisted(() => ({ trees: vi.fn(), diff: vi.fn() }));
vi.mock("../elsewhere/trees", () => ({ loadTrees: trees }));
vi.mock("../state/store", () => ({ getStore: () => ({ actions: { panelDiff: diff } }) }));

const root = "/repo/docs";
const relative = "en/my report.md";
const sample: WorktreeDiff = {
  path: root, branch: "main", repo: "docs", scope: "uncommitted",
  files: [{ path: relative, add: 2, del: 1 }, { path: "other/my report.md", add: 1, del: 0 }],
  patch: [
    "diff --git a/en/my report.md b/en/my report.md", "--- a/en/my report.md\t", "+++ b/en/my report.md\t",
    "@@ -1 +1 @@", "-before", "+after", "@@ -4,0 +5 @@", "+more",
    "diff --git a/other/my report.md b/other/my report.md", "@@ -0,0 +1 @@ unrelated", "+private",
  ].join("\n"),
  truncated: false,
};

describe("File Changes", () => {
  beforeEach(() => {
    trees.mockReset().mockResolvedValue({ worktrees: [{ path: root }, { path: "/repo" }] });
    diff.mockReset().mockResolvedValue(sample);
  });

  it("reads only the same bot's closest enclosing worktree", async () => {
    expect(await loadFileChanges("kami", root + "/" + relative)).toEqual({ relative, diff: sample });
    expect(trees).toHaveBeenCalledWith("kami", false);
    expect(diff).toHaveBeenCalledExactlyOnceWith("kami", root);
  });

  it("does not query a fallback worktree outside the known paths", async () => {
    for (const path of ["/repo2/x", "/repo/docs/../x", "relative.md", "~/repo/x"]) {
      expect(await loadFileChanges("kami", path)).toBeNull();
    }
    expect(diff).not.toHaveBeenCalled();
  });

  it("maps Windows separators to Git while preserving the original root", () => {
    expect(enclosingTree("C:\\repo\\notes\\a.md", [{ path: "C:\\repo\\" }])).toEqual({ root: "C:\\repo\\", relative: "notes/a.md" });
  });

  it("rejects responses from another worktree", async () => {
    diff.mockResolvedValue({ ...sample, path: "/repo" });
    await expect(loadFileChanges("kami", root + "/" + relative)).rejects.toThrow("Unexpected diff target");
  });

  const html = (props: Partial<WorktreeDiff>, name = relative) =>
    renderToStaticMarkup(<FilePatch diff={{ ...sample, ...props }} relative={name} />);

  it("shows only this file's hunks and counts with the correct scope", () => {
    const result = html({ scope: "last commit" });
    for (const text of ["Last commit", "+2", "−1", "-before", "+after", "+more"]) expect(result).toContain(text);
    expect(result).not.toMatch(/unrelated|private|other\//);
  });

  it("distinguishes no changes, binary changes, untracked directories and cut patches", () => {
    expect(html({}, "missing.md")).toContain("Nothing changed.");
    expect(html({ patch: "" })).toContain("This change has no text diff.");
    expect(html({ files: [{ path: "en/", add: 0, del: 0, untracked: true }] })).toContain("not tracked yet");
    const truncated = html({ patch: "", truncated: true });
    expect(truncated).toContain("Long diff");
    expect(truncated).not.toContain("Nothing changed.");
  });
});
