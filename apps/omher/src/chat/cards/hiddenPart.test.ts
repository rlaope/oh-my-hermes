import { describe, expect, it } from "vitest";
import { HIDDEN_PART } from "./hiddenPart";

describe("the marks of a hidden part", () => {
  // what redact_approval_display of Hermes v1.0.8 and v1.1.0 makes of these, and omher's own mask
  it.each([
    ["API_TOKEN=x;evilstep", "chmod 777 notes; API_TOKEN=***"],
    ["a long value, its middle left out", "API_TOKEN=x;evil...step ls"],
    ["a long value with blanks", 'x --token "ab; rm...f ~/"'],
    ["a key in a URL", "git clone https://***@e.io/r"],
    ["a phone number", "echo +8210****5678"],
    ["a private key", "echo '[REDACTED PRIVATE KEY]' > k"],
    ["a key as a file shows it", "echo «redacted:ghp_…»"],
    ["a stored secret", "echo «redacted-vault-secret»"],
    ["a tool call Hermes cut", 'terminal {"command": "echo a… (4210 chars)'],
    ["omher's mask", "secret=••••|sh"],
  ])("%s", (_what, shown) => expect(HIDDEN_PART.test(shown)).toBe(true));

  it.each(["rm -rf ./build", "TOKEN=$(gh auth token) npm publish", "echo loading...", "rm -rf build/**/*.o", "cat ../../a.txt", "echo wait… (3 files)"])(
    "nothing is hidden in %s", (command) => expect(HIDDEN_PART.test(command)).toBe(false));
});
