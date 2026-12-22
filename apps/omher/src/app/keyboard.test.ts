import { describe, expect, it } from "vitest";
import { keyboardInset, syncViewportVars, viewportTopInset } from "./keyboard";

describe("keyboardInset", () => {
  it("is what the visual viewport leaves uncovered at the bottom of the page", () => {
    expect(keyboardInset(800, { height: 500, offsetTop: 0 })).toBe(300);
    // Safari pans the visual viewport down: its top is the page's offset, its bottom is what the keyboard begins at
    expect(keyboardInset(800, { height: 500, offsetTop: 120 })).toBe(180);
  });
  it("is zero with no keyboard, and for a pinch zoom", () => {
    expect(keyboardInset(800, { height: 800, offsetTop: 0 })).toBe(0);
    expect(keyboardInset(800, { height: 780, offsetTop: 0 })).toBe(0);
    expect(keyboardInset(800, { height: 400, offsetTop: 0, scale: 2 })).toBe(0);
  });
});

describe("viewportTopInset", () => {
  it("tracks positive visualViewport offsetTop unless pinch zoomed", () => {
    expect(viewportTopInset({ offsetTop: 0 })).toBe(0);
    expect(viewportTopInset({ offsetTop: 120.4 })).toBe(120);
    expect(viewportTopInset({ offsetTop: 120, scale: 2 })).toBe(0);
  });
});

describe("syncViewportVars", () => {
  it("writes --vv-top and --vv-bottom when the soft keyboard shrinks the visual viewport and clears them when closed", () => {
    const vars = new Map<string, string>();
    const style = {
      setProperty: (k: string, v: string) => void vars.set(k, v),
      removeProperty: (k: string) => {
        vars.delete(k);
        return "";
      },
    };
    syncViewportVars(style, 800, { height: 480, offsetTop: 0, scale: 1 });
    expect(vars.get("--vv-bottom")).toBe("320px");
    expect(vars.has("--vv-top")).toBe(false);
    syncViewportVars(style, 800, { height: 500, offsetTop: 120, scale: 1 });
    expect(vars.get("--vv-top")).toBe("120px");
    expect(vars.get("--vv-bottom")).toBe("180px");
    syncViewportVars(style, 800, { height: 800, offsetTop: 0, scale: 1 });
    expect(vars.has("--vv-top")).toBe(false);
    expect(vars.has("--vv-bottom")).toBe(false);
  });
});
