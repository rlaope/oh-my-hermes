import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  addPendingStep,
  clearPendingStep,
  confirmMatches,
  deleteBlock,
  forgetBot,
  OLD_TEMPLATES_KEY,
  parseStep,
  parseStore,
  PENDING_STEPS_KEY,
  pendingSteps,
  readSteps,
  roleChangeMessage,
  stepsOf,
  styleChangeMessage,
  type BotSpec,
} from "./spec";

const mem = new Map<string, string>();
beforeEach(() => {
  mem.clear();
  (globalThis as { localStorage?: unknown }).localStorage = {
    getItem: (k: string) => mem.get(k) ?? null,
    setItem: (k: string, v: string) => void mem.set(k, String(v)),
    removeItem: (k: string) => void mem.delete(k),
  };
});
afterEach(() => {
  delete (globalThis as { localStorage?: unknown }).localStorage;
});

const SPEC: BotSpec = { name: "ops-bot", face: "pudding", role: "Watches deploys", style: "polite", own: "", connect: "slack", separate: true, template: "pr-review" };

describe("BotSpec", () => {
  it("gives the steps after create in order, and the picture only when it is not the name's own face", () => {
    expect(stepsOf(SPEC, "kitty").map((s) => s.id)).toEqual(["picture", "template", "message", "connect"]);
    expect(stepsOf(SPEC, "pudding").map((s) => s.id)).toEqual(["template", "message", "connect"]);
    expect(stepsOf({ ...SPEC, face: null, template: "", role: "", style: null, connect: "none" }, "kitty")).toEqual([]);
  });

  it("round-trips every step through the store, and drops what is not one", () => {
    for (const step of stepsOf(SPEC, "kitty")) {
      addPendingStep("ops-bot", step);
      expect(parseStep(JSON.parse(JSON.stringify(step)))).toEqual(step);
    }
    expect(pendingSteps("ops-bot")).toEqual(stepsOf(SPEC, "kitty"));
    // one per id: a second one replaces the first
    addPendingStep("ops-bot", { id: "connect", place: "discord" });
    expect(pendingSteps("ops-bot").filter((s) => s.id === "connect")).toEqual([{ id: "connect", place: "discord" }]);
    for (const bad of [null, 3, {}, { id: "picture", face: "dragon" }, { id: "template", template: "../x" }, { id: "connect", place: "none" },
      { id: "connect", place: "irc" }, { id: "message", role: 1, style: null, own: "" }, { id: "message", role: "", style: "loud", own: "" }, { id: "rm" }])
      expect(parseStep(bad), JSON.stringify(bad)).toBeNull();
    expect(parseStore({ a: [{ id: "picture", face: "nope" }], b: "x", c: [{ id: "connect", place: "slack" }] })).toEqual({ c: [{ id: "connect", place: "slack" }] });
  });

  it("clears one step, and a deleted bot's whole list", () => {
    addPendingStep("a", { id: "connect", place: "slack" });
    addPendingStep("a", { id: "picture", face: "cloud" });
    addPendingStep("b", { id: "connect", place: "telegram" });
    clearPendingStep("a", "connect");
    expect(pendingSteps("a")).toEqual([{ id: "picture", face: "cloud" }]);
    clearPendingStep("a", "picture");
    expect(JSON.parse(mem.get(PENDING_STEPS_KEY)!)).toEqual({ b: [{ id: "connect", place: "telegram" }] });
    forgetBot("b");
    expect(JSON.parse(mem.get(PENDING_STEPS_KEY)!)).toEqual({});
  });

  it("moves New bot's old pending templates into pending steps once, then removes the old store", () => {
    mem.set(OLD_TEMPLATES_KEY, JSON.stringify({ "mail-bot": "inbox-triage", bad: "../../x", "ops-bot": 7 }));
    mem.set(PENDING_STEPS_KEY, JSON.stringify({ "mail-bot": [{ id: "connect", place: "slack" }] }));
    expect(readSteps()).toEqual({ "mail-bot": [{ id: "connect", place: "slack" }, { id: "template", template: "inbox-triage" }] });
    expect(mem.has(OLD_TEMPLATES_KEY)).toBe(false);
    expect(JSON.parse(mem.get(PENDING_STEPS_KEY)!)["mail-bot"]).toHaveLength(2);
    // an unreadable old store migrates nothing and is still removed
    mem.set(OLD_TEMPLATES_KEY, "{nope");
    expect(readSteps()["mail-bot"]).toHaveLength(2);
    expect(mem.has(OLD_TEMPLATES_KEY)).toBe(false);
  });
});

describe("edits are one message of fixed sentences", () => {
  it("quotes the person's role on one line and names Hermes' own describe command for this bot", () => {
    expect(roleChangeMessage("ops-bot", 'Watches "deploys"\nand /usage')).toBe(
      "Your role is now: \"Watches 'deploys' and /usage\". Update your SOUL.md with your own tools, and set your Hermes profile " +
        "description to the same line with Hermes' own `hermes profile describe ops-bot --text` command.",
    );
    expect(roleChangeMessage("ops-bot", "   ")).toBe("");
    expect(roleChangeMessage("Ops Bot", "x")).toBe("");
    expect(roleChangeMessage("ops-bot", "/x").startsWith("/")).toBe(false);
  });

  it("speech style: a chip's fixed line, or the person's own quoted", () => {
    expect(styleChangeMessage("casual")).toBe(
      "Speak in this style from now on: friendly and casual (informal speech when you write Korean). Update your SOUL.md with your own tools.",
    );
    expect(styleChangeMessage("own", "  like a pirate ")).toBe('Speak in this style from now on: "like a pirate". Update your SOUL.md with your own tools.');
    expect(styleChangeMessage("own", "")).toBe("");
    expect(styleChangeMessage(null)).toBe("");
  });
});

describe("Delete bot", () => {
  it("matches only the exact profile name: case, spaces and lookalike letters are refused", () => {
    expect(confirmMatches("ops-bot", "ops-bot")).toBe(true);
    for (const typed of ["", "Ops-bot", "OPS-BOT", " ops-bot", "ops-bot ", "ops bot", "ops‐bot" /* U+2010 */, "оps-bot" /* Cyrillic о */,
      "ops-bot\u200b", "ｏps-bot" /* fullwidth */, "ops-bo"])
      expect(confirmMatches(typed, "ops-bot"), JSON.stringify(typed)).toBe(false);
  });

  it("is never offered for default, a bot on another computer or on a server, and waits while the bot works", () => {
    const here = { name: "ops-bot", is_default: false };
    expect(deleteBlock(here, { server: false, working: false })).toBeNull();
    expect(deleteBlock({ name: "default", is_default: true }, { server: false, working: false })).toBe("default");
    expect(deleteBlock({ name: "default", is_default: false }, { server: false, working: false })).toBe("default");
    expect(deleteBlock({ name: "far:ops-bot", is_default: false, host: { peer: "far" } }, { server: false, working: false })).toBe("remote_bot");
    expect(deleteBlock({ name: "far:ops-bot", is_default: false }, { server: false, working: false })).toBe("remote_bot");
    expect(deleteBlock(here, { server: true, working: false })).toBe("server");
    expect(deleteBlock(here, { server: false, working: true })).toBe("working");
  });
});
