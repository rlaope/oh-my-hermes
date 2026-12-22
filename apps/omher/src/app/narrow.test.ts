// What closes the drawer on a phone: choosing a place to go, never unfolding or editing in place.
import { describe, expect, it } from "vitest";
import { DRAWER_GOES, NARROW_QUERY } from "./narrow";

describe("the narrow window", () => {
  it("is a phone's width, under the Tauri window's 900px minimum", () => {
    expect(NARROW_QUERY).toBe("(max-width: 699px)");
  });
  it("names the places a choice in the drawer goes to", () => {
    for (const sel of ["button.bot", "button.th-open", "button.ss-open", "[data-testid^='nav-']"]) expect(DRAWER_GOES).toContain(sel);
  });
});
