import { describe, expect, it } from "vitest";
import { askAtBoot, byFolder, chosen, firstTicks, parseAsk, parseLastEnd, pickKey, pickRows, rowKind, type LastEnd, type RestoreAsk } from "./lastEnd";
import type { SavedSession } from "./resume";

const T = 1_800_000_000_000;
const C1 = "11111111-2222-4333-8444-555555555555";

// a TERMINALS row of a chat-capable agent is saved opened as its terminal (sessions.ts startTerminal)
const row = (over: Partial<SavedSession> & Pick<SavedSession, "id" | "agent">): SavedSession => ({ cwd: "/w/web", startedAt: T, view: "terminal", open: "terminal", running: true, ...over });

const saved: SavedSession[] = [
  row({ id: "s1", agent: "claude", agentSession: C1, title: "Fix login" }),
  row({ id: "s2", agent: "shell", cwd: "/w/api" }),
  row({ id: "s3", agent: "shell", cwd: "/w/web/", fgCli: "codex", fgSession: C1 }),
  row({ id: "s4", agent: "omh", cwd: "/w/api" }),
  row({ id: "s5", agent: "grok", running: false, exitCode: 0 }),
  // never asked about: a draft, an agent omher no longer offers, a chat-mode session
  row({ id: "s6", agent: "claude", draft: true, running: false, view: "chat" }),
  row({ id: "s7", agent: "kilo" as SavedSession["agent"], running: false, view: "chat" }),
  row({ id: "s8", agent: "pi", view: "chat", open: undefined }),
];

describe("how the last run ended", () => {
  it("reads only the shell's answer in shape; anything else is a clean end", () => {
    expect(parseLastEnd({ unclean: true, loop: false, from: "0.4.1", launch: T })).toEqual({ unclean: true, loop: false, from: "0.4.1", launch: T });
    expect(parseLastEnd({ unclean: false, loop: true, from: "0.4.1", launch: T })).toEqual({ unclean: false, loop: false, from: null, launch: T });
    expect(parseLastEnd({ unclean: true, loop: true, from: "<img>", launch: T })?.from).toBeNull();
    for (const bad of [null, undefined, "x", {}, { unclean: "yes", loop: false, launch: T }, { unclean: true, loop: false, launch: Number.NaN }]) expect(parseLastEnd(bad)).toBeNull();
  });

  it("asks once per run after an unclean end, again at the next start while it waits, never after a clean one", () => {
    const crash: LastEnd = { unclean: true, loop: false, from: null, launch: T };
    const asked = askAtBoot(crash, null)!;
    expect(asked).toEqual({ v: 1, launch: T, pending: true, loop: false, from: null });
    // a reload of the same run after the answer: no question
    expect(askAtBoot(crash, { ...asked, pending: false })).toBeNull();
    // left for later, then a clean start: the same question
    expect(askAtBoot({ unclean: false, loop: false, from: null, launch: T + 1 }, asked)).toBe(asked);
    // a clean start with nothing waiting
    expect(askAtBoot({ unclean: false, loop: false, from: null, launch: T + 1 }, { ...asked, pending: false })).toBeNull();
    expect(askAtBoot(null, null)).toBeNull();
    // a new unclean end replaces an older answered one, with the loop and the update it names
    expect(askAtBoot({ unclean: true, loop: true, from: "0.4.0", launch: T + 2 }, { ...asked, pending: false })).toMatchObject({ launch: T + 2, loop: true, from: "0.4.0", pending: true });
  });

  it("the stored question parses back and keeps only session ids", () => {
    const a: RestoreAsk = { v: 1, launch: T, pending: true, loop: true, from: "0.4.1", ids: ["s1", "s3"] };
    expect(parseAsk(JSON.stringify(a))).toEqual(a);
    expect(parseAsk(JSON.stringify({ ...a, ids: ["s1", "../x", 3] }))?.ids).toEqual(["s1"]);
    for (const bad of ["", "{", "null", JSON.stringify({ ...a, v: 2 }), JSON.stringify({ ...a, pending: "yes" })]) expect(parseAsk(bad)).toBeNull();
  });
});

describe("the rows the question lists", () => {
  it("lists TERMINALS rows only, each with what restore would do with it", () => {
    const rows = pickRows(saved, null);
    expect(rows.map((r) => [r.id, r.kind, r.program])).toEqual([
      ["s1", "resume", "claude"],
      ["s2", "paused", "shell"],
      ["s3", "resume", "codex"],
      ["s4", "again", "omh"],
      ["s5", "ended", "grok"],
    ]);
    expect(rows[0].title).toBe("Fix login");
    expect(rows[2]).toMatchObject({ fg: "codex", agent: "shell" });
    // a question left for later is about its own rows only
    expect(pickRows(saved, null, ["s2", "s9"]).map((r) => r.id)).toEqual(["s2"]);
  });

  it("names a row's return as restore makes it", () => {
    // a Claude Code row that never learned its conversation comes back paused, as restore brings it back
    expect(rowKind(row({ id: "s1", agent: "claude" }), null)).toBe("paused");
    expect(rowKind(row({ id: "s1", agent: "shell", fgCli: "claude" }), null)).toBe("paused");
    expect(rowKind(row({ id: "s1", agent: "shell", fgCli: "omh" }), null)).toBe("again");
    expect(rowKind(row({ id: "s1", agent: "grok" }), null)).toBe("paused");
    expect(rowKind(row({ id: "s1", agent: "codex", agentSession: C1, running: false }), null)).toBe("ended");
  });

  it("groups by folder, the same folder spelled two ways once", () => {
    expect(byFolder(pickRows(saved, null)).map((g) => [g.cwd, g.rows.map((r) => r.id)])).toEqual([
      ["/w/web", ["s1", "s3", "s5"]],
      ["/w/api", ["s2", "s4"]],
    ]);
  });

  it("ticks every row, or none after a crash loop", () => {
    const rows = pickRows(saved, null);
    expect([...firstTicks(rows, false)]).toEqual(["s1", "s2", "s3", "s4", "s5"]);
    expect(firstTicks(rows, true).size).toBe(0);
  });

  it("an answer restores the rows it keeps and every session it did not ask about", () => {
    const rows = pickRows(saved, null);
    expect(chosen(saved, rows, new Set(["s3"])).map((s) => s.id)).toEqual(["s3", "s6", "s7", "s8"]);
    // Start fresh
    expect(chosen(saved, rows, new Set()).map((s) => s.id)).toEqual(["s6", "s7", "s8"]);
  });
});

describe("the keyboard on the list", () => {
  const rows = pickRows(saved, null);
  const all = firstTicks(rows, false);
  it("arrows move within the rows, Space ticks, Enter restores, Esc leaves it for later", () => {
    expect(pickKey("ArrowDown", 0, all, rows)?.focus).toBe(1);
    expect(pickKey("ArrowUp", 0, all, rows)?.focus).toBe(0);
    expect(pickKey("End", 0, all, rows)?.focus).toBe(4);
    expect(pickKey("ArrowDown", 4, all, rows)?.focus).toBe(4);
    expect(pickKey("Home", 3, all, rows)?.focus).toBe(0);
    const off = pickKey(" ", 1, all, rows)!;
    expect(off.ticked.has("s2")).toBe(false);
    expect(pickKey(" ", 1, off.ticked, rows)!.ticked.has("s2")).toBe(true);
    expect(all.size).toBe(5);
    expect(pickKey("Enter", 0, all, rows)?.act).toBe("selected");
    expect(pickKey("Escape", 0, all, rows)?.act).toBe("later");
    expect(pickKey("a", 0, all, rows)).toBeNull();
  });
});
