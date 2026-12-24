import { describe, expect, it } from "vitest";
import { wasThere, type Place } from "./settled";

const at = (since: number, top: number): Place => ({ since, left: 0, top, right: 100, bottom: 30 + top });

describe("a press counts only on a button that already stood there", () => {
  it("not in the half second after it appeared", () => {
    expect(wasThere([at(1000, 0)], 1200, { x: 50, y: 10 })).toBe(false);
    expect(wasThere([at(1000, 0)], 1500, { x: 50, y: 10 })).toBe(true);
  });
  it("not when it moved under the pointer just now", () => {
    expect(wasThere([at(0, 200), at(1000, 0)], 1300, { x: 50, y: 10 })).toBe(false);
    expect(wasThere([at(0, 200), at(1000, 0)], 1600, { x: 50, y: 10 })).toBe(true);
  });
  it("a small shift that never left the pointer does not stop it", () => {
    expect(wasThere([at(0, 8), at(1000, 0)], 1100, { x: 50, y: 15 })).toBe(true);
  });
  it("a key press asks only for its age", () => {
    expect(wasThere([at(0, 200), at(1000, 0)], 1100, null)).toBe(true);
    expect(wasThere([at(1000, 0)], 1100, null)).toBe(false);
    expect(wasThere([], 1100, null)).toBe(false);
  });
});
