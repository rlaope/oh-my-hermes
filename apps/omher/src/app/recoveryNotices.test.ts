import { expect, it } from "vitest";
import { addTarget, type Targets } from "./recoveryNotices";

it("keeps the original label, separates panes from sessions and bounds a burst without silently dropping it", () => {
  let queue: Targets = [];
  for (let i = 1; i <= 127; i++) queue = addTarget(queue, { key: "s" + i, name: "shared" });
  queue = addTarget(queue, { key: 1, name: "shared" });
  expect(queue).toHaveLength(128);
  expect(addTarget(queue, { key: "s1", name: "changed" })).toBe(queue);
  expect(queue[0]).toEqual({ key: "s1", name: "shared" });
  const overflow = addTarget(queue, { key: 2, name: "other pane" });
  expect(overflow).toEqual([...queue, undefined]);
  expect(addTarget(overflow, { key: 3, name: "more" })).toBe(overflow);
  expect(addTarget(overflow)).toBe(overflow);
});
