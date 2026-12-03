import { describe, expect, it } from "vitest";
import type { ComputerStatus } from "../../lib/protocol";
import type { ChatItem } from "../../state/store";
import { afterOn, latestAnswer, lineShows, needsScreen, placeOf } from "./needsScreen";

const READY: ComputerStatus = {
  read: true,
  pinned: false,
  platform: "darwin",
  platform_supported: true,
  installed: true,
  version: "cua-driver 0.21.0",
  ready: true,
  can_grant: true,
  checks: [],
  error: null,
  accessibility: true,
  screen_recording: true,
};
const base = {
  remote: false,
  peer: false,
  offline: false,
  running: false,
  dismissed: false,
  needs: true,
  status: READY,
  read: { state: "off" as const, why: "" },
};

describe("needsScreen", () => {
  it("hears the tool's name and the short phrase in each of omher's four languages", () => {
    for (const text of [
      "I would need the computer_use tool for that.",
      "I can't control your screen from here.",
      "To do that I'd have to use your computer.",
      "I can't use your computer for you.",
      "I can't use your computer from here, so open it yourself",
      "Computer use is off for me.",
      "그건 화면을 제어해야 해서 지금은 못 해요.",
      "컴퓨터를 조작할 수 없어요.",
      "画面を操作できません。",
      "我无法操作屏幕。",
      "我不能控制电脑。",
    ])
      expect(needsScreen(text), text).toBe(true);
  });

  it("stays quiet on near misses and on quoted code", () => {
    for (const text of [
      "Your screen time was 4 hours yesterday.",
      "Close the screen and restart.",
      "Use your computer's terminal to run it.",
      // closing-gate finding: a dataset answer is not about working the screen
      "I can use your computer vision dataset to train a classifier.",
      "We can use your computer lab on Friday.",
      "Use your computer to open the link.",
      "Computer users often ask this.",
      "The computer-use-preview model is not available.",
      "my_computer_use_flag is set",
      "화면 기록은 설정에서 바꿔요.",
      "컴퓨터를 껐다 켜 보세요.",
      "画面を確認してください。",
      "屏幕时间是四小时。",
      "Here is the log:\n```\nerror: computer_use not loaded\n```\nIt failed in CI.",
      "",
    ])
      expect(needsScreen(text), text).toBe(false);
  });
});

describe("latestAnswer", () => {
  const a = (id: string, extra: Record<string, unknown> = {}): ChatItem => ({ kind: "assistant", id, ts: 1, text: id, ...extra }) as ChatItem;
  const u = (id: string): ChatItem => ({ kind: "user", id, ts: 1, text: id });
  it("is the bot's last finished answer, and none once the person spoke after it", () => {
    expect(latestAnswer([u("q"), a("a1"), a("a2")])?.id).toBe("a2");
    expect(latestAnswer([u("q"), a("a1"), u("q2")])).toBeNull();
    expect(latestAnswer([u("q"), a("a1"), a("c", { command: "/usage" })])?.id).toBe("a1");
    expect(latestAnswer([u("q"), a("a1", { previewOnly: true })])).toBeNull();
    expect(latestAnswer([])).toBeNull();
    expect(latestAnswer(undefined)).toBeNull();
  });
});

describe("lineShows", () => {
  it("shows only for an online bot of this computer whose switch reads off", () => {
    expect(lineShows(base)).toBe(true);
    expect(lineShows({ ...base, read: { state: "off", why: "disabled" } })).toBe(true);
    // a driver not installed yet is still a computer that can run it (Install is offered)
    expect(lineShows({ ...base, status: { ...READY, installed: false, ready: null } })).toBe(true);
    // Windows can run it too
    expect(lineShows({ ...base, status: { ...READY, platform: "win32", can_grant: false, accessibility: null, screen_recording: null } })).toBe(true);
  });

  it("never shows when the switch is on, unknown, offline or unread, or not read yet", () => {
    expect(lineShows({ ...base, read: { state: "on", why: "" } })).toBe(false);
    expect(lineShows({ ...base, read: { state: "unknown", why: "unread" } })).toBe(false);
    expect(lineShows({ ...base, read: { state: "unknown", why: "offline" } })).toBe(false);
    expect(lineShows({ ...base, read: { state: "off", why: "offline" } })).toBe(false);
    expect(lineShows({ ...base, read: { state: "off", why: "unread" } })).toBe(false);
    expect(lineShows({ ...base, read: null })).toBe(false);
  });

  it("never shows when the toggle would refuse or act elsewhere", () => {
    expect(lineShows({ ...base, status: { ...READY, pinned: true } })).toBe(false);
    expect(lineShows({ ...base, status: { ...READY, platform: "freebsd", platform_supported: false } })).toBe(false);
    expect(lineShows({ ...base, status: { read: false, pinned: false, line: "x" } })).toBe(false);
    expect(lineShows({ ...base, status: null })).toBe(false);
    expect(lineShows({ ...base, remote: true })).toBe(false);
    expect(lineShows({ ...base, peer: true })).toBe(false);
    expect(lineShows({ ...base, offline: true })).toBe(false);
  });

  it("never shows mid-turn, after an x, or without the signal", () => {
    expect(lineShows({ ...base, running: true })).toBe(false);
    expect(lineShows({ ...base, dismissed: true })).toBe(false);
    expect(lineShows({ ...base, needs: false })).toBe(false);
  });
});

describe("afterOn", () => {
  it("says what is left once the switch is on", () => {
    expect(afterOn(READY)).toBe("done");
    expect(afterOn({ ...READY, installed: false, ready: null })).toBe("setup");
    expect(afterOn({ ...READY, screen_recording: false })).toBe("allow");
    // the driver could not say (no CuaDriver daemon): not known is not granted yet, so Allow access stays offered
    expect(afterOn({ ...READY, accessibility: null, ready: null })).toBe("allow");
    // Windows has no grants: nothing to allow
    expect(afterOn({ ...READY, platform: "win32", can_grant: false, accessibility: null, screen_recording: null })).toBe("done");
    expect(afterOn({ read: false, pinned: false, line: "x" })).toBe("done");
    expect(afterOn(null)).toBe("done");
  });

  it("names the place as people do", () => {
    expect(["darwin", "win32", "linux"].map(placeOf)).toEqual(["mac", "pc", "other"]);
  });
});
