import { afterEach, describe, expect, it } from "vitest";
import {
  clampZoom,
  getUiZoom,
  readZoom,
  resetUiZoom,
  resetUiZoomForTest,
  setUiZoom,
  stepUiZoom,
  ZOOM_KEY,
  ZOOM_MAX,
  ZOOM_MIN,
} from "./zoom";

describe("UI zoom", () => {
  afterEach(() => {
    resetUiZoomForTest(1);
  });

  it("clamps finite values to [0.75, 1.25] rounded to two decimals", () => {
    expect(clampZoom(0.4)).toBe(ZOOM_MIN);
    expect(clampZoom(2.5)).toBe(ZOOM_MAX);
    expect(clampZoom(0.854)).toBe(0.85);
    expect(clampZoom(1)).toBe(1);
    expect(clampZoom(Number.NaN)).toBe(1);
    expect(clampZoom(Number.POSITIVE_INFINITY)).toBe(1);
  });

  it("reads stored zoom safely with fallback to 1", () => {
    expect(readZoom({ getItem: () => null })).toBe(1);
    expect(readZoom({ getItem: () => "0.85" })).toBe(0.85);
    expect(readZoom({ getItem: () => "0.2" })).toBe(ZOOM_MIN);
    expect(readZoom({ getItem: () => "not-a-number" })).toBe(1);
    expect(
      readZoom({
        getItem: (k) => (k === ZOOM_KEY ? "1.15" : null),
      }),
    ).toBe(1.15);
  });

  it("steps zoom by 5% and resets cleanly to 1", () => {
    expect(getUiZoom()).toBe(1);
    expect(stepUiZoom(-1)).toBe(0.95);
    expect(stepUiZoom(-1)).toBe(0.9);
    expect(stepUiZoom(1)).toBe(0.95);
    expect(setUiZoom(0.75)).toBe(0.75);
    expect(stepUiZoom(-1)).toBe(0.75);
    expect(setUiZoom(1.25)).toBe(1.25);
    expect(stepUiZoom(1)).toBe(1.25);
    expect(resetUiZoom()).toBe(1);
  });
});
