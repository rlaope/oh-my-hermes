import { describe, expect, it, vi } from "vitest";
import type { LoginManager, SavedLogin } from "../../lib/protocol";
import { en } from "../../i18n/en";
import { createStore, type BridgeLike } from "../../state/store";
import { changes, failText, looksLike, managerText, siteOf, twin } from "./vault";

const row: SavedLogin = { id: "vault_1", origin: "https://github.com", host: "github.com", label: "github.com", identifier: "me@example.com", has_otp: true, revision: 2 };

describe("the address a login is saved for", () => {
  it.each([
    ["github.com", "https://github.com"],
    [" https://GitHub.com/login?x=1 ", "https://github.com"],
    ["http://localhost:3000/a", "http://localhost:3000"],
    ["http://127.0.0.1", "http://127.0.0.1"],
    ["\u0430pple.com", "https://xn--pple-43d.com"],
  ])("%s", (typed, origin) => expect(siteOf(typed)?.origin).toBe(origin));

  it.each(["", "http://github.com", "http://localhost.evil.com", "http://127.0.0.1.evil.com", "https://me@github.com", "https://a.com\\@b.com", "ftp://a.com", "javascript:alert(1)", "a b.com"])(
    "refuses %j",
    (typed) => expect(siteOf(typed)).toBeNull(),
  );

  it("names what a look-alike was typed as, and nothing for a plain one", () => {
    expect(looksLike("https://\u0430pple.com/x", "xn--pple-43d.com")).toBe("\u0430pple.com");
    expect(looksLike("apple.com", "apple.com")).toBe("");
  });
});

describe("an edit", () => {
  it("sends only what changed, and says when the login is for somewhere else", () => {
    expect(changes(row, "https://github.com/settings", " me@example.com ")).toEqual({ out: {}, moved: false });
    expect(changes(row, "gitlab.com", "me@example.com")).toEqual({ out: { address: "gitlab.com" }, moved: true });
    expect(changes(row, "github.com", "you")).toEqual({ out: { identifier: "you" }, moved: true });
  });
  it("finds another login for the same site and username, not itself", () => {
    expect(twin([row], "github.com/x", "ME@example.com")).toBe(row);
    expect(twin([row], "github.com", "me@example.com", row.id)).toBeUndefined();
    expect(twin([row], "gitlab.com", "me@example.com")).toBeUndefined();
  });
});

it("a manager's line, and a failure's words, for every state and code", () => {
  const m = (o: Partial<LoginManager>): LoginManager => ({ id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: true, items: 3, ...o });
  expect([m({ installed: false }), m({ enabled: false }), m({ unlocked: false }), m({ items: null }), m({})].map(managerText)).toEqual(["vl.m.missing", "vl.m.off", "vl.m.locked", "vl.m.open", "vl.m.openN"]);
  for (const code of ["not_sent", "unknown", "changed", "bad_otp", "something new"]) expect(en[failText(code)]).toBeTruthy();
});

it("a call is sent once, and a failure keeps its code but none of its words", async () => {
  const sent = vi.fn();
  const bridge = { connect: async () => {}, onAny: () => () => {}, onStatus: () => () => {}, request: sent } as unknown as BridgeLike;
  const ask = () => createStore(bridge).actions.vault("logins.add", { bot: "a", address: "a.com", identifier: "me", password: "made-up" }).catch((e) => ({ code: e.code, text: String(e) }));
  for (const [error, code] of [
    [{ code: "refused", message: "made-up" }, "refused"],
    [{ code: "disconnected", message: "made-up" }, "unknown"],
    [{ code: "disconnected", message: "made-up", sent: false }, "not_sent"],
    [new Error("made-up"), "unknown"],
  ] as const) {
    sent.mockReset().mockRejectedValue(error);
    const got = await ask();
    expect(got).toMatchObject({ code });
    expect(JSON.stringify(got)).not.toContain("made-up");
    expect(sent).toHaveBeenCalledTimes(1);
  }
});
