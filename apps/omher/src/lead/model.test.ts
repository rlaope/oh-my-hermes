import { expect, it } from "vitest";
import { anchor, bucketUpdates, spaceKey, shouldNotify } from "./model";
import { DEFAULT_LEAD } from "../layout/layoutConfig";

it("pins explicitly, falls back locally, and never persists a folder", () => {
  const bots = [{ name: "desk:remote", host: {} }, { name: "coder" }, { name: "default" }];
  expect(anchor(bots, "missing")).toBe("default");
  expect(anchor(bots.slice(0, 2))).toBe("coder");
  expect(anchor(bots, "desk:remote")).toBe("desk:remote");
  expect(spaceKey("folder:/tmp/work")).toMatch(/^[a-z0-9_-]+$/);
  expect(spaceKey("folder:/tmp/work")).not.toBe(spaceKey("folder:/tmp/other"));
});

it("groups ordered completions only between human turns", () => {
  const items = [{ id: "one", ts: 2, kind: "user" }, { id: "two", ts: 4, kind: "assistant" }, { id: "three", ts: 7, kind: "user" }];
  const updates = [9, 1, 3, 5].map(ts => ({ ts }));
  const groups = bucketUpdates(items, updates);
  expect(groups.get("one")).toEqual([{ ts: 1 }]);
  expect(groups.get("three")).toEqual([{ ts: 3 }, { ts: 5 }]);
  expect(groups.get(null)).toEqual([{ ts: 9 }]);
});

it("only filters routine notices, not errors or decisions", () => {
  const p = { ...DEFAULT_LEAD, untrackedBots: ["quiet"] };
  expect(shouldNotify(p, "lead", "lead", false, false)).toBe(true);
  expect(shouldNotify(p, "lead", "lead", true, false)).toBe(false);
  expect(shouldNotify(p, "lead", "quiet", true, true)).toBe(true);
  expect(shouldNotify({ ...p, quietThreadToasts: false }, "lead", "quiet", true, false)).toBe(false);
  expect(shouldNotify({ ...p, quietThreadToasts: false }, "lead", "other", true, false)).toBe(true);
});
