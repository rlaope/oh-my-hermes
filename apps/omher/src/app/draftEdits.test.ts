import { afterEach, expect, it, vi } from "vitest";
import { DRAFT_PREFIX, readDraftEdits, saveDraftEdits } from "./draftEdits";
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

it("keeps a large draft in bounded chunks", () => {
  storage();
  const draft = { kami: saveDraft("검토\n" + "한".repeat(430_000)) };
  expect(saveDraftEdits({}, draft, ["kami"])).toBe(true);
  expect(readDraftEdits({})).toEqual(draft);
});
