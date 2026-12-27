import { describe, expect, it } from "vitest";
import { initialState } from "../state/store";
import type { Bot } from "../lib/protocol";
import { threadKey } from "../threads/types";
import { waiting } from "./reports";

describe("the count on the phone app's icon", () => {
  const at = initialState();
  const s = {
    ...at,
    ui: { ...at.ui, roster: ["kami"] },
    bots: [{ name: "kami" } as Bot],
    threads: { kami: [{ thread: "t1", title: "", cwd: "", started_at: 0, running: false, needs: false, message_count: 0 }] },
  };
  it("counts the unread answers of the listed bots and their threads", () =>
    expect(waiting({ ...s, unread: { kami: 2, [threadKey("kami", "t1")]: 1 } })).toBe(3));
  it("leaves out a chat that a phone cannot open, which nothing there could clear", () =>
    expect(waiting({ ...s, unread: { [threadKey("kami", "a-folder-chat")]: 4, gone: 1 } })).toBe(0));
});
