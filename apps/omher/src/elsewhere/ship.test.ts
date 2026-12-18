import { describe, expect, it } from "vitest";
import type { ShipState, WorktreeDiff } from "../lib/protocol";
import type { ThreadRow } from "../threads/types";
import { aheadBehind, defaultMessage, prBody, prTitle, shipFiles, shipView } from "./ship";

const st = (o: Partial<ShipState> = {}): ShipState => ({
  branch: "fix/keepalive", commit: "3f2c1a9", upstream: null, ahead: null, behind: null, changed: 0,
  remote: "origin", default: "main", github: "acme/gateway", block: null, ...o,
});
const diff = (o: Partial<WorktreeDiff> = {}): WorktreeDiff => ({
  path: "/w/gw", branch: "fix/keepalive", repo: "gw", scope: "uncommitted", patch: "", truncated: false,
  files: [{ path: "a.py", add: 1, del: 1 }, { path: "notes/재시도.md", add: 0, del: 0, untracked: true }], ...o,
});
const thread = (title: string, cwd: string, last: number): ThreadRow =>
  ({ thread: title, title, cwd, started_at: last, last, running: false, needs: false, message_count: 1 });

describe("ship row state (rule 93)", () => {
  it("takes every uncommitted file, none from a last-commit view", () => {
    expect(shipFiles(diff())).toEqual(["a.py", "notes/재시도.md"]);
    expect(shipFiles(diff({ scope: "last commit" }))).toEqual([]);
    expect(shipFiles(null)).toEqual([]);
  });

  it("Commit needs changes, a picked file and a message; Push waits until nothing is left to commit", () => {
    const files = shipFiles(diff());
    const all = new Set(files);
    expect(shipView(st(), files, all, "Fix keepalive", false)).toMatchObject({ commit: true, push: false, pr: false });
    expect(shipView(st(), files, all, "   ", false).commit).toBe(false);
    expect(shipView(st(), files, new Set(), "m", false).commit).toBe(false);
    expect(shipView(st(), files, all, "x".repeat(5001), false).commit).toBe(false);
  });

  it("Push for a new or ahead branch; Open PR once pushed and in step, only on github.com with a title", () => {
    expect(shipView(st(), [], new Set(), "", false)).toMatchObject({ push: true, pr: false });
    expect(shipView(st({ changed: 1 }), [], new Set(), "", false)).toMatchObject({ push: false, pr: false });
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 2, behind: 0 }), [], new Set(), "", false)).toMatchObject({ push: true, pr: false });
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 0, behind: 0 }), [], new Set(), "Fix keepalive", false)).toMatchObject({ push: false, pr: true });
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 0, behind: 0 }), [], new Set(), "", false).pr).toBe(false);
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 0, behind: 0 }), [], new Set(), "\nbody only", false).pr).toBe(false);
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 0, behind: 0, github: null }), [], new Set(), "Fix keepalive", false).pr).toBe(false);
    expect(shipView(st({ upstream: "origin/fix/keepalive", ahead: 0, behind: 0, default: null }), [], new Set(), "Fix keepalive", false).pr).toBe(false);
  });

  it("a refused branch offers neither Push nor Open PR and says why", () => {
    for (const block of ["protected", "default", "detached", "no_remote", "branch"] as const) {
      const v = shipView(st({ block, upstream: "origin/main", ahead: 0, behind: 0 }), [], new Set(), "", false);
      expect(v).toMatchObject({ push: false, pr: false, pushBlock: block });
    }
  });

  it("nothing while a press runs", () => {
    const files = shipFiles(diff());
    expect(shipView(st(), files, new Set(files), "m", true)).toMatchObject({ commit: false, push: false, pr: false });
  });

  it("prefills the message from the newest thread in that worktree, else the branch", () => {
    const threads = [thread("older work", "/w/gw", 1), thread("keepalive 재시도 고치기", "/w/gw/src", 5), thread("other", "/w/other", 9)];
    expect(defaultMessage(threads, "/w/gw", "fix/keepalive")).toBe("Keepalive 재시도 고치기");
    expect(defaultMessage([], "/w/gw", "fix/keepalive-retry_now")).toBe("Keepalive retry now");
    expect(defaultMessage(undefined, "C:\\w\\gw", null)).toBe("");
    expect(defaultMessage([thread("win", "C:\\w\\gw\\x", 1)], "C:\\w\\gw", null)).toBe("Win");
    expect(defaultMessage([thread("win slash", "c:/w/gw/sub", 2)], "C:\\w\\gw\\", null)).toBe("Win slash");
    expect(defaultMessage([thread("win back", "C:\\w\\gw\\sub", 3)], "c:/w/gw", null)).toBe("Win back");
    expect(defaultMessage([thread("look-alike", "/w/gw-2", 9)], "/w/gw", "b")).toBe("B");
  });

  it("title is the first line, body the rest; ahead/behind reads short", () => {
    expect(prTitle('Fix "x"\n\nbody\nmore')).toBe('Fix "x"');
    expect(prBody('Fix "x"\n\nbody\nmore')).toBe("body\nmore");
    expect(aheadBehind(st())).toBe("new");
    expect(aheadBehind(st({ upstream: "origin/x", ahead: 2, behind: 1 }))).toBe("↑2 ↓1");
    expect(aheadBehind(st({ upstream: "origin/x", ahead: 0, behind: 0 }))).toBe("");
  });
});
