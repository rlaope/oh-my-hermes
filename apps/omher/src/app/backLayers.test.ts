// FE-5: a phone's Back knew only the store's screens (view, page, panel, max, drawer). With a full-screen overlay
// open Back closed the screen under it instead. Each overlay registered in backLayers.ts (a picture, the terminal
// media viewer, a subagent's session sheet, a plan node's full-screen session, the Add bot surface in either of its
// views (AddBot.slot.tsx AddBot), a Kanban item page) is now one Back deep, above the screens, newest first. This file
// tests the stack; each registration but the Kanban item page's is tested in e2e/phone-back.spec.ts.
import { afterEach, describe, expect, it, vi } from "vitest";
import { addOverlay, closeTopOverlay, overlayCount, subscribeOverlays } from "./backLayers";
import { phoneLayers } from "./phoneBack";

const undo: (() => void)[] = [];
afterEach(() => {
  while (undo.length) undo.pop()!();
});

describe("overlays a phone's Back closes first", () => {
  it("sit above every screen, one entry each", () => {
    const base = { view: "session" as const, back: "chat" as const, panel: true, max: false, drawer: false };
    expect(phoneLayers({ ...base, overlays: 2 })).toEqual(["view", "panel", "overlay", "overlay"]);
    expect(phoneLayers(base)).toEqual(["view", "panel"]);
  });

  it("Back closes the newest overlay and leaves the screen and the older overlay", () => {
    const sheet = vi.fn();
    const picture = vi.fn();
    const told = vi.fn();
    undo.push(subscribeOverlays(told));
    undo.push(addOverlay(sheet));
    undo.push(addOverlay(picture));
    expect(overlayCount()).toBe(2);
    closeTopOverlay();
    expect(picture).toHaveBeenCalledTimes(1);
    expect(sheet).not.toHaveBeenCalled();
    expect(overlayCount()).toBe(1);
    // a second Back in the same turn reaches the next one down, before the first has gone from the page
    closeTopOverlay();
    expect(sheet).toHaveBeenCalledTimes(1);
    expect(overlayCount()).toBe(0);
    closeTopOverlay();
    expect(told).toHaveBeenCalled();
  });

  it("an overlay closed by its own button leaves the count", () => {
    const remove = addOverlay(() => undefined);
    expect(overlayCount()).toBe(1);
    remove();
    remove();
    expect(overlayCount()).toBe(0);
  });
});
