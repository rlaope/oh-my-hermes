import { beforeEach, describe, expect, it } from "vitest";
import { clearScroll, forgetScroll, getScroll, saveScroll } from "./scrollMemory";

describe("scrollMemory", () => {
  beforeEach(() => clearScroll());

  it("keeps one conversation's position apart from another's", () => {
    saveScroll("kami", { top: 420, pinned: false });
    saveScroll("friren", { top: 0, pinned: true });
    expect(getScroll("kami")).toEqual({ top: 420, pinned: false });
    expect(getScroll("friren")).toEqual({ top: 0, pinned: true });
    expect(getScroll("default")).toBeUndefined();
  });

  it("overwrites a conversation's entry with its latest position", () => {
    saveScroll("fold:kami:abc", { top: 420, pinned: false });
    saveScroll("fold:kami:abc", { top: 900, pinned: true });
    expect(getScroll("fold:kami:abc")).toEqual({ top: 900, pinned: true });
  });

  it("forgets one conversation without touching the others", () => {
    saveScroll("kami", { top: 10, pinned: false });
    saveScroll("friren", { top: 20, pinned: false });
    forgetScroll("kami");
    expect(getScroll("kami")).toBeUndefined();
    expect(getScroll("friren")).toEqual({ top: 20, pinned: false });
  });
});
