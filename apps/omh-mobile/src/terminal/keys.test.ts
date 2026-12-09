import { describe, expect, it } from "vitest";
import { arrowSeq, withCtrl } from "./keys";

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
