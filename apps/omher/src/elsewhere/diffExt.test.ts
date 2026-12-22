import { beforeEach, describe, expect, it } from "vitest";
import { appendTextToDraft, clearDrafts, getDraft, MAX_LEN, setDraft } from "../app/drafts";
import {
  buildSplitRows,
  clearViewedForTests,
  diffLangForPath,
  isFileViewed,
  isTestPath,
  pruneStaleViewed,
  toggleFileViewed,
} from "./diffExt";

describe("diffExt helpers", () => {
  beforeEach(() => {
    clearViewedForTests();
    clearDrafts();
  });

  it("identifies test file paths cleanly for the Hide tests filter", () => {
    expect(isTestPath("src/app.test.ts")).toBe(true);
    expect(isTestPath("e2e/mobile-diff-pr.spec.ts")).toBe(true);
    expect(isTestPath("bridge/tests/test_git_pr.py")).toBe(true);
    expect(isTestPath("pkg/handler_test.go")).toBe(true);
    expect(isTestPath("src/elsewhere/PanelTabs.tsx")).toBe(false);
    expect(isTestPath("src/app/contest.ts")).toBe(false);
  });

  it("builds side-by-side split rows pairing deletions with additions", () => {
    const patch = [
      "diff --git a/src/a.ts b/src/a.ts",
      "--- a/src/a.ts",
      "+++ b/src/a.ts",
      "@@ -1,3 +1,4 @@",
      " const x = 1;",
      "-const y = 2;",
      "+const y = 3;",
      "+const z = 4;",
      " export { x, y };",
    ].join("\n");
    const rows = buildSplitRows(patch);
    expect(rows[0]?.kind).toBe("hunk");
    expect(rows[1]?.left?.text).toBe("const x = 1;");
    expect(rows[1]?.right?.text).toBe("const x = 1;");
    expect(rows[2]?.left?.sign).toBe("-");
    expect(rows[2]?.right?.sign).toBe("+");
    expect(rows[3]?.left).toBeUndefined();
    expect(rows[3]?.right?.text).toBe("const z = 4;");
  });

  it("tracks Mark as Viewed per file and auto-clears when content_digest changes", () => {
    const scope = "bot:kami:/repo:working";
    expect(isFileViewed(scope, "src/a.ts", "dig1")).toBe(false);
    expect(toggleFileViewed(scope, "src/a.ts", "")).toBe(false);
    toggleFileViewed(scope, "src/a.ts", "dig1");
    expect(isFileViewed(scope, "src/a.ts", "dig1")).toBe(true);
    // Digest changes -> automatically treated as unviewed and pruned
    expect(isFileViewed(scope, "src/a.ts", "dig2")).toBe(false);
    pruneStaleViewed(scope, [{ path: "src/a.ts", content_digest: "dig2" }]);
    expect(isFileViewed(scope, "src/a.ts", "dig1")).toBe(false);
  });

  it("maps file extensions to refractor languages", () => {
    expect(diffLangForPath("src/elsewhere/PanelTabs.tsx")).toBe("tsx");
    expect(diffLangForPath("bridge/omher_bridge.py")).toBe("python");
    expect(diffLangForPath("README")).toBeNull();
  });

  it("preserves indentation, significant suffixes and partial matches", () => {
    setDraft("term:s1", "  exact 1\n    \n");
    appendTextToDraft("term:s1", "exact");
    expect(getDraft("term:s1")).toBe("  exact 1\n    \n\nexact");
  });

  it("refuses partial review drafts and leaves the original unchanged", () => {
    const prefix = "A".repeat(MAX_LEN - 5);
    setDraft("term:s1", prefix);
    expect(appendTextToDraft("term:s1", "review")).toBeNull();
    expect(getDraft("term:s1")).toBe(prefix);
    expect(appendTextToDraft("term:s1", "123")).toBe(prefix + "\n\n123");
  });

  it("appends review/CI snippets to composer draft without duplicating or sending", () => {
    appendTextToDraft("term:s1", "Review comment line 1");
    expect(getDraft("term:s1")).toBe("Review comment line 1");
    appendTextToDraft("term:s1", "Review comment line 1");
    expect(getDraft("term:s1")).toBe("Review comment line 1");
    appendTextToDraft("term:s1", "CI failure log");
    expect(getDraft("term:s1")).toBe("Review comment line 1\n\nCI failure log");
  });
});
