import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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

describe("restoring reading positions on a fresh boot", () => {
  const disk = new Map<string, string>();
  const key = "omher.reading.v1";
  const boot = async () => {
    vi.resetModules();
    return import("./scrollMemory");
  };
  beforeEach(() => {
    disk.clear();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => disk.get(k) ?? null,
      setItem: (k: string, v: string) => void disk.set(k, v),
      removeItem: (k: string) => void disk.delete(k),
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("persists the last pending offset on shell save without retaining names or raw IDs", async () => {
    const m = await boot();
    const chat = m.chatScrollKey("fold:kami:private-thread");
    const room = m.roomScrollKey("private-host", "private-room");
    const anchor = m.readingId("private-message");
    const latest = { top: 570, pinned: false, anchor, offset: -12.5 };
    m.saveScroll(room, { top: 70, pinned: false });
    m.saveScroll(chat, { top: 400, pinned: false });
    m.saveScroll(chat, latest);
    m.flushScroll();
    expect(disk.get(key)).not.toMatch(/private|kami|fold/);
    const reopened = await boot();
    expect(reopened.getScroll(chat)).toEqual(latest);
    expect(reopened.getScroll(room)?.top).toBe(70);
    expect(reopened.getScroll(m.roomScrollKey("other", "private-room"))).toBeUndefined();
    reopened.saveScroll(chat, { top: 600, pinned: true });
    expect((await boot()).getScroll(chat)).toBeUndefined();
    reopened.forgetScroll(room);
    expect(disk.has(key)).toBe(false);
  });

  it("bounds saved data and evicts the oldest reading position", async () => {
    const m = await boot();
    for (let i = 0; i < 101; i++) m.saveScroll(String(i), { top: i, pinned: false });
    const reopened = await boot();
    expect(reopened.getScroll("0")).toBeUndefined();
    expect(reopened.getScroll("100")?.top).toBe(100);
    expect(JSON.parse(disk.get(key)!)).toHaveLength(100);
  });

  it("ignores corrupted entries and still works with blocked storage", async () => {
    const m = await boot();
    const id = m.readingId("kami");
    for (const raw of ["{", "{}", "x".repeat(32769), JSON.stringify([[id, -1], [id, 20, "bad", 0], [id, "50"]])]) {
      disk.set(key, raw);
      expect((await boot()).getScroll("kami")).toBeUndefined();
    }
    const blocked = () => { throw new Error("storage blocked"); };
    vi.stubGlobal("localStorage", { getItem: blocked, setItem: blocked, removeItem: blocked });
    const memory = await boot();
    memory.saveScroll("kami", { top: 123, pinned: false });
    expect(memory.getScroll("kami")?.top).toBe(123);
    memory.forgetScroll("kami");
    expect(memory.getScroll("kami")).toBeUndefined();
  });

  it("uses a clamped fallback if the message has disappeared", async () => {
    const m = await boot();
    const box = { scrollTop: 0, clientHeight: 400, scrollHeight: 950, querySelector: () => null };
    m.restoreScroll(box as unknown as HTMLElement, { top: 2000, pinned: false, anchor: m.readingId("gone"), offset: -2 });
    expect(box.scrollTop).toBe(550);
  });
});
