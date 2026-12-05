import { describe, expect, it } from "vitest";
import { BUILTIN, builtins, choose, DEFAULT_ID, filterCharacters, isGlb, nameFromFile, ownId, ownKey } from "./characters";
import { parsePrefs } from "./prefs";

const shipped = builtins("/");
const list = [
  ...shipped,
  { id: ownId(1), name: "Kami", url: null },
  { id: ownId(2), name: "하루 겨울", url: null },
  { id: ownId(3), name: "夕暮ミナ", url: null },
  { id: ownId(4), name: "Ｎｏｖａ", url: null },
];
const names = (q: string) => filterCharacters(list, q).map((c) => c.name);

describe("characters", () => {
  it("ships Nous beside the page, under the page's base, as the default", () => {
    expect(DEFAULT_ID).toBe("nous");
    expect(builtins("/app/")[0]).toEqual({ id: "nous", name: "Nous", url: "/app/her/nous.vrm" });
    for (const c of builtins("/app/")) expect(c.url).toBe(`/app/her/${c.id}.vrm`);
    expect(new Set(BUILTIN.map((b) => b.id)).size).toBe(BUILTIN.length);
  });

  it("finds by any part of the name, without case, and lists all for an empty search", () => {
    expect(names("")).toEqual(list.map((c) => c.name));
    expect(names("   ")).toEqual(list.map((c) => c.name));
    expect(names("NOU")).toEqual(["Nous"]);
    expect(names("aM")).toEqual(list.filter((c) => c.name.toLowerCase().includes("am")).map((c) => c.name));
    expect(names("am").length).toBeGreaterThan(0);
    expect(names("zzz")).toEqual([]);
  });

  it("finds Korean and Japanese names, also typed decomposed or in full-width letters, and every word of the search", () => {
    expect(names("하루")).toEqual(["하루 겨울"]);
    expect(names("하루".normalize("NFD"))).toEqual(["하루 겨울"]);
    expect(names("겨울 하루")).toEqual(["하루 겨울"]);
    expect(names("ミナ")).toEqual(["夕暮ミナ"]);
    expect(names("ﾐﾅ")).toEqual(["夕暮ミナ"]);
    expect(names("nova")).toEqual(["Ｎｏｖａ"]);
  });

  it("names an added file by its file name, composed, without the folder or .vrm", () => {
    expect(nameFromFile("Kami.vrm")).toBe("Kami");
    expect(nameFromFile("C:\\models\\My Girl.VRM")).toBe("My Girl");
    expect(nameFromFile("/Users/a/하루.vrm".normalize("NFD"))).toBe("하루");
    expect(nameFromFile(".vrm")).toBe(".vrm");
  });

  it("tells an own file's id from a shipped one", () => {
    expect(ownKey(ownId(7))).toBe(7);
    expect(ownKey("nous")).toBeNull();
    expect(ownKey("own:")).toBeNull();
    expect(ownKey("own:-1")).toBeNull();
    expect(ownKey("own:1.5")).toBeNull();
  });

  it("knows a binary glTF by its first bytes", () => {
    expect(isGlb(new TextEncoder().encode("glTF\u0002"))).toBe(true);
    expect(isGlb(new TextEncoder().encode("{\"asset\""))).toBe(false);
    expect(isGlb(new Uint8Array([0x67, 0x6c]))).toBe(false);
  });
});

describe("the chosen character", () => {
  it("is the shipped one until the person picks", () => {
    expect(choose(parsePrefs(null), shipped)).toEqual({ kind: "builtin", id: "nous", url: "/her/nous.vrm" });
  });

  it("is the picked one, shipped or own, and survives being saved and read back", () => {
    expect(choose(parsePrefs(JSON.stringify({ character: "nous" })), shipped)).toEqual({ kind: "builtin", id: "nous", url: "/her/nous.vrm" });
    expect(choose(parsePrefs(JSON.stringify({ character: "own:3" })), shipped)).toEqual({ kind: "own", id: "own:3", key: 3 });
  });

  it("reads an older version's model address while nothing is picked, and a pick wins over it", () => {
    expect(choose(parsePrefs(JSON.stringify({ model: "/her/mine.vrm" })), shipped)).toEqual({ kind: "url", url: "/her/mine.vrm" });
    expect(choose(parsePrefs(JSON.stringify({ model: "/her/mine.vrm", character: "own:2" })), shipped)).toEqual({ kind: "own", id: "own:2", key: 2 });
  });

  it("is the shipped one for an id that names nothing (a shipped character since taken out)", () => {
    expect(choose(parsePrefs(JSON.stringify({ character: "gone" })), shipped)).toEqual({ kind: "builtin", id: "nous", url: "/her/nous.vrm" });
    expect(choose(parsePrefs(JSON.stringify({ character: "gone", model: "/her/mine.vrm" })), shipped).kind).toBe("builtin");
    expect(choose(parsePrefs(JSON.stringify({ character: 5 })), shipped)).toEqual({ kind: "builtin", id: "nous", url: "/her/nous.vrm" });
  });
});
