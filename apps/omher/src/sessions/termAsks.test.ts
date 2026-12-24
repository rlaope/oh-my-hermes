// The terminal asks store: a dialog is new once (one notification), the same dialog read again is not, a different
// dialog in the same row replaces it, a row's ask leaves on clear, the setting off keeps them out and clears them, and
// picking one (`jumpToAsk` with its `term:` key) opens that row through the hook SESSIONS sets.
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearTermAsk, hasTermAsk, screenAskOf, setTermAsk, termAskKey, termAsks } from "./termAsks";
import { resetTermSettings, writeTermSettings } from "./term/settings";
import { getStore, setTermAskOpen } from "../state/store";

const dialog = { agent: "claude", kind: "approve" as const, title: "Bash command: touch probe.txt", options: ["Yes", "No"], name: "web-app · Claude Code" };

afterEach(() => {
  for (const a of termAsks()) clearTermAsk(a.session);
  resetTermSettings();
  setTermAskOpen(null);
});

describe("termAsks", () => {
  it("a dialog is new once; read again it is the same ask", () => {
    expect(setTermAsk("s1", dialog)).toBe(true);
    const first = termAsks()[0];
    expect(setTermAsk("s1", dialog)).toBe(false);
    expect(termAsks()).toEqual([first]);
    expect(hasTermAsk("s1")).toBe(true);
  });

  it("an approval's characters that draw nothing or reorder the line are written out; a question's title keeps its emoji", () => {
    setTermAsk("s1", { ...dialog, title: "Bash command: ls \u202e# x", context: ["ls \u202e# x", "a\u200bb"] });
    expect(termAsks()[0]).toMatchObject({ title: "Bash command: ls \\u202e# x", context: ["ls \\u202e# x", "a\\u200bb"] });
    expect(setTermAsk("s1", { ...dialog, title: "Bash command: ls \u202e# x", context: ["ls \u202e# x", "a\u200bb"] })).toBe(false);
    setTermAsk("s2", { ...dialog, kind: "question", title: "Send a \u2764\ufe0f?" });
    expect(termAsks()[1].title).toBe("Send a \u2764\ufe0f?");
  });

  it("another dialog in the same row replaces it, as a new ask", () => {
    setTermAsk("s1", dialog);
    const was = termAsks()[0].id;
    expect(setTermAsk("s1", { ...dialog, title: "Edit notes.md" })).toBe(true);
    expect(termAsks()).toHaveLength(1);
    expect(termAsks()[0].id).not.toBe(was);
  });

  it("a wait the CLI's words tell of: the screen's dialog is the same ask, and the words never replace the dialog", () => {
    const words = { agent: "claude", kind: "approve" as const, title: "Waiting for your approval", options: [], name: dialog.name, from: "state" as const };
    expect(setTermAsk("s1", words)).toBe(true);
    expect(screenAskOf("s1")).toBeNull();
    const was = termAsks()[0];
    // the screen then reads the dialog: its words and options, the same ask (no second notification)
    expect(setTermAsk("s1", dialog)).toBe(false);
    expect(termAsks()[0]).toMatchObject({ id: was.id, ts: was.ts, title: dialog.title, from: "screen" });
    expect(screenAskOf("s1")).toBe("approve");
    expect(setTermAsk("s1", words)).toBe(false);
    expect(termAsks()[0].from).toBe("screen");
    // each source clears only its own
    clearTermAsk("s1", "state");
    expect(hasTermAsk("s1")).toBe(true);
    clearTermAsk("s1", "screen");
    expect(hasTermAsk("s1")).toBe(false);
  });

  it("a state ask has no options; the screen's same dialog keeps its id and gains them; a moved cursor updates in place", () => {
    const menu = (cursor: number) => ({ key: `m@${cursor}`, cursor, esc: true, options: [{ n: 1, label: "Yes", note: "", once: true }, { n: 2, label: "No", note: "", once: true }] });
    expect(setTermAsk("s1", { ...dialog, from: "state", title: "Waiting for your approval", options: [] })).toBe(true);
    const id = termAsks()[0]!.id;
    expect(termAsks()[0]!.menu).toBeUndefined();
    // read off the screen: no second ring, the same ask, now with its options
    expect(setTermAsk("s1", { ...dialog, menu: menu(0), context: ["touch probe.txt"] })).toBe(false);
    expect(termAsks()[0]).toMatchObject({ id, from: "screen", menu: menu(0), context: ["touch probe.txt"] });
    // the person moved the cursor in the terminal
    expect(setTermAsk("s1", { ...dialog, menu: menu(1), context: ["touch probe.txt"] })).toBe(false);
    expect(termAsks()[0]).toMatchObject({ id, menu: menu(1) });
  });

  it("leaves when its row clears it, oldest first among the rest", () => {
    setTermAsk("s1", dialog);
    setTermAsk("s2", { ...dialog, title: "$ touch probe.txt", agent: "codex" });
    clearTermAsk("s1");
    expect(termAsks().map((a) => a.session)).toEqual(["s2"]);
  });

  it("the setting off keeps new ones out and takes the shown ones away", () => {
    setTermAsk("s1", dialog);
    writeTermSettings({ agentAsks: false });
    expect(termAsks()).toEqual([]);
    expect(setTermAsk("s2", dialog)).toBe(false);
    expect(termAsks()).toEqual([]);
  });

  it("jumpToAsk with a terminal ask's key opens that row", async () => {
    const open = vi.fn();
    setTermAskOpen(open);
    setTermAsk("s7", dialog);
    await getStore().actions.jumpToAsk(termAskKey("s7"), termAsks()[0].id);
    expect(open).toHaveBeenCalledWith("s7");
    expect(getStore().getState().ui.focusAsk).toMatchObject({ bot: "term:s7" });
  });

  it("a program's own report (rule 79): no options, its line as the text; the screen's dialog wins; it leaves alone", () => {
    const report = { agent: "shell", kind: "approve" as const, title: "Approve deploy?", options: [], name: "web-app · Terminal", from: "report" as const };
    expect(setTermAsk("s9", report)).toBe(true);
    expect(termAsks()[0]).toMatchObject({ session: "s9", from: "report", options: [], title: "Approve deploy?" });
    expect(termAsks()[0].menu).toBeUndefined();
    expect(screenAskOf("s9")).toBeNull();
    // another source's clear leaves it; its own takes it away
    clearTermAsk("s9", "state");
    expect(hasTermAsk("s9")).toBe(true);
    clearTermAsk("s9", "report");
    expect(hasTermAsk("s9")).toBe(false);
    // the setting off keeps it out
    writeTermSettings({ agentAsks: false });
    expect(setTermAsk("s9", report)).toBe(false);
    expect(termAsks()).toEqual([]);
  });
});
