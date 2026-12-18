import { afterEach, describe, expect, it, vi } from "vitest";
import { readLink, roomTaskKey, saveLink, validLink } from "./roomTaskLink";

const link = { task: "t_abcdef12", board: "build-lane", bot: "alpha" };
afterEach(() => vi.unstubAllGlobals());

describe("local room task bookmarks", () => {
  it("isolates installations, rooms and preview data without exposing the home path", async () => {
    const keys = await Promise.all([
      roomTaskKey("real", "/one", "r"), roomTaskKey("real", "/one", "s"),
      roomTaskKey("real", "/two", "r"), roomTaskKey("mock", "/one", "r"),
    ]);
    expect(new Set(keys).size).toBe(4);
    expect(keys[0]).toMatch(/^omher\.room-task\.v1\.[0-9a-f]{64}$/);
    expect(keys[0]).toBe(await roomTaskKey("real", "/one", "r"));
  });

  it("persists just the three validated fields and removes only this room", () => {
    const rows = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: rows.get.bind(rows), setItem: rows.set.bind(rows), removeItem: rows.delete.bind(rows) });
    const input = { ...link, title: "private", notes: "not persisted" };
    expect(saveLink("room", input)).toBe(true);
    expect(readLink("room")).toEqual(link);
    expect(JSON.parse(rows.get("room")!)).toEqual(link);
    expect(saveLink("other", link)).toBe(true);
    expect(saveLink("room", null)).toBe(true);
    expect(readLink("room")).toBeNull();
    expect(readLink("other")).toEqual(link);
    for (const raw of ["{", "x".repeat(600), JSON.stringify({ ...link, task: "dtask:42" })]) {
      rows.set("room", raw);
      expect(readLink("room")).toBeNull();
    }
  });

  it("rejects room execution IDs, peer profiles, options and noncanonical slugs", () => {
    for (const patch of [{ task: "dtask:4" }, { task: "t_abcdef12\n" }, { task: "t_AAAAAAAA" },
      { board: "../a" }, { board: "--help" }, { board: "" }, { board: "a".repeat(65) }, { bot: "peer:alpha" }]) {
      expect(validLink({ ...link, ...patch })).toBe(false);
    }
  });

  it("never reports a saved link if storage fails", () => {
    vi.stubGlobal("localStorage", { setItem() { throw new Error("offline"); } });
    expect(saveLink("room", link)).toBe(false);
    expect(readLink("room")).toBeNull();
  });
});
