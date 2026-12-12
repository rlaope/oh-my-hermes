import { describe, expect, it } from "vitest";
import { agoText, batteryTone, bytesText, countText, DASH, loadRatio, loadText, osText, pctText, powerText, progressText, ratio, show, uptimeText, usageText } from "./format";

describe("null is a dash, never zero", () => {
  it("show", () => {
    expect(show(null)).toBe(DASH);
    expect(show(undefined)).toBe(DASH);
    expect(show("")).toBe(DASH);
    expect(show(0)).toBe("0");
    expect(show(false)).toBe("no");
    expect(show("studio")).toBe("studio");
  });
  it("numbers", () => {
    expect(bytesText(null)).toBe(DASH);
    expect(uptimeText(null)).toBe(DASH);
    expect(loadText(null)).toBe(DASH);
    expect(countText(null)).toBe(DASH);
    expect(countText(0)).toBe("0");
    expect(pctText(null)).toBe(DASH);
    expect(progressText(null, null)).toBe(DASH);
    expect(progressText(3, null)).toBe(`3 / ${DASH}`);
    expect(usageText(null, null)).toBe(DASH);
    expect(osText(null, null, null)).toBe(DASH);
  });
});

describe("bytes to a share", () => {
  it("ratio", () => {
    expect(ratio(20_000_000_000, 34_359_738_368)).toBeCloseTo(0.582, 3);
    expect(ratio(null, 100)).toBeNull();
    expect(ratio(10, null)).toBeNull();
    expect(ratio(10, 0)).toBeNull();
    expect(ratio(200, 100)).toBe(1);
    expect(ratio(0, 100)).toBe(0);
  });
  it("percent text", () => {
    expect(pctText(ratio(500_000_000_000, 994_662_584_320))).toBe("50%");
    expect(pctText(0)).toBe("0%");
  });
  it("bytes text", () => {
    expect(bytesText(0)).toBe("0 B");
    expect(bytesText(34_359_738_368)).toBe("34.4 GB");
    expect(bytesText(994_662_584_320)).toBe("995 GB");
    expect(bytesText(1_500_000_000_000)).toBe("1.5 TB");
    expect(usageText(20_000_000_000, 34_359_738_368)).toBe("20.0 GB of 34.4 GB");
  });
  it("load per core", () => {
    expect(loadRatio(2.1, 12)).toBeCloseTo(0.175, 3);
    expect(loadRatio(2.1, null)).toBeNull();
    expect(loadText(2.1)).toBe("2.10");
  });
});

describe("time", () => {
  it("uptime", () => {
    expect(uptimeText(86400)).toBe("1d 0h");
    expect(uptimeText(3 * 3600 + 12 * 60)).toBe("3h 12m");
    expect(uptimeText(59)).toBe("0m");
  });
  it("ago", () => {
    expect(agoText(null, 0)).toBe(DASH);
    expect(agoText(1000, 3000)).toBe("just now");
    expect(agoText(0, 42_000)).toBe("42 s ago");
    expect(agoText(0, 3 * 60_000)).toBe("3 min ago");
  });
  it("os", () => {
    expect(osText("darwin", "25.6.0", "arm64")).toBe("macOS · 25.6.0 · arm64");
    expect(osText("freebsd", null, null)).toBe("freebsd");
  });
});

describe("battery", () => {
  it("on the charger but not charging is on power, not on battery", () => {
    // macOS "charged" / "AC attached", Linux "full" / "not charging"
    expect(powerText(false, "ac")).toBe("on power");
    expect(batteryTone(5, false, "ac")).toBeUndefined();
  });
  it("charging and on battery", () => {
    expect(powerText(true, "ac")).toBe("charging");
    expect(powerText(false, "battery")).toBe("on battery");
    expect(powerText(false, "ups")).toBe("on UPS");
    expect(powerText(null, "ac")).toBe("on power");
    expect(powerText(null, "battery")).toBe("on battery");
    expect(batteryTone(5, false, "ups")).toBeUndefined();
    expect(batteryTone(5, false, "battery")).toBe("bad");
    expect(batteryTone(15, false, "battery")).toBe("warn");
    expect(batteryTone(50, false, "battery")).toBeUndefined();
    expect(batteryTone(5, true, "battery")).toBeUndefined();
  });
  it("an unknown source is a dash and never a warning", () => {
    expect(powerText(false, null)).toBe(DASH);
    expect(powerText(null, null)).toBe(DASH);
    expect(powerText(undefined, undefined)).toBe(DASH);
    expect(powerText(false, "solar")).toBe(DASH);
    expect(batteryTone(5, false, null)).toBeUndefined();
    expect(batteryTone(null, false, "battery")).toBeUndefined();
  });
});
