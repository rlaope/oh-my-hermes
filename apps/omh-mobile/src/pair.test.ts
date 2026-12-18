import { describe, expect, it } from "vitest";
import { pairCommand, shellQuote } from "./pair";

describe("the pair command", () => {
  it("quotes the key line as one shell word", () => {
    expect(pairCommand("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAVq omh-mobile\n")).toBe(
      "omh mobile pair --allow-interactive 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAVq omh-mobile'",
    );
  });
  it("survives a quote in the text", () => {
    expect(shellQuote("it's")).toBe(`'it'\\''s'`);
    expect(shellQuote("")).toBe("''");
  });
});
