import { describe, expect, it } from "vitest";
import { phoneScreens } from "./nav";
import { withoutTerminals } from "./saved";
import { parseResume } from "../app/resume";

describe("a phone's Back", () => {
  const at = (p: Partial<Parameters<typeof phoneScreens>[0]>) => phoneScreens({ tab: "bots", view: "home", thread: null, threads: false, overlays: 0, ...p });
  it("leaves the app from the bot list and closes one screen at a time above it", () => {
    expect(at({})).toEqual([]);
    expect(at({ tab: "settings" })).toEqual(["page"]);
    expect(at({ view: "chat" })).toEqual(["view"]);
    expect(at({ view: "rooms" })).toEqual(["view"]);
    expect(at({ view: "chat", thread: "t1", threads: true, overlays: 1 })).toEqual(["view", "max", "drawer", "overlay"]);
    expect(at({ tab: "needs", view: "chat" })).toEqual(["page", "view"]);
  });
});

describe("a phone's saved state from an older omher", () => {
  it("loses its terminals and what was typed to them, and keeps the bots' unsent text", () => {
    const old = parseResume(
      JSON.stringify({
        v: 1, at: 1, bot: "kami", view: "session", session: "s1", thread: null, panelOpen: true, panelTab: "runs", runsFull: true, runId: "r1",
        drafts: { kami: "hello", "agent:s1": "rm -rf", "term::s1": "ls", "room/r1": "hi" },
        sessions: [{ id: "s1", agent: "claude", view: "term", cwd: "/w", title: "work", createdAt: 1 }],
      }),
    )!;
    const now = withoutTerminals(old);
    expect(now).toMatchObject({ bot: "kami", view: "chat", session: null, panelOpen: false, sessions: [] });
    expect(now.drafts).toEqual({ kami: "hello", "room/r1": "hi" });
  });
});
