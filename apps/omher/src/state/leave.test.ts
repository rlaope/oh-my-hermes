import { afterEach, describe, expect, it, vi } from "vitest";
import { heldBack, holdLeave } from "./leave";

let release = () => {};
afterEach(() => release());

describe("leaving a page with typed text", () => {
  it("goes on when nothing holds the page, and after the form let go", () => {
    expect(heldBack(() => {})).toBe(false);
    release = holdLeave(() => true);
    expect(heldBack(() => {})).toBe(true);
    release();
    expect(heldBack(() => {})).toBe(false);
  });
  it("hands over what waits for the yes, and an old form's release does not free a new one", () => {
    const old = holdLeave(() => false);
    const waits: (() => void)[] = [];
    release = holdLeave((go) => waits.push(go) > 0);
    old();
    const go = vi.fn();
    expect(heldBack(go)).toBe(true);
    expect(go).not.toHaveBeenCalled();
    waits[0]();
    expect(go).toHaveBeenCalledOnce();
  });
});
