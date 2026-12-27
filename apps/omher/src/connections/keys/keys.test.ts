import { describe, expect, it } from "vitest";
import type { KeyProvider } from "../../lib/protocol";
import { keyFailed, keyFits, seenOf, siteText, whereText } from "./keys";

const row = (x: Partial<KeyProvider>): KeyProvider => ({ id: "p", name: "Prov", saved: false, locked: false, shared: [], address: "default", sites: [{ origin: "https://a.example", host: "a.example" }], ...x });

describe("model keys", () => {
  it("takes a key only as Hermes would keep it", () => {
    for (const ok of ["sk-made_up.1", "a#$'\"\\z", "x".repeat(4096)]) expect(keyFits(ok)).toBe(true);
    for (const bad of ["", "a b", "a\tb", "a\nb", "k\u00e9y", "a\u200bb", "a${b}", "x".repeat(4097)]) expect(keyFits(bad)).toBe(false);
  });
  it("names an address that is not the provider's own, one that cannot be told, http and look-alike letters", () => {
    expect(whereText(row({}), "Kami")).toContain("the address of Prov");
    expect(whereText(row({ address: "other" }), "Kami")).toMatch(/settings of Kami send it to a\.example/);
    expect(whereText(row({ address: "unknown" }), "Kami")).toMatch(/cannot tell.*a\.example/);
    expect(whereText(row({ address: "unknown", sites: [] }), "Kami")).toContain("Check the settings");
    expect(siteText({ origin: "http://a.example", host: "a.example" })).toBe("http://a.example");
    expect(siteText({ origin: "https://xn--pple-43d.com", host: "xn--pple-43d.com", reads_as: "\u0430pple.com" })).toBe("xn--pple-43d.com (\u0430pple.com)");
    expect(seenOf(row({ address: "other" }))).toEqual(["other", "https://a.example"]);
  });
  it("says that nothing changed only for the failures it knows", () => {
    expect(keyFailed("refused").kind).toBe("nothing");
    expect(keyFailed("changed").kind).toBe("changed");
    for (const code of ["unknown", "timeout", "failed", "toString", "constructor"]) expect(keyFailed(code).kind).toBe("unknown");
  });
});
