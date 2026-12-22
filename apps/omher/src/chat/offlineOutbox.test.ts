import { afterEach, describe, expect, it, vi } from "vitest";
import {
  append, change, importLegacy, keptLegacy, makeItem, originalText, type OutboxItem, type BotMessage,
} from "./offlineOutbox";
import { allDrafts, clearDrafts, draftRevision, getDraft, setDraft } from "../app/drafts";

const message: BotMessage = { kind: "bot", target: "kami", host: "local", session: "main", text: "hello", wire: "hello", reply: null };

describe("mobile offline outbox", () => {
  it("counts a double tap once and separate equal submissions twice", () => {
    const rows: OutboxItem[] = [];
    const first = makeItem(message);
    append(rows, first);
    append(rows, first);
    expect(rows).toEqual([first]);
    const second = makeItem(message);
    append(rows, second);
    expect(rows).toEqual([first, second]);
  });

  it("discards another target without skipping a bot row and rejects a stale retry", () => {
    const first = makeItem(message);
    const second = makeItem({ ...message, text: "second" });
    const terminal = makeItem({ kind: "term", target: "s1", text: "tests", scheduledAt: null });
    const rows = [first, terminal, second];
    expect(change(rows, first, "sending")).toBe(true);
    const attempt = rows[0];
    expect(change(rows, terminal, null)).toBe(true);
    expect(change(rows, attempt, "unknown")).toBe(true);
    const failed = rows[0];
    expect(change(rows, failed, "sending")).toBe(true);
    expect(change(rows, failed, "sending")).toBe(false);
    expect(change(rows, attempt, null)).toBe(false);
    expect(rows[0].attempt).toBe(2);
    expect(change(rows, rows[0], null)).toBe(true);
    expect(rows).toEqual([second]);
  });

  it("imports old bot and terminal keys once even when source cleanup failed", () => {
    const state = { items: [] as OutboxItem[], imported: [] as string[] };
    const bot = JSON.stringify([{ id: "x", kind: "bot", target: "kami", text: "pending", createdAt: 1 }]);
    const term = JSON.stringify([{ id: "x", session_id: "s1", text: "check", created_at: 2 }]);
    importLegacy(state, bot, false);
    importLegacy(state, term, true);
    expect(state.items.map(x => [x.target, x.phase])).toEqual([["kami", "unknown"], ["s1", "unknown"]]);
    change(state.items, state.items[0], null);
    importLegacy(state, bot, false);
    importLegacy(state, term, true);
    expect(state.items.map(x => x.text)).toEqual(["check"]);
  });

  describe("a sensitive entry in an old queue", () => {
    afterEach(() => { vi.unstubAllGlobals(); });
    const sensitive = ["token", "synthetic"].join("=");
    const raw = JSON.stringify([
      { id: "a", session_id: "s1", text: "check", created_at: 1 },
      { id: "b", session_id: "s1", text: sensitive, created_at: 2 },
    ]);
    const importBoth = () => {
      const state = { items: [] as OutboxItem[], imported: [] as string[] };
      importLegacy(state, raw, true);
      return state;
    };

    it("imports the safe entry with its text and the sensitive one masked, once", () => {
      const state = importBoth();
      expect(state.items.map(x => [x.id, x.text === "check", "masked" in x])).toEqual([["local:a", true, false], ["local:b", false, true]]);
      expect(JSON.stringify(state)).not.toContain("synthetic");
      importLegacy(state, raw, true);
      expect(state.items).toHaveLength(2);
    });

    it("keeps only the sensitive original in the old key until its row is discarded", () => {
      const state = importBoth();
      const rest = keptLegacy(state.items, raw, true);
      expect(JSON.parse(rest ?? "[]").map((v: { id: string }) => v.id)).toEqual(["b"]);
      expect(keptLegacy(state.items, rest ?? "", true)).toBe(rest);
      const concurrent = JSON.stringify([
        ...JSON.parse(raw),
        { id: "c", session_id: "s1", text: "added meanwhile", created_at: 3 },
      ]);
      expect(JSON.parse(keptLegacy(state.items, concurrent, true, state.imported) ?? "[]").map((v: { id: string }) => v.id))
        .toEqual(["b", "c"]);
      change(state.items, state.items[1], null);
      expect(JSON.parse(keptLegacy(state.items, concurrent, true, state.imported) ?? "[]").map((v: { id: string }) => v.id))
        .toEqual(["c"]);
      expect(keptLegacy(state.items, raw, true, state.imported)).toBeNull();
      expect(keptLegacy(state.items, raw, true)).toBeNull();
      expect(keptLegacy(state.items, raw, false)).toBeNull();
    });

    it("copies the original from the old key and refuses when it is gone", () => {
      const store = new Map([["omher.term.queue.local.v1", raw]]);
      vi.stubGlobal("localStorage", { getItem: (key: string) => store.get(key) ?? null });
      const [safe, masked] = importBoth().items;
      expect(originalText(safe)).toBe("check");
      expect(originalText(masked)).toBe(sensitive);
      store.clear();
      expect(() => originalText(masked)).toThrow();
    });
  });

  it("imports more than 100 old entries without dropping any while refusing new appends until below 100", () => {
    const sensitive = ["token", "synthetic"].join("=");
    const entries = Array.from({ length: 105 }, (_, i) => ({
      id: "old-" + i,
      kind: "bot",
      target: "friren",
      text: i === 104 ? sensitive : "entry-" + i,
      createdAt: i,
    }));
    const raw = JSON.stringify(entries);
    const state = { items: [] as OutboxItem[], imported: [] as string[] };
    importLegacy(state, raw, false);
    expect(state.items).toHaveLength(105);
    expect(state.items[104]).toMatchObject({ kind: "legacy", masked: true });
    expect(JSON.stringify(state)).not.toContain("synthetic");
    expect(JSON.parse(keptLegacy(state.items, raw, false) ?? "[]").map((v: { id: string }) => v.id)).toEqual(["old-104"]);
    expect(() => append(state.items, makeItem(message))).toThrow(/full/i);
    for (let i = 0; i < 6; i++) expect(change(state.items, state.items[0], null)).toBe(true);
    expect(state.items).toHaveLength(99);
    append(state.items, makeItem(message));
    expect(state.items).toHaveLength(100);
  });

  it("rejects malformed old queue values with the storage error", () => {
    const badValues = [
      "[",
      "{}",
      "42",
      "[null]",
      JSON.stringify([{ id: "", kind: "bot", target: "kami", text: "hi", createdAt: 1 }]),
      JSON.stringify([{ id: "a", kind: "bot", target: "  ", text: "hi", createdAt: 1 }]),
      JSON.stringify([{ id: "a", kind: "bot", target: "kami", text: "   ", createdAt: 1 }]),
      JSON.stringify([{ id: "a", kind: "other", target: "kami", text: "hi", createdAt: 1 }]),
      JSON.stringify([{ id: "a", kind: "bot", target: "kami", text: "hi", createdAt: "1" }]),
    ];
    for (const bad of badValues) {
      const state = { items: [] as OutboxItem[], imported: [] as string[] };
      expect(() => importLegacy(state, bad, false), bad).toThrow();
    }
  });

  it("does not save recognized secret text and does not collapse draft edits back to the same words", () => {
    clearDrafts();
    const sensitive = ["token", "synthetic"].join("=");
    setDraft("kami", sensitive);
    const n = draftRevision("kami");
    setDraft("kami", "okay");
    setDraft("kami", sensitive);
    expect(draftRevision("kami")).toBeGreaterThan(n);
    expect(getDraft("kami")).toBe(sensitive);
    expect(allDrafts()).toEqual({});
    expect(() => append([], makeItem({ ...message, text: sensitive }))).toThrow();
    clearDrafts();
  });
});
