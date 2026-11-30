import { describe, expect, it } from "vitest";
import { faceOf, isFaceId, LEGACY_POOL, legacyFace, newFace, POOL, seedFaces } from "./Avatar";

// What `avatarFor` gave these 20 names before the ten new faces (the four-face name hash, computed on the base
// commit's Avatar.tsx and written out here): every one keeps it after the upgrade.
const BEFORE: Record<string, string> = {
  kami: "blob", friren: "ghost", default: "mochi", hermes: "mochi", "omh-tui": "ghost", rfaon: "blob", rfaoff: "mochi",
  "h2h5-dsv4-omn": "mochi", "h2h5-glm-van": "blob", "h2h5-kimi-omn": "star", "h2h5-sol62-van": "blob", "pr-bot": "blob",
  "mail-bot": "ghost", research: "star", writer: "star", ops: "mochi", bot01: "blob", bot02: "ghost", "nova-x": "star",
  "9to5_bot": "ghost",
};

describe("built-in faces", () => {
  it("are the four old faces, then the ten new ones, fourteen in all", () => {
    expect(POOL).toHaveLength(14);
    expect(POOL.slice(0, 4)).toEqual([...LEGACY_POOL]);
    expect(POOL.slice(4)).toEqual(["drop", "bean", "mushroom", "pebble", "kitty", "pudding", "cloud", "tangerine", "dumpling", "antenna"]);
    expect(new Set(POOL).size).toBe(14);
  });

  it("20 bots that existed before the upgrade keep their old face", () => {
    const names = Object.keys(BEFORE);
    expect(names).toHaveLength(20);
    for (const n of names) expect(legacyFace(n), n).toBe(BEFORE[n]);
    // the first run of this version sees them all in the bot list and writes each down with its old face
    const seed = seedFaces(null, names);
    for (const n of names) expect(faceOf(n, seed), n).toBe(BEFORE[n]);
    // and they keep it after more bots arrive, through a JSON round trip of the stored seed
    const later = JSON.parse(JSON.stringify(seedFaces(seed, ["brand-new", "another"])));
    for (const n of names) expect(faceOf(n, later), n).toBe(BEFORE[n]);
    // before the first bot list (no seed): still the old face
    for (const n of names) expect(faceOf(n, null), n).toBe(BEFORE[n]);
  });

  it("a bot first seen after the upgrade gets one of all fourteen, and the new faces do get picked", () => {
    const seed = seedFaces(null, ["kami"]);
    const fresh = Array.from({ length: 60 }, (_, i) => `new-bot-${i}`);
    const after = seedFaces(seed, fresh);
    for (const n of fresh) {
      expect(after[n]).toBe(newFace(n));
      expect(isFaceId(after[n])).toBe(true);
    }
    expect(fresh.some((n) => !(LEGACY_POOL as readonly string[]).includes(after[n]))).toBe(true);
    // known names keep their fixed face either way
    expect(newFace("kami")).toBe("blob");
    expect(isFaceId("nope")).toBe(false);
  });
});
