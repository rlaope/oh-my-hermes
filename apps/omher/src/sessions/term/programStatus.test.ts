// term/programStatus.ts: the OSC 7501 report (Program Status Protocol rev 0.4) as a TERMINALS row reads it (rule 79).
// Every state, kind, base64 good and bad, unknown keys, clear, limits, the caps on what is kept, and the terminator
// (BEL or ST) through a real xterm's parser.
import { Terminal } from "@xterm/xterm";
import { describe, expect, it } from "vitest";
import { endsAtEnter, endsAtPrompt, parseProgramStatus, reportState, TEXT_MAX } from "./programStatus";

const b64 = (s: string) => Buffer.from(s, "utf8").toString("base64");

describe("parseProgramStatus", () => {
  it("reads every state, and clear", () => {
    for (const state of ["idle", "working", "done", "blocked", "error"] as const) expect(parseProgramStatus(`state=${state}`)).toEqual({ state });
    expect(parseProgramStatus("state=clear")).toEqual({ clear: true });
  });

  it("ignores a report with no state, an unknown state, a query and another record's", () => {
    for (const d of ["", "?", "app=cargo", "state=paused", "state=WORKING", "state=working:id=build", "state=clear:id=us-east", "state=blocked:id=a/b"]) expect(parseProgramStatus(d), d).toBeNull();
  });

  it("kind only with blocked, and only a known one; progress only with working or blocked, 0..100", () => {
    for (const kind of ["permission", "question", "auth"]) expect(parseProgramStatus(`state=blocked:kind=${kind}`)).toEqual({ state: "blocked", kind });
    expect(parseProgramStatus("state=blocked:kind=coffee")).toEqual({ state: "blocked" });
    expect(parseProgramStatus("state=working:kind=permission")).toEqual({ state: "working" });
    expect(parseProgramStatus("state=working:progress=40")).toEqual({ state: "working", progress: 40 });
    expect(parseProgramStatus("state=blocked:progress=100")).toEqual({ state: "blocked", progress: 100 });
    for (const p of ["101", "-1", "4.5", "x"]) expect(parseProgramStatus(`state=working:progress=${p}`), p).toEqual({ state: "working" });
    expect(parseProgramStatus("state=done:progress=50")).toEqual({ state: "done" });
  });

  it("decodes title and msg; padding optional; text on one line, capped, invisible formatting removed", () => {
    expect(parseProgramStatus(`state=blocked:kind=permission:app=terraform:msg=${b64("Apply 3 to add, 1 to change, 0 to destroy?")}`)).toEqual({ state: "blocked", kind: "permission", app: "terraform", msg: "Apply 3 to add, 1 to change, 0 to destroy?" });
    expect(parseProgramStatus(`state=done:msg=${b64("Docs built").replace(/=+$/, "")}:title=${b64("make")}`)).toEqual({ state: "done", msg: "Docs built", title: "make" });
    expect(parseProgramStatus(`state=working:msg=${b64("빌드 중  ✓")}`)).toEqual({ state: "working", msg: "빌드 중 ✓" });
    const long = parseProgramStatus(`state=blocked:msg=${b64("y".repeat(1500))}`) as { msg: string };
    expect(long.msg).toHaveLength(TEXT_MAX);
    expect(parseProgramStatus(`state=blocked:msg=${b64("ok\u202egnp.exe")}`)).toEqual({ state: "blocked", msg: "okgnp.exe" });
    // a cap never cuts a character in half
    const emoji = parseProgramStatus(`state=blocked:msg=${b64("😀".repeat(300))}`) as { msg: string };
    expect(Array.from(emoji.msg)).toHaveLength(TEXT_MAX);
  });

  it("drops the whole report on bad base64, a control character, or a limit broken", () => {
    // a byte outside the value set only skips its pair (the report stands without it)
    expect(parseProgramStatus("state=blocked:msg=!!!!")).toEqual({ state: "blocked" });
    for (const d of [
      "state=blocked:msg=A-B_",
      "state=blocked:msg=A=BC",
      "state=blocked:msg=QQ===",
      "state=blocked:msg=Q",
      `state=blocked:msg=${Buffer.from([0xff, 0xfe]).toString("base64")}`,
      `state=blocked:msg=${b64("two\nlines")}`,
      `state=blocked:title=${b64("tab\there")}`,
      `state=blocked:msg=${b64("\u0085")}`,
      `state=blocked:msg=${b64("x".repeat(2049))}`,
      `state=blocked:title=${b64("x".repeat(193))}`,
      `state=working:${"z".repeat(17)}=1`,
      `state=working:pad=${"A".repeat(4100)}`,
    ])
      expect(parseProgramStatus(d), d.slice(0, 60)).toBeNull();
  });

  it("skips malformed pairs and unknown keys; trims; the last repeat wins; app checked and lower-cased", () => {
    expect(parseProgramStatus(" state = working : future=1 : noequals : =x : app=Cargo : bad=a;b")).toEqual({ state: "working", app: "cargo" });
    expect(parseProgramStatus("state=idle:state=blocked")).toEqual({ state: "blocked" });
    expect(parseProgramStatus("state=working:app=a+b")).toEqual({ state: "working" });
    expect(parseProgramStatus(`state=working:app=${"a".repeat(33)}`)).toEqual({ state: "working" });
    expect(parseProgramStatus("state=working:app=my_tool-2.1")).toEqual({ state: "working", app: "my_tool-2.1" });
  });

  it("never throws", () => {
    for (const d of [undefined, null, 42, {}, "\u0000", "state=\ud800", ":::", "=".repeat(5000)]) expect(() => parseProgramStatus(d as unknown as string)).not.toThrow();
  });
});

describe("reportState", () => {
  it("maps each state to the row's state, and keeps only the line that shows", () => {
    expect(reportState({ state: "working", msg: "Installing", app: "brew" })).toEqual({ state: "working", by: "report" });
    expect(reportState({ state: "blocked", kind: "permission", msg: "Approve deploy?" })).toEqual({ state: "waiting", wait: "permission", reason: "Approve deploy?", by: "report" });
    expect(reportState({ state: "blocked" })).toEqual({ state: "waiting", wait: "permission", by: "report" });
    expect(reportState({ state: "blocked", kind: "question", title: "make" })).toEqual({ state: "waiting", wait: "question", reason: "make", by: "report" });
    expect(reportState({ state: "blocked", kind: "auth" })?.wait).toBe("question");
    expect(reportState({ state: "done", msg: "Upgraded 12 packages" })).toEqual({ state: "done", by: "report" });
    expect(reportState({ state: "error", msg: "rsync failed" })).toEqual({ state: "error", reason: "rsync failed", by: "report" });
    expect(reportState({ state: "idle" })).toBeNull();
  });

  it("an Enter ends a wait, a finish and a failure; a prompt ends work and a wait", () => {
    const w = reportState({ state: "working" })!;
    const b = reportState({ state: "blocked" })!;
    const d = reportState({ state: "done" })!;
    const e = reportState({ state: "error" })!;
    expect([w, b, d, e].map(endsAtEnter)).toEqual([false, true, true, true]);
    expect([w, b, d, e].map(endsAtPrompt)).toEqual([true, true, false, false]);
  });
});

describe("through a real xterm", () => {
  it("BEL and ST both end the report; nothing is drawn and nothing is written back", async () => {
    const t = new Terminal({ cols: 40, rows: 4, allowProposedApi: true });
    const got: unknown[] = [];
    t.parser.registerOscHandler(7501, (d) => {
      got.push(parseProgramStatus(d));
      return true;
    });
    const sent: string[] = [];
    t.onData((d) => sent.push(d));
    const write = (d: string) => new Promise<void>((r) => t.write(d, r));
    await write(`\x1b]7501;state=blocked:kind=permission:msg=${b64("Overwrite config.toml?")}\x1b\\`);
    await write("\x1b]7501;state=working\x07");
    await write("\x1b]7501;?\x1b\\");
    expect(got).toEqual([{ state: "blocked", kind: "permission", msg: "Overwrite config.toml?" }, { state: "working" }, null]);
    expect(sent).toEqual([]);
    expect(t.buffer.active.getLine(0)?.translateToString(true)).toBe("");
    t.dispose();
  });
});
