// Settings › General › Sidebar › "Show details on hover": on unless turned off, saved, and the sidebar re-reads it.
import { afterEach, describe, expect, it, vi } from "vitest";
import { hoverCards, setHoverCards } from "./hoverCards";

describe("hoverCards", () => {
  const store = new Map<string, string>();
  const ls = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
  afterEach(() => {
    store.clear();
    vi.unstubAllGlobals();
  });

  it("is on when never set (the old behaviour), and off only when saved off", () => {
    vi.stubGlobal("localStorage", ls);
    expect(hoverCards()).toBe(true);
    setHoverCards(false);
    expect(store.get("omher.hoverCards")).toBe("off");
    expect(hoverCards()).toBe(false);
    setHoverCards(true);
    expect(hoverCards()).toBe(true);
    store.set("omher.hoverCards", "junk");
    expect(hoverCards()).toBe(true);
  });

  it("stays on when storage throws", () => {
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } });
    expect(hoverCards()).toBe(true);
    expect(() => setHoverCards(false)).not.toThrow();
  });
});
