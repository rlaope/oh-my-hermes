import { describe, expect, it } from "vitest";
import { ctrlCode, keyText } from "./keys";

describe("the key row's bytes", () => {
  it("types what xterm types for Esc and Tab", () => {
    expect(keyText({ kind: "named", key: "esc", ctrl: false }, false)).toBe("\x1b");
    expect(keyText({ kind: "named", key: "tab", ctrl: false }, false)).toBe("\t");
  });

  it("types an arrow as the program's cursor mode wants it", () => {
    expect(keyText({ kind: "named", key: "up", ctrl: false }, false)).toBe("\x1b[A");
    expect(keyText({ kind: "named", key: "up", ctrl: false }, true)).toBe("\x1bOA");
    expect(keyText({ kind: "named", key: "left", ctrl: false }, true)).toBe("\x1bOD");
    expect(keyText({ kind: "named", key: "down", ctrl: false }, false)).toBe("\x1b[B");
    expect(keyText({ kind: "named", key: "right", ctrl: false }, false)).toBe("\x1b[C");
  });

  it("types Ctrl with an arrow as xterm's modifier 5, whatever the cursor mode", () => {
    expect(keyText({ kind: "named", key: "right", ctrl: true }, false)).toBe("\x1b[1;5C");
    expect(keyText({ kind: "named", key: "right", ctrl: true }, true)).toBe("\x1b[1;5C");
  });

  it("types Ctrl with a character as its control code", () => {
    expect(keyText({ kind: "text", text: "c", ctrl: true }, false)).toBe("\x03");
    expect(keyText({ kind: "text", text: "C", ctrl: true }, false)).toBe("\x03");
    expect(keyText({ kind: "text", text: "d", ctrl: true }, false)).toBe("\x04");
    expect(keyText({ kind: "text", text: "[", ctrl: true }, false)).toBe("\x1b");
    expect(keyText({ kind: "text", text: "/", ctrl: true }, false)).toBe("\x1f");
  });

  it("types a character with no control code as it is", () => {
    expect(ctrlCode("1")).toBeNull();
    expect(keyText({ kind: "text", text: "가", ctrl: true }, false)).toBe("가");
    expect(keyText({ kind: "text", text: "|", ctrl: false }, false)).toBe("|");
    expect(keyText({ kind: "text", text: "c", ctrl: false }, false)).toBe("c");
  });
});
