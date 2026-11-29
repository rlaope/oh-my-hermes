import { describe, expect, it } from "vitest";
import { pastRunning } from "./pastRunning";
import type { SessionRec } from "./agents";

const C = "aaaaaaaa-1111-4222-8333-444444444444";
const rec = (over: Partial<SessionRec> & Pick<SessionRec, "id" | "agent">): SessionRec => ({ cwd: "/w", startedAt: 0, view: "terminal", open: "terminal", status: "running", ...over });

describe("a past conversation open now", () => {
  it("is here when a running TERMINALS row of its agent holds it, or a Shell row with that CLI in front", () => {
    const own = [rec({ id: "s1", agent: "claude", agentSession: C, title: "Mine" })];
    expect(pastRunning({ agent: "claude", id: C }, own, null)).toEqual({ where: "here", id: "s1", name: "Mine" });
    const shell = [rec({ id: "s2", agent: "shell", fgAgent: "claude", fgSession: C })];
    expect(pastRunning({ agent: "claude", id: C }, shell, null)).toMatchObject({ where: "here", id: "s2" });
    // a Codex conversation too
    expect(pastRunning({ agent: "codex", id: C }, [rec({ id: "s3", agent: "codex", agentSession: C })], null)).toMatchObject({ where: "here", id: "s3" });
  });

  it("is not here once the row ended, nor for another agent's row on the same id", () => {
    expect(pastRunning({ agent: "claude", id: C }, [rec({ id: "s1", agent: "claude", agentSession: C, status: "exited" })], null)).toBeNull();
    expect(pastRunning({ agent: "claude", id: C }, [rec({ id: "s1", agent: "codex", agentSession: C })], null)).toBeNull();
  });

  it("is elsewhere only when Claude Code's own list held it; a Codex one is never said to be", () => {
    expect(pastRunning({ agent: "claude", id: C, running: true }, [], null)).toEqual({ where: "elsewhere" });
    expect(pastRunning({ agent: "codex", id: C, running: true }, [], null)).toBeNull();
    expect(pastRunning({ agent: "claude", id: C }, [], null)).toBeNull();
    // omher's own row wins over the list (its own Claude Code is in that list too)
    expect(pastRunning({ agent: "claude", id: C, running: true }, [rec({ id: "s1", agent: "claude", agentSession: C })], null)).toMatchObject({ where: "here" });
  });
});
