import { describe, expect, it } from "vitest";
import type { KeyProvider } from "../../lib/protocol";
import { goesText, hasKey, keyFailed, keyFits, plainWay, seenOf, siteText, staysText, wayText, whereText } from "./keys";

const row = (x: Partial<KeyProvider>): KeyProvider => ({ id: "p", name: "Prov", saved: false, store: false, others: [], pointed: [], locked: false, shared: [], address: "default", sites: [{ origin: "https://a.example", host: "a.example" }], also: [], unclear: "", ...x });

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
  it("names every further address, sends them along, and says when one cannot be told", () => {
    const also = [{ origin: "https://b.example", host: "b.example" }, { origin: "http://127.0.0.1:9", host: "127.0.0.1" }];
    expect(plainWay(row({}))).toBe(true);
    expect(plainWay(row({ also }))).toBe(false);
    expect(goesText(row({ also }), "Kami")).toMatch(/the address of Prov\.\nAlso found in the settings of Kami: the key can go to b\.example, http:\/\/127\.0\.0\.1:9 too\./);
    expect(seenOf(row({ also }))).toEqual(["default", "https://a.example", "https://b.example", "http://127.0.0.1:9"]);
    expect(plainWay(row({ unclear: "terminal.env_passthrough" }))).toBe(false);
    expect(goesText(row({ unclear: "terminal.env_passthrough" }), "Kami")).toMatch(/“terminal\.env_passthrough” in the settings of Kami.*saves no key here/s);
  });
  it("says how to go on when no key is saved here, and that a saved one would stay in use", () => {
    const unclear = "mcp_servers.x.env";
    expect(wayText(row({ saved: true }), "kami")).toBe("");
    expect(wayText(row({ unclear }), "kami")).toMatch(/:\nhermes -p kami auth add p --type api-key$/);
    for (const has of [{ saved: true }, { store: true }]) expect(wayText(row({ unclear, ...has }), "kami")).toMatch(/--type api-key\nRemove the saved key here first/);
  });
  it("names the keys a save leaves in place", () => {
    expect(staysText(row({ saved: true }))).toBe("");
    expect(staysText(row({ others: ["A_TOKEN", "B_TOKEN"] }))).toMatch(/A_TOKEN, B_TOKEN.*may use it instead.*Remove takes all of them away/);
    expect(staysText(row({ pointed: ["FOO"] }))).toMatch(/FOO is also set for Prov/);
    expect(staysText(row({ store: true }))).toContain("sign-in store");
    expect([row({}), row({ store: true }), row({ saved: true }), row({ pointed: ["FOO"] })].map(hasKey)).toEqual([false, true, true, false]);
  });
  it("says that nothing changed only for the failures it knows", () => {
    expect(keyFailed("refused").kind).toBe("nothing");
    for (const code of ["changed", "unclear", "nothing", "not_found"]) expect(keyFailed(code).kind).toBe("changed");
    for (const code of ["unknown", "timeout", "failed", "toString", "constructor"]) expect(keyFailed(code).kind).toBe("unknown");
  });
});
