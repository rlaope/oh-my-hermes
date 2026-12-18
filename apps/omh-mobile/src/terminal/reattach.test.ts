import { describe, expect, it } from "vitest";
import { Reattach } from "./reattach";

describe("reattach after the background", () => {
  it("a drop that arrives after the page came back reattaches", () => {
    const r = new Reattach();
    r.opened(false);
    r.hidden();
    expect(r.visible()).toBe(false);
    expect(r.exited(null, false)).toBe("reattach");
  });

  it("a drop while hidden waits for the page to be visible, once", () => {
    const r = new Reattach();
    r.opened(false);
    r.hidden();
    expect(r.exited(null, true)).toBe("wait");
    expect(r.visible()).toBe(true);
    expect(r.visible()).toBe(false);
  });

  it("a drop while the page stayed in view is the end", () => {
    const r = new Reattach();
    r.opened(false);
    expect(r.exited(null, false)).toBe("end");
  });

  it("an exit status is the end, hidden or not", () => {
    const r = new Reattach();
    r.opened(false);
    r.hidden();
    expect(r.exited(0, false)).toBe("end");
    expect(r.exited(127, true)).toBe("end");
    expect(r.visible()).toBe(false);
  });

  it("a reattach that drops again in view is shown, not retried", () => {
    const r = new Reattach();
    r.opened(false);
    r.hidden();
    expect(r.exited(null, false)).toBe("reattach");
    r.opened(false);
    expect(r.exited(null, false)).toBe("end");
  });

  it("a channel opened while hidden counts as hidden", () => {
    const r = new Reattach();
    r.opened(true);
    expect(r.exited(null, false)).toBe("reattach");
  });
});
