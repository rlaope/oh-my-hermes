import { describe, expect, it } from "vitest";
import type { SessionRec } from "./agents";
import termChatSource from "./TermChat.tsx?raw";
import {
  classifyCommandOutcome,
  commandNeedsTerminal,
  earlierSessionsFor,
  isResumePickerCommand,
  leadingSlashName,
  modelSwitchCommand,
  prettyModelName,
  effortSwitchCommand,
  resumeCommandFor,
  termModelPresets,
  termSlashCatalog,
} from "./termSlash";

const makeRec = (overrides: Partial<SessionRec>): SessionRec => ({
  id: "s1",
  agent: "claude",
  open: "terminal",
  cwd: "/home/you/work/app",
  startedAt: 1_800_000_000_000,
  status: "running",
  view: "terminal",
  ...overrides,
});

describe("termSlash catalog, /resume picker, and command delivery outcomes (rule 97)", () => {
  it.each([
    ["openai/gpt-6.3-astra", "GPT-6.3-Astra", "6.3 Astra"],
    ["gpt-6.3-astra:high", "", "6.3 Astra"],
    ["claude-opus-5-5", "Claude Opus 5.5", "Opus 5.5"],
    ["anthropic/claude-sonnet-5-5", "", "Sonnet 5.5"],
    ["gemini-4-neon-high", "Gemini 4 Neon (High)", "4 Neon"],
    ["gemini-4-neon", "", "4 Neon"],
    ["custom/fancy", "My model", "My model"],
  ])("formats %s without showing provider or effort in the toolbar", (id, label, name) => {
    expect(prettyModelName(id, label, "toolbar")).toBe(name);
  });

  it("distinguishes model variants in the picker and keeps the original command", () => {
    expect(prettyModelName("gemini-4-neon-high")).toBe("Gemini 4 Neon (High)");
    expect(prettyModelName("gemini-4-neon-low")).toBe("Gemini 4 Neon (Low)");
    expect(modelSwitchCommand("codex", "gpt-6.3-astra")).toBe("/model gpt-6.3-astra");
  });
  it("provides deduplicated agent-specific / commands and $ skills for major CLIs", () => {
    const claude = termSlashCatalog("claude");
    expect(claude.some((c) => c.prefix === "/" && c.name === "resume")).toBe(true);
    expect(claude.some((c) => c.prefix === "/" && c.name === "btw")).toBe(true);
    expect(claude.some((c) => c.prefix === "/" && c.name === "cost")).toBe(true);
    expect(claude.some((c) => c.prefix === "$" && c.name === "plan")).toBe(true);

    const agy = termSlashCatalog("agy");
    expect(agy.some((c) => c.prefix === "/" && c.name === "goal")).toBe(true);
    expect(agy.some((c) => c.prefix === "$" && c.name === "architect")).toBe(true);

    const omh = termSlashCatalog("omh");
    expect(omh.some((c) => c.prefix === "/" && c.name === "usage")).toBe(true);
    expect(omh.some((c) => c.prefix === "$" && c.name === "handoff")).toBe(true);

    const codex = termSlashCatalog("codex");
    expect(codex.some((c) => c.prefix === "/" && c.name === "approvals")).toBe(true);
  });

  it("offers only Astra when the Codex catalog is empty and builds its model command", () => {
    const presets = termModelPresets("codex");
    expect(presets).toEqual([{ id: "gpt-6.3-astra", label: "GPT-6.3 Astra" }]);
    expect(modelSwitchCommand("codex", presets[0].id)).toBe("/model gpt-6.3-astra");
  });

  it("uses the live model list before the fallback presets in TermChat", () => {
    expect(termChatSource).toContain("liveModels && liveModels.length > 0 ? liveModels : termModelPresets(conv.agent)");
  });

  it("detects /resume picker trigger, interactive TUI commands, and classifies delivery outcomes", () => {
    expect(leadingSlashName("/model sonnet")).toBe("model");
    expect(leadingSlashName("plain message")).toBeNull();
    expect(isResumePickerCommand("/resume")).toBe(true);
    expect(isResumePickerCommand("/resume abc-123")).toBe(false);
    expect(commandNeedsTerminal("/permissions")).toBe(true);
    expect(commandNeedsTerminal("/status")).toBe(false);

    expect(classifyCommandOutcome("/status", { phase: "done", outcome: "typed" })).toBe("accepted");
    expect(classifyCommandOutcome("/model", { phase: "done", outcome: "typed" })).toBe("terminal-required");
    expect(classifyCommandOutcome("/status", { phase: "waiting", hold: "dialog" })).toBe("terminal-required");
    expect(classifyCommandOutcome("/status", { phase: "done", outcome: "pasted", why: "no_echo" })).toBe("terminal-required");
  });

  it("ranks earlier sessions by current first, then same workspace and recency, and builds resume command", () => {
    const cur = makeRec({ id: "s2", startedAt: 200, cwd: "/work/a", agentSession: "uuid-2" });
    const list: SessionRec[] = [
      makeRec({ id: "s1", startedAt: 100, cwd: "/work/a", agentSession: "uuid-1" }),
      cur,
      makeRec({ id: "s3", startedAt: 300, cwd: "/work/b", agentSession: "uuid-3" }),
      makeRec({ id: "s4", startedAt: 400, cwd: "/work/a", status: "draft" }),
    ];
    const opts = earlierSessionsFor(list, cur, (r) => `Session ${r.id}`);
    expect(opts.map((o) => o.id)).toEqual(["s2", "s1", "s3"]);
    expect(opts[0].current).toBe(true);
    expect(resumeCommandFor(opts[1])).toBe("/resume uuid-1");
    expect(resumeCommandFor({ ...opts[1], agentSession: undefined })).toBe("/resume");
  });
});

it("only offers compatible local terminal rows, even when the folder is the same", () => {
  const current = makeRec({ id: "chosen" });
  const list = [
    current, makeRec({ id: "other-cli", agent: "codex" }), makeRec({ id: "account", account: "another" }),
    makeRec({ id: "remote", on: "other" }), makeRec({ id: "chat", open: "chat", view: "chat" }),
    makeRec({ id: "same", account: "default" }),
  ];
  expect(earlierSessionsFor(list, current, r => r.id).map(r => r.id)).toEqual(["chosen", "same"]);
});

it("refuses an unsafe saved identifier, unknown catalog keys and flags commands that open menus", () => {
  const r = makeRec({ agentSession: "first\nsecond" });
  const [option] = earlierSessionsFor([r], r, row => row.id);
  expect(resumeCommandFor(option)).toBe("/resume");
  expect(termSlashCatalog("constructor")).toEqual(termSlashCatalog("unknown"));
  for (const command of ["/effort", "/reasoning"]) {
    expect(commandNeedsTerminal(command)).toBe(true);
    expect(commandNeedsTerminal(command + " high")).toBe(false);
  }
  expect(modelSwitchCommand("claude", "safe\x1b[A")).toBe("/model");
  expect(effortSwitchCommand("omh", "high\rlow")).toBe("/reasoning");
});

it("offers Resume only for an ended, identified session in the same folder", () => {
  const current = makeRec({ id: "now" });
  const a = makeRec({ id: "closed", status: "exited", agentSession: "10000000-1000-4000-8000-100000000001" });
  const list = [
    current, a, { ...a, id: "missing", agentSession: undefined },
    { ...a, id: "different", cwd: "/different" }, makeRec({ id: "alive", agentSession: a.agentSession }),
  ];
  const actions = earlierSessionsFor(list, current, r => r.id);
  expect(actions.filter(r => r.action === "resume").map(r => r.id)).toEqual(["closed"]);
  expect(resumeCommandFor(actions.find(r => r.id === "closed")!)).toBe("/resume " + a.agentSession);
});
