import { describe, expect, it } from "vitest";
import { composerSyntax } from "./composerSyntax";
import { findTokens } from "./skillTokens";
import type { AgentCommand } from "./commands";

const commands: AgentCommand[] = [{ name: "status", prefix: "/", kind: "command", hint: "", description: "" }];
const skills = ["deep-interview"];

function painted(text: string) {
  return composerSyntax(text, findTokens(text, skills), commands, null)
    .map(({ start, end, kind }) => [kind, text.slice(start, end)]);
}

describe("desktop composer syntax", () => {
  it("uses unchanged draft ranges for commands, known skills, mentions, links, and code", () => {
    expect(painted('/status then $deep-interview @"docs/review notes.md" (@src/review(2)), https://example.test. `@example`')).toEqual([
      ["command", "/status"], ["skill", "$deep-interview"], ["mention", '@"docs/review notes.md"'],
      ["mention", "@src/review(2)"], ["link", "https://example.test"], ["code", "`@example`"],
    ]);
  });

  it("leaves unfinished quotes, bare schemes, embedded mentions, and unknown commands literal", () => {
    expect(painted('/unknown x@example.test x/@docs ftp://example.test/@path https:// @"incomplete path')).toEqual([]);
  });
});
