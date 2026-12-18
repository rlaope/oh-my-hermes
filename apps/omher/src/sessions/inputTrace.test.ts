import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { asPaste, byteKinds, keyOrPaste, record, resetTraceForTest, setTrace, traceLines, traceProgram, traceState, TRACE_MAX, TRACE_MS, writePty, type Writer } from "./inputTrace";

const SRC = join(__dirname, "..");

beforeEach(() => resetTraceForTest());
afterEach(() => {
  vi.useRealTimers();
  resetTraceForTest();
});

describe("what a write is recorded as", () => {
  it("the kinds of the bytes, never the bytes", () => {
    expect(byteKinds("a")).toBe("text");
    expect(byteKinds("hunter2")).toBe("text");
    expect(byteKinds("\r")).toBe("enter");
    expect(byteKinds("ls -la\r")).toBe("text+enter");
    expect(byteKinds("\x1b[B\x1b[B")).toBe("arrow×2");
    expect(byteKinds("\x1bOA")).toBe("arrow");
    expect(byteKinds("\x1b[1;5C")).toBe("arrow");
    expect(byteKinds("\x1b")).toBe("esc");
    expect(byteKinds("\x03")).toBe("ctrl");
    expect(byteKinds("\x7f\x7f")).toBe("ctrl×2");
    expect(byteKinds("\t")).toBe("ctrl");
    expect(byteKinds("\x1b[200~secret\nline\x1b[201~")).toBe("paste");
    expect(byteKinds("\x1b[I")).toBe("seq");
    expect(byteKinds("\x1b]11;rgb:0000/0000/0000\x07")).toBe("seq");
    expect(byteKinds("\x1b[15~")).toBe("seq");
    expect(byteKinds("가나다")).toBe("text");
    expect(byteKinds("😀")).toBe("text");
    expect(byteKinds("a\rb\rc\rd\re\rf\r")).toBe("text+enter+text+enter+text+enter+…");
  });

  it("a program is named by omher's allow-list, `custom` for anything else", () => {
    expect(traceProgram("claude")).toBe("claude");
    expect(traceProgram(null)).toBe("shell");
    expect(traceProgram("shell")).toBe("shell");
    expect(traceProgram("alices-own-agent")).toBe("custom");
  });

  it("a paste through the paste path is the person's paste, any other input a key", () => {
    expect(keyOrPaste()).toBe("key");
    let inside = "";
    asPaste(() => {
      inside = keyOrPaste();
    });
    expect(inside).toBe("paste");
    expect(keyOrPaste()).toBe("key");
  });
});

const M = (row: "agent" | "shell" | "panel", program: string, by: Writer) => () => ({ row, program, by }) as const;

describe("the trace", () => {
  it("is off by default and records nothing then; the write still goes, and the writer's facts are not even read", async () => {
    const io = { write: vi.fn(async () => undefined) };
    expect(traceState().on).toBe(false);
    const meta = vi.fn(M("shell", "shell", "key"));
    await writePty(io, 7, "secret", meta);
    expect(io.write).toHaveBeenCalledWith(7, "secret");
    expect(meta).not.toHaveBeenCalled();
    expect(traceLines()).toEqual([]);
  });

  it("never costs a keystroke: a trace that fails records nothing and the write still goes", async () => {
    const io = { write: vi.fn(async () => undefined) };
    setTrace(true);
    await writePty(io, 3, "a", () => {
      throw new Error("broken");
    });
    expect(io.write).toHaveBeenCalledWith(3, "a");
    expect(traceLines()).toEqual([]);
  });

  it("on: a line per write with its row, program, writer, size and kind, to the second, and no text", async () => {
    const io = { write: vi.fn(async () => undefined) };
    setTrace(true);
    const SECRET = "correct-horse-battery-staple";
    await writePty(io, 1, SECRET, M("agent", "claude", "paste"));
    await writePty(io, 1, "\r", M("agent", "claude", "prompt"));
    await writePty(io, 2, "\x1b[200~a pasted secret\x1b[201~", M("panel", "shell", "paste"));
    const lines = traceLines();
    expect(lines).toHaveLength(3);
    expect(lines[0]).toMatch(/^\d\d:\d\d:\d\d agent claude paste 28B text$/);
    expect(lines[1]).toMatch(/^\d\d:\d\d:\d\d agent claude prompt 1B enter$/);
    expect(lines[2]).toMatch(/ panel shell paste 27B paste$/);
    const all = lines.join("\n");
    for (const s of [SECRET, "correct", "horse", "pasted", "secret"]) expect(all).not.toContain(s);
  });

  it("a run of typed text keys is one entry: their count, never their rhythm or their characters", async () => {
    const io = { write: vi.fn(async () => undefined) };
    setTrace(true, 0);
    // a password typed at a sudo prompt, one key at a time, unevenly
    let at = 1_000;
    for (const ch of "hunter2!x") record(M("shell", "shell", "key"), ch, (at += ch === "2" ? 900 : 120));
    record(M("shell", "shell", "key"), "\r", (at += 50));
    record(M("shell", "shell", "key"), "l", (at += 50));
    record(M("shell", "shell", "key"), "s", (at += 50));
    // another row's key, a paste and an arrow each break a run
    record(M("agent", "claude", "key"), "y", (at += 50));
    record(M("agent", "claude", "paste"), "zz", (at += 50));
    record(M("agent", "claude", "key"), "\x1b[A", (at += 50));
    record(M("agent", "claude", "key"), "q", (at += 50));
    const lines = traceLines().map((l) => l.slice(9));
    expect(lines).toEqual([
      "shell shell key 9B text×9",
      "shell shell key 1B enter",
      "shell shell key 2B text×2",
      "agent claude key 1B text",
      "agent claude paste 2B text",
      "agent claude key 3B arrow",
      "agent claude key 1B text",
    ]);
    // the run carries its first key's time, to the second
    expect(traceLines()[0]!.slice(0, 8)).toBe(new Date(1_120).toTimeString().slice(0, 8));
    expect(traceState().count).toBe(7);
    void io;
  });

  it("keeps only the newest TRACE_MAX entries", () => {
    setTrace(true);
    for (let i = 0; i < TRACE_MAX + 25; i++) record(M("shell", "shell", i % 2 ? "prompt" : "held"), "x".repeat((i % 9) + 1));
    expect(traceLines()).toHaveLength(TRACE_MAX);
    expect(traceState().count).toBe(TRACE_MAX);
  });

  it("turns itself off TRACE_MS after it was turned on, says so, and keeps what it had for Copy", () => {
    vi.useFakeTimers();
    setTrace(true);
    record(M("shell", "shell", "key"), "a");
    vi.advanceTimersByTime(TRACE_MS - 1);
    expect(traceState().on).toBe(true);
    vi.advanceTimersByTime(1);
    expect(traceState()).toMatchObject({ on: false, expired: true });
    record(M("shell", "shell", "key"), "b");
    expect(traceLines()).toHaveLength(1);
    // turning it on again starts a new trace and clears the note
    setTrace(true);
    expect(traceState()).toMatchObject({ on: true, expired: false, count: 0 });
  });

  it("a write after the deadline (a throttled timer) records nothing and ends it", () => {
    setTrace(true, 0);
    record(M("shell", "shell", "key"), "a", TRACE_MS + 5);
    expect(traceLines()).toEqual([]);
    expect(traceState()).toMatchObject({ on: false, expired: true });
  });
});

/** Every way a source text can call a `write` method or function, or take `write` out of an object: `x.write(`,
 *  `x?.write(`, `(await y()).write(`, a line break before the dot, `x["write"](`, a bare `write(` (destructured, a
 *  parameter, a method's own definition), a destructuring that names `write`, and a reference to the method that is
 *  not a call (`x.write.call(`, `.apply(`, `.bind(`, `const w = x.write;`, `x["write"]` handed on). Counted whatever
 *  precedes it. */
export function writeForms(text: string): number {
  const forms = [
    /\??\.\s*write\s*\(/g,
    /\??\.\s*write\b(?!\s*\()/g,
    /\[\s*(["'`])write\1\s*\]/g,
    /(?<![\w$.])write\s*\(/g,
    /\{[^{}]*\bwrite\b[^{}]*\}\s*=/g,
  ];
  return forms.reduce((n, re) => n + (text.match(re) ?? []).length, 0);
}

/** The shell's write command named in any quote. */
const SESSION_WRITE = /(["'`])session_write\1/;

/** Files under src that hold code the page can run, scanned whatever their kind; and files that hold none (styles,
 *  data, pictures, fonts, notes). Any other kind fails the scan until it is put in one list or the other. */
const CODE = /\.(?:[cm]?[jt]sx?|html?)$/;
const NOT_CODE = /\.(?:css|json|md|txt|svg|png|webp|woff2|bin)$/;

/** Every source file (tests aside) and how many write forms it holds. */
function writeCalls(): Record<string, number> {
  const out: Record<string, number> = {};
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name);
      if (statSync(p).isDirectory()) walk(p);
      else if (!CODE.test(name)) expect(NOT_CODE.test(name), `${relative(SRC, p)}: a kind of file the writer scan does not know`).toBe(true);
      else if (!/\.test\.[cm]?[jt]sx?$/.test(name)) {
        const n = writeForms(readFileSync(p, "utf-8"));
        if (n) out[relative(SRC, p).replace(/\\/g, "/")] = n;
      }
    }
  };
  walk(SRC);
  return out;
}

describe("every writer to a terminal's program goes through writePty", () => {
  it("recognizes WebP images by their final extension and still checks code and unknown file types", () => {
    expect(NOT_CODE.test("first-light.webp")).toBe(true);
    for (const file of ["image.webp.ts", "image.webp.tsx", "image.webp.js", "image.webp.html"]) {
      expect(CODE.test(file), file).toBe(true);
      expect(NOT_CODE.test(file), file).toBe(false);
    }
    expect(NOT_CODE.test("image.webp.unknown")).toBe(false);
  });

  it("the scanner sees every form a write past writePty could take", () => {
    const forms = [
      "host.write(id, d)",
      "host?.write(id, d)",
      "(await getHost()).write(id, d)",
      "getHost(x).write(id, d)",
      "host\n  .write(id, d)",
      'host["write"](id, d)',
      "host['write'](id, d)",
      "host[`write`](id, d)",
      "const { write } = host;",
      "write(id, d)",
      "const { write: w } = getShellHost();",
      "host.write.call(host, id, d)",
      "host.write.apply(host, [id, d])",
      "const w = host.write.bind(host); w(id, d)",
      "const w = host.write; w(id, d)",
      "send(host?.write)",
      'const w = host["write"]; w(id, d)',
    ];
    for (const f of forms) expect(writeForms(f), f).toBeGreaterThan(0);
    // and not what only looks like it
    for (const f of ["writePty(io, id, d, m)", "navigator.clipboard.writeText(t)", "rewrite(x)", "const overwrite = 1;"]) expect(writeForms(f), f).toBe(0);
    for (const q of ['"session_write"', "'session_write'", "`session_write`"]) expect(SESSION_WRITE.test(`invoke(${q}, {})`), q).toBe(true);
  });

  it("no other code writes: every write form in the page is one listed here", () => {
    // A new write must be added here on purpose. The pty hosts' `write` is reached only from writePty; the others
    // write elsewhere: xterm's screen (engine.ts, the Terminal preview), the
    // TERMINALS status files bots read (termShare.ts's host, rule 34, which is not a terminal's input), the key hold's
    // own write function (termDeliver.ts, handed writePty by sessions.ts), and the hosts' own definitions of `write`.
    expect(writeCalls()).toEqual(EXPECTED_WRITES);
    const share = readFileSync(join(SRC, "sessions", "termShare.ts"), "utf-8");
    expect(share).toMatch(/await host\.write\(rec\.linkId!, s\)/);
  });

  it("the shell's write command is invoked only by the two hosts, in any quote", () => {
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (CODE.test(name) && !/\.test\.[cm]?[jt]sx?$/.test(name) && SESSION_WRITE.test(readFileSync(p, "utf-8"))) hits.push(relative(SRC, p).replace(/\\/g, "/"));
      }
    };
    walk(SRC);
    expect(hits.sort()).toEqual(["sessions/host.ts", "terminal/host.ts"]);
  });

  it("each writer names who wrote: the TERMINALS rows' six and the bottom panel's three", () => {
    const count = (f: string) => (readFileSync(join(SRC, f), "utf-8").match(/\bwritePty\(/g) ?? []).length;
    // the person's own keys, and `omherTypes`, which everything omher itself types goes through (rule 68's refusal)
    expect(count("sessions/sessions.ts")).toBe(2);
    expect(count("terminal/terms.ts")).toBe(3);
    const sessions = readFileSync(join(SRC, "sessions/sessions.ts"), "utf-8");
    expect(sessions).toContain('traceOf(id, () => (passiveReport(d) ? "report" : keyOrPaste()))');
    expect(sessions).toContain("return writePty(io, pty, data, traceOf(id, by));");
    for (const by of ['omherTypes(id, t.io, t.hostId, text, "drop")', 'omherTypes(id, t.io, pty, d, part === "enter" ? "prompt" : "held")', ': text, "prompt")', 'omherTypes(id, t.io, pty, d, "answer")', 'omherTypes(id, t.io, pty, `${line}\\r`, "restore")'])
      expect(sessions).toContain(by);
    // the facts are read only when the trace is on: traceOf hands writePty a function
    expect(sessions).toContain("const traceOf = (id: string, by: Writer | (() => Writer)) => (): TraceMeta => {");
    const terms = readFileSync(join(SRC, "terminal/terms.ts"), "utf-8");
    expect(terms).toContain('panelTrace(() => (passiveReport(d) ? "report" : keyOrPaste()))');
    const guard = readFileSync(join(SRC, "sessions/term/paste-guard.ts"), "utf-8");
    expect(guard.match(/term\.paste\(/g)).toHaveLength(2);
    expect(guard.match(/asPaste\(\(\) => term\.paste\(text\)\)/g)).toHaveLength(2);
  });
});

/** Every file with a write form, and how many, each read and found not to reach a terminal's program but through
 *  writePty. */
const EXPECTED_WRITES: Record<string, number> = {
  // the pty hosts: the interface's `write` and the Tauri and mock definitions, reached only from writePty
  "sessions/host.ts": 3,
  "terminal/host.ts": 3,
  // writePty itself: its parameter type, the call, and a comment
  "sessions/inputTrace.ts": 3,
  // the key hold's write function (sessions.ts hands it writePty): Enter and the held keys
  "sessions/termDeliver.ts": 2,
  // xterm's own screen: the read-only viewer also uses the engine for its saved history
  "sessions/sessions.ts": 1, // a comment
  "sessions/term/engine.ts": 3, // whole or chunked replay, and live PTY output
  "settings/terminal/TermPreview.tsx": 1,
  // a comment naming panelTrace's write
  "terminal/terms.ts": 1,
  // the TERMINALS status files bots read (rule 34), not a terminal's input: the interface, two hosts, the call
  "sessions/termShare.ts": 4,
  // localStorage helpers named `write`
  "lib/power.ts": 4,
  "onboarding/omhPrompt.ts": 3,
  "sidebar/updateFlow.ts": 6,
};
