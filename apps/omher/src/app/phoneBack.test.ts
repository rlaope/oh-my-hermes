import { describe, expect, it } from "vitest";
import { chatCovered, phoneLayers, type PhonePlace } from "./phoneBack";

const at = (p: Partial<PhonePlace>): PhonePlace => ({ view: "chat", back: "chat", panel: false, max: false, drawer: false, ...p });

describe("phoneLayers: the screens over the base chat view, bottom first, that Back takes off one at a time from the top", () => {
  it("chat is the base: nothing over it", () => {
    expect(phoneLayers(at({}))).toEqual([]);
  });

  it("Home adds no launch history entry; only a drawer or page over it does", () => {
    expect(phoneLayers(at({ view: "home", back: "session" }))).toEqual([]);
    expect(phoneLayers(at({ view: "home", drawer: true }))).toEqual(["drawer"]);
    expect(phoneLayers(at({ view: "settings", back: "home" }))).toEqual(["page"]);
  });

  it("a session is one screen over chat", () => {
    expect(phoneLayers(at({ view: "session" }))).toEqual(["view"]);
  });

  it("a page sits over the screen it was opened from", () => {
    expect(phoneLayers(at({ view: "settings", back: "chat" }))).toEqual(["page"]);
    expect(phoneLayers(at({ view: "plugins", back: "session" }))).toEqual(["view", "page"]);
    expect(phoneLayers(at({ view: "tasks", back: "chat" }))).toEqual(["page"]);
    expect(phoneLayers(at({ view: "rooms", back: "chat" }))).toEqual(["page"]);
    expect(phoneLayers(at({ view: "threads", back: "session" }))).toEqual(["view", "page"]);
  });

  it("the panel over the chat, its full view over the panel, and the drawer over everything", () => {
    expect(phoneLayers(at({ view: "chat", panel: true }))).toEqual(["panel"]);
    expect(phoneLayers(at({ view: "chat", panel: true, max: true }))).toEqual(["panel", "max"]);
    expect(phoneLayers(at({ view: "chat", panel: true, max: true, drawer: true }))).toEqual(["panel", "max", "drawer"]);
    expect(phoneLayers(at({ drawer: true }))).toEqual(["drawer"]);
  });

  it("a full view needs its panel: no step for one with the panel shut", () => {
    expect(phoneLayers(at({ view: "chat", max: true }))).toEqual([]);
  });
});

describe("chatCovered: the chat column leaves Tab order and the accessibility tree under a screen that covers it", () => {
  const shut = { panel: false, max: false, drawer: false };

  it("a full-screen panel on a phone makes the chat inert", () => {
    expect(chatCovered(true, { ...shut, panel: true })).toBe(true);
  });

  it("on a wide window the panel sits beside the chat, and only its full view covers it", () => {
    expect(chatCovered(false, { ...shut, panel: true })).toBe(false);
    expect(chatCovered(false, { ...shut, panel: true, max: true })).toBe(true);
  });

  it("the phone's drawer covers it; nothing does at rest, and a full view without its panel draws nothing", () => {
    expect(chatCovered(true, { ...shut, drawer: true })).toBe(true);
    expect(chatCovered(true, shut)).toBe(false);
    expect(chatCovered(true, { ...shut, max: true })).toBe(false);
    expect(chatCovered(false, { ...shut, drawer: true })).toBe(false);
  });
});
