import { describe, expect, it } from "vitest";
import type { RunOrigin } from "../lib/runs";
import { pickRun } from "./pick";

const run = (id: string, origin?: RunOrigin) => ({ id, origin });
const thread = (session: string, lineage?: string[]): RunOrigin => ({ session, kind: "thread", title: session, lineage });
const got = (r: ReturnType<typeof pickRun>) => [r.run?.id ?? null, r.matches.map((m) => m.id)];

describe("pickRun", () => {
  it("opens the linked conversation's run of a name, not the first listed", () => {
    const named = [run("dag:s2/build", thread("s2")), run("dag:s1/build", thread("s1"))];
    const older = named.map((r) => run(r.id)); // a bridge that names no origins: the id's own session says it
    for (const every of [named, older]) {
      expect(got(pickRun(every, "build", "s1"))).toEqual(["dag:s1/build", []]);
      expect(got(pickRun(every, "build", "s2"))).toEqual(["dag:s2/build", []]);
    }
    expect(got(pickRun(older, "build", null, "s1"))).toEqual(["dag:s1/build", []]);
  });

  it("matches a full id exactly, a CLI agent's too, and never by its name", () => {
    const every = [run("dag:s2/build", thread("s2")), run("claude:abc"), run("omo:s9/build")];
    expect(got(pickRun(every, "dag:s2/build", "s1"))).toEqual(["dag:s2/build", []]);
    expect(got(pickRun(every, "claude:abc", "s1"))).toEqual(["claude:abc", []]);
    expect(got(pickRun(every, "dag:s1/build", "s1"))).toEqual([null, []]);
    expect(got(pickRun([run("omo:s9/build")], "build", "s1"))).toEqual([null, []]);
  });

  it("follows a compressed thread and the main chat, and asks when either holds two of a name", () => {
    const ids = ["s0", "s1"];
    const every = [run("dag:s2/build", thread("s2")), run("dag:s0/build", thread("s0", ids)), run("dag:m1/build", { session: "m1", kind: "main" })];
    expect(got(pickRun(every, "build", "s1"))).toEqual(["dag:s0/build", []]);
    expect(got(pickRun(every, "build", null))).toEqual(["dag:m1/build", []]);
    const twice = [...every, run("dag:s1/build", thread("s1", ids))];
    expect(got(pickRun(twice, "build", "s1"))).toEqual([null, ["dag:s0/build", "dag:s1/build"]]);
  });

  it("offers another conversation's run of the name, never opens it, until the linked one is listed", () => {
    const other = run("dag:s2/build", thread("s2"));
    expect(got(pickRun([other], "build", "s1"))).toEqual([null, ["dag:s2/build"]]);
    expect(got(pickRun([other, run("dag:s1/build", thread("s1"))], "build", "s1"))).toEqual(["dag:s1/build", []]);
    expect(got(pickRun([other], "deploy", "s1"))).toEqual([null, []]);
  });

  it("with no origins at all, never opens another session's run for a thread's link, even the only one of its name", () => {
    const older = [run("dag:s2/build"), run("dag:s2/test"), run("dag:s3/test")];
    expect(got(pickRun(older, "build", "s1"))).toEqual([null, ["dag:s2/build"]]);
    expect(got(pickRun(older, "test", "s1"))).toEqual([null, ["dag:s2/test", "dag:s3/test"]]);
    expect(got(pickRun(older, "build", "s2"))).toEqual(["dag:s2/build", []]);
    expect(got(pickRun(older, "dag:s2/build", "s1"))).toEqual(["dag:s2/build", []]);
  });

  it("with no origins at all, opens the main chat's only run of a name until a run shows the main chat's saved session", () => {
    const older = [run("dag:s2/build"), run("dag:s2/test"), run("dag:s3/test")];
    for (const main of [undefined, null, "runtime-1"]) {
      expect(got(pickRun(older, "build", null, main))).toEqual(["dag:s2/build", []]);
      expect(got(pickRun(older, "test", null, main))).toEqual([null, ["dag:s2/test", "dag:s3/test"]]);
    }
    const shown = [...older, run("dag:m1/lint")];
    expect(got(pickRun(shown, "lint", null, "m1"))).toEqual(["dag:m1/lint", []]);
    expect(got(pickRun(shown, "build", null, "m1"))).toEqual([null, ["dag:s2/build"]]);
  });
});
