import { describe, expect, it } from "vitest";
import { clampSplit, openBotRoom, readSplit, SPLIT_MIN, splitMin } from "./SideSplit";
import { CUE_PX } from "./edgeFade";

describe("BOTS | TERMINALS split", () => {
  it("is BOTS' share of the two regions, each at least the minimum", () => {
    expect(clampSplit(600, 300)).toBe(0.5);
    expect(clampSplit(600, 400)).toBeCloseTo(400 / 600);
    expect(clampSplit(600, 20)).toBe(SPLIT_MIN / 600);
    expect(clampSplit(600, 590)).toBe((600 - SPLIT_MIN) / 600);
  });
  it("splits evenly when there is no room for both minimums", () => {
    expect(clampSplit(200, 30)).toBe(0.5);
    expect(clampSplit(0, 30)).toBe(0.5);
  });
  it("reads only a share between 0 and 1; anything else is auto", () => {
    expect(readSplit("0.42")).toBe(0.42);
    for (const raw of [null, "", "x", "0", "1", "-0.2", "3"]) expect(readSplit(raw)).toBeNull();
  });
  it("keeps each region SPLIT_MIN, or half of a room too low for both", () => {
    expect(splitMin(600)).toBe(SPLIT_MIN);
    expect(splitMin(177)).toBe(88);
    expect(splitMin(-20)).toBe(0);
  });

  it("a saved share keeps room for the open bot's row and its first threads, never past TERMINALS' minimum", () => {
    // head 24 + bot row and three thread rows 150 + the chevron's band
    expect(openBotRoom(24, 150, 700)).toBe(24 + 150 + CUE_PX);
    expect(openBotRoom(24, 150, 250)).toBe(250 - SPLIT_MIN);
    expect(openBotRoom(24, 0, 700)).toBe(0);
  });
});
