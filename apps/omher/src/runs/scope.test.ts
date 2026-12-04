import { describe, expect, it } from "vitest";
import type { RunOrigin } from "../lib/runs";
import { scopeRuns } from "./RunsTab";

// A thread Hermes compressed is two sessions: the runs started before (th-old) and after (th-new) both came from it,
// and the app may hold either id for the open thread.
const run = (id: string, origin?: RunOrigin) => ({ id, origin });
const runs = [
  run("before", { session: "th-old", kind: "thread", title: "Fix the login page", lineage: ["th-old", "th-new"] }),
  run("after", { session: "th-new", kind: "thread", title: "Fix the login page", lineage: ["th-old", "th-new"] }),
  run("other-thread", { session: "th-x", kind: "thread", title: "Another" }),
  run("main", { session: "m-new", kind: "main", lineage: ["m-old", "m-new"] }),
  run("unknown"),
];

describe("scopeRuns", () => {
  it("keeps both sides of a compressed thread under This chat, whichever id the app holds", () => {
    expect(scopeRuns(runs, "here", "th-old").map((r) => r.id)).toEqual(["before", "after"]);
    expect(scopeRuns(runs, "here", "th-new").map((r) => r.id)).toEqual(["before", "after"]);
  });

  it("keeps a thread with no compression to its own id, and the main chat's runs with no thread open", () => {
    expect(scopeRuns(runs, "here", "th-x").map((r) => r.id)).toEqual(["other-thread"]);
    expect(scopeRuns(runs, "here", null).map((r) => r.id)).toEqual(["main"]);
    expect(scopeRuns(runs, "all", "th-old")).toHaveLength(5);
  });
});
