// Rule 70: which rows offer "Continue on another computer…", what Move waits for, and what a moved row keeps.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { asRefusal, busyState, canMove, isConvId, isMoveFolder, parseMoved, REFUSAL_WORDS, refusalText, sizeText } from "./convMove";
import { termMenuItems } from "./SessionsSection";
import { parseResume, RESUME_VERSION } from "../app/resume";

const ID = "0c649483-6cfb-4dc5-8299-a8c1a9ef4be0";
const row = { agent: "claude", open: "terminal" as const, agentSession: ID, status: "running" as const };
const on = { moveConv: true, remoteTerms: true, places: 1, remoteOnly: false };
const src = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8").replace(/\r\n/g, "\n");

describe("Continue on another computer (rule 70)", () => {
  it("is offered for a Claude Code terminal row with its conversation id, with both switches on and a computer to go to", () => {
    expect(canMove(row, on)).toBe(true);
    // only while its program runs: the shell ties the move to that running terminal
    expect(canMove({ ...row, status: "exited" }, on)).toBe(false);
    expect(canMove({ ...row, status: "starting" }, on)).toBe(false);
    // the switch, rule 68's switch, no connected computer, remote-only mode
    expect(canMove(row, { ...on, moveConv: false })).toBe(false);
    expect(canMove(row, { ...on, remoteTerms: false })).toBe(false);
    expect(canMove(row, { ...on, places: 0 })).toBe(false);
    expect(canMove(row, { ...on, remoteOnly: true })).toBe(false);
    // not Codex, a shell, a chat, a row with no id yet, or a row already on another computer
    expect(canMove({ ...row, agent: "codex" }, on)).toBe(false);
    expect(canMove({ ...row, agent: "shell" }, on)).toBe(false);
    expect(canMove({ ...row, open: undefined }, on)).toBe(false);
    expect(canMove({ ...row, agentSession: undefined }, on)).toBe(false);
    expect(canMove({ ...row, agentSession: ID.toUpperCase() }, on)).toBe(false);
    expect(canMove({ ...row, on: "mini" } as never, on)).toBe(false);
    expect(canMove({ ...row, status: "draft" }, on)).toBe(false);
  });

  it("puts the item in the row menu only when it is offered", () => {
    expect(termMenuItems({ agent: "claude", cwd: "/w", linkId: "abcd2345wx" }, false, true)).toEqual(["rename", "reveal", "terminal", "link", "move", "here", "close"]);
    expect(termMenuItems({ agent: "claude", cwd: "/w", linkId: "abcd2345wx" }, false)).toEqual(["rename", "reveal", "terminal", "link", "here", "close"]);
  });

  it("refuses Move while Claude Code works or waits for an answer, not at a prompt at rest", () => {
    expect(busyState({ state: "working", by: "list" })).toBe("working");
    expect(busyState({ state: "waiting", wait: "permission", by: "list" })).toBe("waiting");
    expect(busyState({ state: "waiting", wait: "question", by: "transcript" })).toBe("waiting");
    expect(busyState({ state: "waiting", by: "list" })).toBe(null);
    for (const s of ["done", "idle", "limited", "signedOut", "error"] as const) expect(busyState({ state: s, by: "list" })).toBe(null);
    expect(busyState(undefined)).toBe(null);
  });

  it("takes only a lowercase id and a folder the shell would take", () => {
    expect(isConvId(ID)).toBe(true);
    expect(isConvId(ID.toUpperCase())).toBe(false);
    expect(isConvId("x'; reboot")).toBe(false);
    for (const ok of ["/Users/demo/web-app", "/home/demo/my project", "/srv/a'b"]) expect(isMoveFolder(ok), ok).toBe(true);
    for (const bad of ["", "/", "rel/x", "/a!b", "C:\\Users\\demo", "/a/", "/a//b", "/a/../b", "/a/./b", "/a\nb", "/a\\b", `/${"a".repeat(1024)}`]) expect(isMoveFolder(bad), bad).toBe(false);
    expect(parseMoved({ conv: ID, cwd: "/Users/demo/web-app" })).toEqual({ conv: ID, cwd: "/Users/demo/web-app" });
    expect(parseMoved({ conv: ID, cwd: "relative" })).toBeUndefined();
    expect(parseMoved({ conv: "nope", cwd: "/w" })).toBeUndefined();
    expect(parseMoved("x")).toBeUndefined();
  });

  it("keeps a moved row's conversation across a restart, and drops one that is not", () => {
    const base = { id: "s3", agent: "@ssh", cwd: "/Users/demo", startedAt: 1, view: "terminal", open: "terminal", on: "mini", onLabel: "Mac mini", linkId: "abcd2345wx", running: true };
    const saved = (s: object) => parseResume(JSON.stringify({ v: RESUME_VERSION, at: 1, bot: null, view: "chat", session: null, drafts: {}, sessions: [s] }))?.sessions[0];
    expect(saved({ ...base, moved: { conv: ID, cwd: "/Users/demo/web-app" } })?.moved).toEqual({ conv: ID, cwd: "/Users/demo/web-app" });
    expect(saved({ ...base, moved: { conv: ID, cwd: "C:\\x" } })?.moved).toBeUndefined();
    expect(saved(base)?.on).toBe("mini");
    expect(saved(base)?.moved).toBeUndefined();
  });

  it("shows sizes as a person reads them", () => {
    expect(sizeText(512)).toBe("512 B");
    expect(sizeText(48 * 1024)).toBe("48 KB");
    expect(sizeText(1536)).toBe("1.5 KB");
    expect(sizeText(3.25 * 1024 * 1024)).toBe("3.3 MB");
    expect(sizeText(512 * 1024 * 1024)).toBe("512 MB");
  });

  it("moves only from the dialog's own button, and stops the row through the shell before the copy", () => {
    const ss = src("./sessions.ts");
    // Move asks the row's state again, holds one move at a time, and hands the shell the row's terminal to stop
    expect(ss).toContain("const busy = busyState(agentStateOf(id));");
    expect(ss).toContain('if (moving) return early("cmove.oneAtATime");');
    // none starts while omher quits or restarts to update (rules 36 and 69), and a row being moved is not kept
    expect(ss).toContain('if (sessionEnding()) return early("cmove.ending");');
    expect(ss).toContain('if (!t || t.hostId === null || t.closed || t.held || r.status !== "running" || r.moving || !isLinkId(r.linkId)) continue;');
    // only the computer, the conversation and the row's running terminal go: the shell ties them (no account)
    expect(ss).toContain("sent = await host.moveSend(on, r.agentSession, pty);");
    expect(ss).toContain('if (pty === null) return early("cmove.notRunning");');
    // while it moves, nothing starts here (review M1); its program's end says nothing of its own
    expect(ss).toContain("    // its conversation is moving to another computer (rule 70): nothing starts here until the move has ended\n    if (rec(id)?.moving) return;");
    expect(ss).toContain("if (rec(id)?.moving) return; // a move runs (rule 70)");
    expect(ss).toContain("if (!rec(id)?.resumeFailed || rec(id)?.moving) return;");
    expect(ss).toContain("        if (rec(id)?.moving) return;\n");
    // a refusal before the stop leaves the row running; one after ends it, worded by whether the copy may be there
    expect(ss).toContain("if (!no.stopped) {");
    // a program that ended by itself while it moved, then a refusal before the stop: the row is ended (review N-b)
    expect(ss).toContain("const ended = !!terms.get(id)?.closed;");
    expect(ss).toContain('patchRec(id, { moving: undefined, ...(ended ? { status: "exited" as const, exitCode: null } : {}) });');
    // Undo of a row closed while its move ran: not moving once that move has ended (review X1)
    expect(ss).toContain("const back = g.data.rec.moving && movingId !== g.id ? { ...g.data.rec, moving: undefined } : g.data.rec;");
    expect(ss).toContain('error: tr(no.maybeThere ? "cmove.maybeThereHere" : "cmove.failedHere", { computer: label, why })');
    // the row there first; when it cannot be made, the row here stays (review N7)
    expect(ss).toContain("const there = startRemote(on, label, { conv: r.agentSession, cwd: sent.cwd }, title);");
    expect(ss.indexOf("const there = startRemote(")).toBeLessThan(ss.indexOf("      disposeTerm(id);\n      close(id);\n      return null;"));
    const dialog = src("./MoveConv.tsx");
    expect(dialog).toContain("const out = await getSessions().moveTo(rec.id, on, label);");
    expect(dialog).toContain("disabled={step.kind === \"moving\" || !!busy}");
    // one card at a time while a move runs, and a move closes only its own card (review M5)
    expect(dialog).toContain("if (getSessions().isMoving()) return;");
    expect(dialog).toContain("if (asking?.rec.id !== rec.id) return;");
  });

  it("words every code the shell sends, and keeps the shell's line for one it does not know", () => {
    const shell = src("../../src-tauri/src/conv_move.rs") + src("../../src-tauri/src/lib.rs");
    const codes = new Set([...shell.matchAll(/Refusal::new\("([a-z_]+)"/g)].map((m) => m[1]!));
    codes.delete("other");
    expect(codes.size).toBeGreaterThan(30);
    for (const c of codes) expect(Object.keys(REFUSAL_WORDS), c).toContain(c);
    expect(refusalText(asRefusal({ code: "not_same_folder", folder: "/w/app", why: "x", stopped: false, maybeThere: false }))).toBe(
      "The folder /w/app is not there at that same path. Clone or move the project to that path there first.",
    );
    expect(refusalText(asRefusal({ code: "older", here: "2.1.332", there: "2.1.40", why: "x", stopped: false, maybeThere: false }))).toBe(
      "Claude Code there is 2.1.40, older than the 2.1.332 that wrote this conversation. Update it there first.",
    );
    expect(refusalText(asRefusal({ code: "something_new", why: "a line from a newer shell", stopped: true, maybeThere: false }))).toBe("a line from a newer shell");
    // a code whose value did not come is worded without it: no empty slot (review N-c)
    for (const code of ["not_same_folder", "ssh", "older", "too_big", "bang", "not_posix", "odd_name"]) {
      const text = refusalText(asRefusal({ code, why: "x", stopped: false, maybeThere: false }));
      expect(text, code).not.toMatch(/: ?$|\{|\}|  |\( ?\)/);
      expect(text, code).toMatch(/[.)]$/);
    }
    // anything else thrown: `other`, nothing stopped
    expect(asRefusal(new Error("boom"))).toEqual({ code: "other", why: "boom", stopped: false, maybeThere: false });
    expect(asRefusal({ code: "ssh", why: "x", stopped: true, maybeThere: true, line: "denied" })).toMatchObject({ stopped: true, maybeThere: true, line: "denied" });
  });
});
