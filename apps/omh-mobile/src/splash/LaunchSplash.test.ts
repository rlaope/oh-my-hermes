import { describe, expect, it } from "vitest";
import { BLOOM_ALPHA, bloomAt, GLOW_FROM, glowAt } from "./LaunchSplash";
import { HERMES_SPLASH_COLORS, SPLASH_COLORS, TERM_THEME } from "../terminal/theme";

describe("splash colours", () => {
  it("leaves the omh splash as it was: no glow, no bloom", () => {
    expect(SPLASH_COLORS.glow).toBeUndefined();
    expect(SPLASH_COLORS.bloom).toBeUndefined();
    expect(SPLASH_COLORS.ramp).toEqual(["#6e5a9e", "#b79cff", "#f778ba", "#f5f2f8"]);
  });

  it("draws the Hermes splash in Hermes' gold, dim to bright, over the terminal's own background", () => {
    expect(HERMES_SPLASH_COLORS.ramp).toEqual(["#B8860B", "#CD7F32", "#FFBF00", "#FFD700", "#FFF8DC"]);
    expect(HERMES_SPLASH_COLORS.accent).toBe("#FFD700");
    expect(HERMES_SPLASH_COLORS.glow).toBeDefined();
    expect(HERMES_SPLASH_COLORS.bloom).toBeDefined();
    // the flight lands on the terminal: the same background, or the landing would show a seam
    expect(HERMES_SPLASH_COLORS.background).toBe(TERM_THEME.background);
    // dim to bright: each stop's luminance is above the one before
    const lum = (c: string) => {
      const n = parseInt(c.slice(1), 16);
      return 0.2126 * ((n >> 16) & 255) + 0.7152 * ((n >> 8) & 255) + 0.0722 * (n & 255);
    };
    const ls = HERMES_SPLASH_COLORS.ramp.map(lum);
    for (let i = 1; i < ls.length; i++) expect(ls[i]).toBeGreaterThan(ls[i - 1]);
  });
});

describe("glowAt", () => {
  it("lights only the brighter half of the ramp, strongest at the top", () => {
    expect(glowAt(0)).toBe(0);
    expect(glowAt(GLOW_FROM - 0.01)).toBe(0);
    expect(glowAt(1)).toBe(1);
    expect(glowAt(0.75)).toBeCloseTo(0.5);
  });

  it("is gone before a flying glyph scrambles and lands", () => {
    expect(glowAt(1, 0.15)).toBeCloseTo(0.5);
    expect(glowAt(1, 0.3)).toBe(0);
    expect(glowAt(1, 0.62)).toBe(0);
    expect(glowAt(1, 1)).toBe(0);
  });
});

describe("bloomAt", () => {
  it("grows in with the art and never goes past its ceiling (no flash)", () => {
    expect(bloomAt(0, 0).alpha).toBe(0);
    const grown = bloomAt(2, 0);
    expect(grown.alpha).toBeCloseTo(BLOOM_ALPHA);
    for (let m = 0; m <= 1; m += 0.05) {
      for (const t of [0.2, 1, 3]) expect(bloomAt(t, m).alpha).toBeLessThanOrEqual(BLOOM_ALPHA * 1.1);
    }
  });

  it("spreads past the screen's corners in the flight and is gone as the glyphs land", () => {
    const before = bloomAt(2, 0);
    const mid = bloomAt(2, 0.5);
    const end = bloomAt(2, 1);
    expect(mid.radius).toBeGreaterThan(before.radius);
    expect(end.radius).toBeGreaterThan(1);
    expect(end.alpha).toBe(0);
  });
});
