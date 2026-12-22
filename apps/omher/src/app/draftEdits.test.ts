import { afterEach, expect, it, vi } from "vitest";
import { DRAFT_PREFIX, readDraftEdits, saveDraftEdits, type HeldOffsets } from "./draftEdits";
import { saveDraft } from "./drafts";

afterEach(() => vi.unstubAllGlobals());

function storage() {
  const values = new Map<string, string>();
  const write = vi.fn((key: string, value: string) => { values.set(key, value); });
  vi.stubGlobal("localStorage", {
    get length() { return values.size; },
    key: (i: number) => [...values.keys()][i] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: write,
  });
  return { values, write };
}

it("two stale snapshots cannot erase another conversation's edit or restore a deletion", () => {
  const { write } = storage();
  const bots = ["first", "remote:second"];
  const old = { first: "erase", "fold:remote:second:thread": "prior" };
  const long = saveDraft("새 글🙂".repeat(120_000));
  const b = { ...old, "fold:remote:second:thread": long, "agent:s1": "local session" };
  const a = { "fold:remote:second:thread": "prior" };
  expect(saveDraftEdits({ ...old }, a, bots)).toBe(true);
  expect(saveDraftEdits({ ...old }, b, bots)).toBe(true);
  expect(write).toHaveBeenCalledTimes(2);
  expect(readDraftEdits(a)).toEqual({ "fold:remote:second:thread": long });
  expect(readDraftEdits(b)).toEqual({ "fold:remote:second:thread": long, "agent:s1": "local session" });
});

it("a removed bot leaves no text that a new bot of the same name can pick up", () => {
  const { values } = storage();
  expect(saveDraftEdits({}, { old: "mine" }, ["old"])).toBe(true);
  expect(saveDraftEdits({ old: "mine" }, {}, ["other"])).toBe(true);
  expect(readDraftEdits({})).toEqual({});
  expect(values.get(DRAFT_PREFIX + "old")).not.toContain("mine");
});

it("an explicit peer removal can clear its copy even with no local bots", () => {
  storage();
  const before = { "build:mini": "peer", local: "local" };
  expect(saveDraftEdits({}, before, ["build:mini", "local"])).toBe(true);
  expect(saveDraftEdits(before, {}, [])).toBe(true);
  expect(readDraftEdits({})).toEqual({ local: "local" });
});

it("a rejected key can be retried without overwriting a later edit to a different bot", () => {
  const { write } = storage();
  const bots = ["a", "b"];
  const before = {};
  const pair = { a: "one", b: "two" };
  write.mockImplementationOnce(() => { throw new Error("quota"); });
  expect(saveDraftEdits(before, pair, bots)).toBe(false);
  expect(readDraftEdits({})).toEqual({ b: "two" });
  expect(saveDraftEdits({ b: "two" }, { b: "newer" }, bots)).toBe(true);
  expect(saveDraftEdits(before, pair, bots)).toBe(true);
  expect(readDraftEdits({})).toEqual({ a: "one", b: "newer" });
});

it("binds a queued row to just its own draft even when queuing leaves the text unchanged", () => {
  const { values, write } = storage();
  const bots = ["kami"];
  const draft = { kami: "검토" };
  const before = {};
  const id = "a".repeat(32);
  const offsets = { before: new Map(), local: new Map([["kami", { [id]: 0 }]]) };
  expect(saveDraftEdits(before, draft, bots)).toBe(true);
  expect(saveDraftEdits(before, draft, bots, undefined, offsets)).toBe(true);
  const reload: HeldOffsets = new Map();
  expect(readDraftEdits({}, reload)).toEqual(draft);
  expect(reload).toEqual(offsets.local);
  expect(saveDraftEdits(before, draft, bots, undefined, offsets)).toBe(true);
  expect(write).toHaveBeenCalledTimes(2);

  const other = { kami: "검토\n다른 탭" };
  expect(saveDraftEdits({ ...draft }, other, bots)).toBe(true);
  expect(saveDraftEdits(before, draft, bots, undefined, offsets)).toBe(true);
  const changed: HeldOffsets = new Map();
  expect(readDraftEdits(draft, changed)).toEqual(other);
  expect(changed.size).toBe(0);
  expect(values.get(DRAFT_PREFIX + "kami")).toBe(JSON.stringify(other.kami));
});

it("keeps a large draft in bounded chunks with one copy of the text per edit", () => {
  const { values } = storage();
  const draft = { kami: saveDraft("검토\n" + "한".repeat(430_000)) };
  const offsets = { before: new Map(), local: new Map([["kami", { ["b".repeat(32)]: 0 }]]) };
  expect(saveDraftEdits({}, draft, ["kami"], undefined, offsets)).toBe(true);
  const reload: HeldOffsets = new Map();
  expect(readDraftEdits({}, reload)).toEqual(draft);
  expect(reload).toEqual(offsets.local);
  expect(values.get(DRAFT_PREFIX + "kami")!.length).toBeLessThan(JSON.stringify(draft.kami).length + 100);
});
