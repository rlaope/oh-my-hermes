import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { asPaste, byteKinds, keyOrPaste, record, resetTraceForTest, setTrace, traceLines, traceProgram, traceState, TRACE_MAX, TRACE_MS, writePty } from "./inputTrace";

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

describe("the trace", () => {
  it("is off by default and records nothing then; the write still goes", async () => {
    const io = { write: vi.fn(async () => undefined) };
    expect(traceState().on).toBe(false);
    await writePty(io, 7, "secret", { row: "shell", program: "shell", by: "key" });
    expect(io.write).toHaveBeenCalledWith(7, "secret");
    expect(traceLines()).toEqual([]);
  });

  it("on: one line per write with its row, program, writer, size and kind, and no text", async () => {
    const io = { write: vi.fn(async () => undefined) };
    setTrace(true);
    const SECRET = "correct-horse-battery-staple";
    await writePty(io, 1, SECRET, { row: "agent", program: "claude", by: "key" });
    await writePty(io, 1, "\r", { row: "agent", program: "claude", by: "prompt" });
    await writePty(io, 2, "\x1b[200~a pasted secret\x1b[201~", { row: "panel", program: "shell", by: "paste" });
    const lines = traceLines();
    expect(lines).toHaveLength(3);
    expect(lines[0]).toMatch(/^\d\d:\d\d:\d\d\.\d{3} agent claude key 28B text$/);
    expect(lines[1]).toMatch(/ agent claude prompt 1B enter$/);
    expect(lines[2]).toMatch(/ panel shell paste 27B paste$/);
    const all = lines.join("\n");
    for (const s of [SECRET, "correct", "horse", "pasted", "secret"]) expect(all).not.toContain(s);
  });

  it("keeps only the newest TRACE_MAX entries", () => {
    setTrace(true);
    for (let i = 0; i < TRACE_MAX + 25; i++) record({ row: "shell", program: "shell", by: "key" }, "x".repeat((i % 9) + 1));
    expect(traceLines()).toHaveLength(TRACE_MAX);
    expect(traceState().count).toBe(TRACE_MAX);
  });

  it("turns itself off TRACE_MS after it was turned on, says so, and keeps what it had for Copy", () => {
    vi.useFakeTimers();
    setTrace(true);
    record({ row: "shell", program: "shell", by: "key" }, "a");
    vi.advanceTimersByTime(TRACE_MS - 1);
    expect(traceState().on).toBe(true);
    vi.advanceTimersByTime(1);
    expect(traceState()).toMatchObject({ on: false, expired: true });
    record({ row: "shell", program: "shell", by: "key" }, "b");
    expect(traceLines()).toHaveLength(1);
    // turning it on again starts a new trace and clears the note
    setTrace(true);
    expect(traceState()).toMatchObject({ on: true, expired: false, count: 0 });
  });

  it("a write after the deadline (a throttled timer) records nothing and ends it", () => {
    setTrace(true, 0);
    record({ row: "shell", program: "shell", by: "key" }, "a", TRACE_MS + 5);
    expect(traceLines()).toEqual([]);
    expect(traceState()).toMatchObject({ on: false, expired: true });
  });
});

/** Every `.write(` call in the page's source, by file and the expression it is called on. */
function writeCalls(): Record<string, Record<string, number>> {
  const out: Record<string, Record<string, number>> = {};
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name);
      if (statSync(p).isDirectory()) walk(p);
      else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
        const text = readFileSync(p, "utf-8");
        for (const m of text.matchAll(/([A-Za-z_$][\w$.]*(?:\(\))?)\.write\(/g)) {
          const file = relative(SRC, p).replace(/\\/g, "/");
          (out[file] ??= {})[m[1]!] = (out[file]?.[m[1]!] ?? 0) + 1;
        }
      }
    }
  };
  walk(SRC);
  return out;
}

describe("every writer to a terminal's program goes through writePty", () => {
  it("no other code calls a terminal host's write", () => {
    // A new `.write(` call must be added here on purpose. The pty hosts' `write` is reached only from writePty; the
    // others write elsewhere: xterm's screen (engine.ts, the Terminal preview, the read-only viewer in sessions.ts) and
    // the TERMINALS status files bots read (termShare.ts's host, rule 34), which are not a terminal's input.
    expect(writeCalls()).toEqual({
      "sessions/inputTrace.ts": { io: 1 },
      "sessions/term/engine.ts": { term: 3, next: 3 },
      "settings/terminal/TermPreview.tsx": { "l.term": 1 },
      "sessions/termShare.ts": { host: 1 },
      "sessions/sessions.ts": { t: 1 },
    });
    const share = readFileSync(join(SRC, "sessions", "termShare.ts"), "utf-8");
    expect(share).toMatch(/await host\.write\(rec\.linkId!, s\)/);
  });

  it("the shell's write command is invoked only by the two hosts", () => {
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && readFileSync(p, "utf-8").includes('"session_write"')) hits.push(relative(SRC, p).replace(/\\/g, "/"));
      }
    };
    walk(SRC);
    expect(hits.sort()).toEqual(["sessions/host.ts", "terminal/host.ts"]);
  });

  it("each writer names who wrote: the TERMINALS rows' six and the bottom panel's three", () => {
    const count = (f: string) => (readFileSync(join(SRC, f), "utf-8").match(/\bwritePty\(/g) ?? []).length;
    expect(count("sessions/sessions.ts")).toBe(6);
    expect(count("terminal/terms.ts")).toBe(3);
    const sessions = readFileSync(join(SRC, "sessions/sessions.ts"), "utf-8");
    for (const by of ['traceOf(id, passiveReport(d) ? "report" : keyOrPaste())', 'traceOf(id, "drop")', 'traceOf(id, part === "enter" ? "prompt" : "held")', 'traceOf(id, "prompt")', 'traceOf(id, "answer")', 'traceOf(id, "restore")'])
      expect(sessions).toContain(by);
    const guard = readFileSync(join(SRC, "sessions/term/paste-guard.ts"), "utf-8");
    expect(guard.match(/term\.paste\(/g)).toHaveLength(2);
    expect(guard.match(/asPaste\(\(\) => term\.paste\(text\)\)/g)).toHaveLength(2);
  });
});
