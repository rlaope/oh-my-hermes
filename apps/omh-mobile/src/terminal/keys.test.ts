import { describe, expect, it } from "vitest";
import { arrowSeq, isTerminalReport, withCtrl } from "./keys";

describe("sticky ctrl", () => {
  it("letters and the C0 punctuation", () => {
    expect(withCtrl("c")).toBe("\x03");
    expect(withCtrl("C")).toBe("\x03");
    expect(withCtrl("a")).toBe("\x01");
    expect(withCtrl("[")).toBe("\x1b");
    expect(withCtrl("\\")).toBe("\x1c");
    expect(withCtrl(" ")).toBe("\x00");
    expect(withCtrl("?")).toBe("\x7f");
  });
  it("none for the rest", () => {
    expect(withCtrl("1")).toBeNull();
    expect(withCtrl("ab")).toBeNull();
    expect(withCtrl("~")).toBeNull();
  });
});

describe("arrows", () => {
  it("normal, application and ctrl", () => {
    expect(arrowSeq("A", false, false)).toBe("\x1b[A");
    expect(arrowSeq("D", true, false)).toBe("\x1bOD");
    expect(arrowSeq("C", true, true)).toBe("\x1b[1;5C");
  });
});

describe("isTerminalReport", () => {
  it("knows the answers xterm.js sends to tmux on attach", () => {
    for (const d of ["\x1b[?1;2c", "\x1b[>0;276;0c", "\x1b[12;40R", "\x1b[0n", "\x1b[?997;1n", "\x1b[?997;2n", "\x1b[?2004;2$y", "\x1b[I", "\x1b[O", "\x1b[8;24;80t", "\x1b]11;rgb:0b0b/0d0d/1414\x07", "\x1bP>|xterm.js(6.1)\x1b\\", "\x1b[?1;2c\x1b[>0;276;0c"]) {
      expect(isTerminalReport(d), JSON.stringify(d)).toBe(true);
    }
  });
  it("never takes a key the person pressed for one", () => {
    for (const d of ["a", "\r", "\x1b", "\x1b[A", "\x1b[D", "\x1b[15~", "\x1bOP", "\x1b[1;5C", "\x1b[200~hi\x1b[201~", "hi\x1b[?1;2c", "\x1b[?1;2cx"]) {
      expect(isTerminalReport(d), JSON.stringify(d)).toBe(false);
    }
  });
});
