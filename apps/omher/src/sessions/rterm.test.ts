// A TERMINALS row on another computer (BOUNDARY rule 68): the reconnect schedule, where a row may run, what comes
// back after a restart, and that nothing of a local row's extras applies to it.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { afterRemoteExit, FIRST_WAIT_MS, HEALTHY_MS, isOn, isRemote, isRemoteAgent, MAX_TRIES, MAX_WAIT_MS, NO_TMUX, retryWait, RTERM, SERVER, SSH_FAILED, validRemoteCwd } from "./rterm";
import { check, type Front, type Look } from "./termDeliver";
import { agentDef, isAgentId, termFallbackName, termMarkAgent } from "./agents";
import { termComesBack } from "./termConv";
import { termMenuItems } from "./SessionsSection";
import { parseResume, RESUME_VERSION } from "../app/resume";
import { readTermSettings } from "./term/settings";

const src = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8").replace(/\r\n/g, "\n");

describe("the reconnect schedule", () => {
  it("waits 1, 2, 4, 8, 16, 32, then 60 seconds", () => {
    expect([1, 2, 3, 4, 5, 6, 7, 8, 9].map(retryWait)).toEqual([1, 2, 4, 8, 16, 32, 60, 60, 60].map((s) => s * 1000));
    expect(retryWait(0)).toBe(FIRST_WAIT_MS);
    expect(retryWait(1000)).toBe(MAX_WAIT_MS);
  });

  it("tries a dropped link again, counting the failures in a row, and stops at the tenth", () => {
    let attempt = 0;
    const waits: number[] = [];
    for (;;) {
      const next = afterRemoteExit(SSH_FAILED, 500, attempt);
      if (next.kind !== "retry") {
        expect(next.kind).toBe("stopped");
        break;
      }
      attempt = next.attempt;
      waits.push(next.waitMs);
    }
    // nine waits, then the tenth failure stops: about 4.5 minutes in all, never a fast loop
    expect(waits).toEqual([1, 2, 4, 8, 16, 32, 60, 60, 60].map((s) => s * 1000));
    expect(attempt).toBe(MAX_TRIES - 1);
    expect(Math.min(...waits)).toBeGreaterThanOrEqual(1000);
  });

  it("starts the count over after a connection that lasted, and tries a signal like a drop", () => {
    expect(afterRemoteExit(SSH_FAILED, HEALTHY_MS, 9)).toEqual({ kind: "retry", attempt: 1, waitMs: 1000 });
    expect(afterRemoteExit(SSH_FAILED, HEALTHY_MS - 1, 9)).toEqual({ kind: "stopped" });
    expect(afterRemoteExit(null, 100, 0)).toEqual({ kind: "retry", attempt: 1, waitMs: 1000 });
    expect(afterRemoteExit(null, 100, 2)).toEqual({ kind: "retry", attempt: 3, waitMs: 4000 });
  });

  it("never tries again after tmux was missing, the session ended there, or any other code", () => {
    expect(afterRemoteExit(NO_TMUX, 50, 0)).toEqual({ kind: "notmux" });
    expect(afterRemoteExit(0, 60_000, 0)).toEqual({ kind: "ended" });
    expect(afterRemoteExit(1, 10, 0)).toEqual({ kind: "ended" });
    expect(afterRemoteExit(130, 10, 3)).toEqual({ kind: "ended" });
  });
});

describe("where a row on another computer runs", () => {
  it("is the server or a Remote machines id as the shell checks it", () => {
    for (const ok of [SERVER, "mac-mini", "a", "box2"]) expect(isOn(ok), ok).toBe(true);
    for (const bad of ["", "Server", "-oProxyCommand=x", "mini box", "fold", "agent", "a/b", "a".repeat(33), 3, null]) expect(isOn(bad), String(bad)).toBe(false);
  });

  it("is a row of agent RTERM that names its computer, and nothing else is", () => {
    expect(isRemote({ agent: RTERM, on: "mini" })).toBe(true);
    expect(isRemote({ agent: RTERM })).toBe(false);
    expect(isRemote({ agent: "shell", on: "mini" })).toBe(false);
    // its id is no agent id the allow-list or a custom agent can have, and it runs as a terminal, named by its computer
    expect(/^[a-z0-9][a-z0-9-]{0,31}$/.test(RTERM)).toBe(false);
    expect(isAgentId(RTERM)).toBe(true);
    expect(agentDef(RTERM)).toEqual({ id: RTERM, program: "ssh", label: "SSH", mode: "terminal" });
    expect(termFallbackName({ agent: RTERM, on: "mini", onLabel: "Mac mini", fgAgent: null }, null)).toBe("On Mac mini");
  });
});

describe("what a row on another computer does and does not do", () => {
  const RT: Front = { agent: RTERM, run: 1 };
  const look = (front: Front): Look => ({ running: true, front, bracketed: true, composing: false, working: false, keyAt: 0, draftKey: false, rev: 0, holding: false, screen: () => ({ dialog: false, box: null, shown: "" }) });
  it("takes no bot prompt: the delivery refuses it, whatever else holds", () => {
    expect(check(look(RT), RT, "rm -rf ~", { now: 0, taking: false, force: true })).toEqual({ refuse: "other" });
    expect(check(look(RT), { agent: "shell", run: 1 }, "ls", { now: 0, taking: false, force: false })).toEqual({ refuse: "other" });
    // the delivery's own copy of the id is the same
    expect(src("./termDeliver.ts")).toContain(`const RTERM = "${RTERM}";`);
    // and a request for such a row gets no card: it is refused with the reason `ssh`
    expect(src("./termShare.ts")).toContain('if (isRemote(rec)) {\n        note(r.link, r.id, "refused", "ssh");\n        continue;');
  });

  it("offers Rename, Copy link, End session and Close, none of a local folder's items", () => {
    expect(termMenuItems({ agent: RTERM, on: "mini", cwd: "/Users/demo", linkId: "abcd2345wx" })).toEqual(["rename", "link", "end", "close"]);
    expect(termMenuItems({ agent: "shell", cwd: "/w", linkId: "abcd2345wx" })).toEqual(["rename", "reveal", "terminal", "link", "here", "close"]);
  });

  it("has no file links, ports, foreground watch or account, and its start sends only where, the link and a size", () => {
    const ss = src("./sessions.ts");
    expect(ss).toContain("return r && !isRemote(r) && !tt.closed && !tt.held && tt.hostId !== null ? { pty: tt.hostId, cwd: termActs.get(id).cwd || r.cwd || null } : null;");
    // and, for a row rule 70 opened, its moved conversation's id and folder (or optional allow-listed remote agent/cwd)
    expect(ss).toContain("hostId = await host.rtermStart(r.on!, r.linkId, cols, rows, onData, onExit, r.moved, launch);");
    expect(ss).toContain("      if (!remote)\n        fgOff.set(id, onSessionFg(hostId,");
    expect(ss).toContain("if (!live() || t.keyHold?.holding() || isRemote(rec(id))) return none;");
    expect(src("./SessionsSection.tsx")).toContain('const ports = useRowPorts(rec.id, rec.status === "running" && !remoteRow);');
    // no try starts once the row closed, waits to be undone or was replaced, or while the session ends
    expect(ss).toContain("if (terms.get(id) !== t || t.run !== run || t.held || remoteEnding.has(id) || !rec(id)) return;");
    // a try that meets the computer's session ending ends the row where Restart takes it up (review S4)
    expect(ss).toContain('if (sessionEnding()) return patchRec(id, { status: "exited", exitCode: null, remote: { state: "stopped" } });');
  });
});

describe("after a restart", () => {
  const snap = (sessions: unknown[]) => JSON.stringify({ v: RESUME_VERSION, at: 1, bot: null, view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {}, sessions });
  it("a row on another computer keeps where it runs and comes back by itself, as the rows of this computer do", () => {
    const got = parseResume(snap([{ id: "s1", agent: RTERM, cwd: "/Users/demo", startedAt: 1, view: "terminal", open: "terminal", running: true, linkId: "abcd2345wx", on: "mini", onLabel: "Mac mini" }]));
    expect(got?.sessions[0]).toMatchObject({ agent: RTERM, on: "mini", onLabel: "Mac mini", running: true, linkId: "abcd2345wx" });
    expect(termComesBack(got!.sessions[0]!)).toBe(true);
    // optional allow-listed remoteAgent and validated remoteCwd survive resume, while bad values are dropped
    const withHarness = parseResume(
      snap([
        { id: "s2", agent: RTERM, cwd: "/Users/demo", startedAt: 1, view: "terminal", open: "terminal", running: true, linkId: "abcd2345wx", on: "mini", onLabel: "Mac mini", remoteAgent: "claude", remoteCwd: "~/work/app" },
        { id: "s3", agent: RTERM, cwd: "/Users/demo", startedAt: 1, view: "terminal", open: "terminal", running: true, linkId: "bcde2345wx", on: "mini", remoteAgent: "rm -rf /", remoteCwd: "../etc" },
      ]),
    );
    expect(withHarness?.sessions[0]).toMatchObject({ remoteAgent: "claude", remoteCwd: "~/work/app" });
    expect(withHarness?.sessions[1]?.remoteAgent).toBeUndefined();
    expect(withHarness?.sessions[1]?.remoteCwd).toBeUndefined();
    expect(isRemoteAgent("claude")).toBe(true);
    expect(isRemoteAgent("agy")).toBe(true);
    expect(isRemoteAgent("omh")).toBe(true);
    expect(isRemoteAgent("omo")).toBe(true);
    expect(isRemoteAgent("dsh")).toBe(false);
    expect(validRemoteCwd("~")).toBe(true);
    expect(validRemoteCwd("~/work/app")).toBe(true);
    expect(validRemoteCwd("/Users/demo/code")).toBe(true);
    expect(validRemoteCwd("../etc")).toBe(false);
    expect(termMarkAgent({ agent: RTERM, fgAgent: null, remoteAgent: "agy" })).toBe("agy");
    expect(termFallbackName({ agent: RTERM, on: "mini", onLabel: "Mac mini", fgAgent: null, remoteAgent: "claude" }, null)).toBe("Claude Code");
    // one with no place it can run is not one
    expect(parseResume(snap([{ id: "s1", agent: RTERM, cwd: "/x", startedAt: 1, view: "terminal", running: true, on: "-oProxyCommand=x" }]))?.sessions).toEqual([]);
    expect(parseResume(snap([{ id: "s1", agent: RTERM, cwd: "/x", startedAt: 1, view: "terminal", running: true }]))?.sessions).toEqual([]);
    // a Shell row with an `on` is still a Shell row
    expect(parseResume(snap([{ id: "s1", agent: "shell", cwd: "/x", startedAt: 1, view: "terminal", running: true, on: "mini" }]))?.sessions[0]?.on).toBeUndefined();
  });

  it("is on by default in Settings › Terminal", () => {
    expect(readTermSettings().remoteTerms).toBe(true);
  });
});

describe("nothing omher makes is typed into a row on another computer (review M1, W1)", () => {
  const SRC = new URL("../", import.meta.url);
  /** Every `writePty(` in a code file under src/ (tests left out), by file. */
  const writePtyCalls = () => {
    const out: Record<string, number> = {};
    const walk = (dir: URL) => {
      for (const name of readdirSync(dir)) {
        const u = new URL(name, dir);
        if (statSync(u).isDirectory()) walk(new URL(`${name}/`, dir));
        else if (/\.(ts|tsx|mjs|js)$/.test(name) && !/\.test\./.test(name)) {
          const n = (readFileSync(u, "utf8").match(/\bwritePty\(/g) ?? []).length;
          if (n) out[u.pathname.slice(SRC.pathname.length)] = n;
        }
      }
    };
    walk(SRC);
    return out;
  };
  const body = (name: string) => {
    const ss = src("./sessions.ts");
    const at = ss.indexOf(`  const ${name} = `);
    return ss.slice(at, ss.indexOf("\n  };\n", at));
  };

  it("writePty has exactly two callers for TERMINALS rows: the person's own keys, and omherTypes, which refuses such a row first", () => {
    // (its definition in inputTrace.ts is `writePty<I>(`, not a call)
    expect(writePtyCalls()).toEqual({
      // the person's own keys and pastes (`mount`'s term.onData), and `omherTypes`
      "sessions/sessions.ts": 2,
      // the bottom panel's shells: this computer's own, never a row on another computer
      "terminal/terms.ts": 3,
    });
    const ss = src("./sessions.ts");
    const keys = ss.indexOf("void writePty(tt.io, tt.hostId, d, traceOf(id, () => (passiveReport(d) ? \"report\" : keyOrPaste())))");
    expect(keys).toBeGreaterThan(ss.indexOf("        term.onData((d) => {"));
    expect(keys).toBeLessThan(ss.indexOf("        term.onTitleChange("));
    const types = body("omherTypes");
    expect(types.indexOf("if (isRemote(rec(id))) return Promise.reject(")).toBeGreaterThan(0);
    expect(types.indexOf("if (isRemote(rec(id))) return Promise.reject(")).toBeLessThan(types.indexOf("return writePty(io, pty, data, traceOf(id, by));"));
    // the five things omher types, each through it
    for (const name of ["typeAt", "typeAllowed", "answerTermAsk", "typeRestore"]) expect(body(name), name).toContain("omherTypes(id, t.io, ");
  });

  it("a file dropped or pasted on such a row is not saved and no path is typed", () => {
    const drop = body("dropOnTerminal");
    expect(drop).toMatch(/isRemote\(rec\(id\)\)/);
    // the refusal comes before anything is saved
    expect(drop.indexOf("isRemote(rec(id))")).toBeLessThan(drop.indexOf("host.saveFile("));
  });
});
