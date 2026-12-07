import { expect, it } from "vitest";
import { popoverPosition } from "./popoverPosition";
it("flips at the top, clamps at the right, and bounds a tall list at the bottom", () => {
  expect(popoverPosition({ left: 370, top: 10, bottom: 30 }, 300, 200, { width: 375, height: 600 }, "top"))
    .toEqual({ left: 67, top: 36, maxHeight: 320 });
  expect(popoverPosition({ left: 10, top: 560, bottom: 580 }, 300, 900, { width: 375, height: 600 }, "top"))
    .toEqual({ left: 10, top: 234, maxHeight: 320 });
});
