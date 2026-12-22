import vm from "node:vm";
import { describe, expect, it, vi } from "vitest";
import { designBridgeScript } from "./server.mjs";

const PARENT = "https://omher.example";

function fakeElement() {
  return {
    nodeType: 1,
    tagName: "BUTTON",
    id: "save",
    classList: ["btn", "primary"],
    innerText: `  Save   ${"x".repeat(300)}  `,
    style: {},
    parentElement: null,
    closest: () => null,
    getAttribute: () => null,
    setAttribute() {},
    getBoundingClientRect: () => ({ left: 10.4, top: 20, width: 30.6, height: 12, bottom: 32 }),
  };
}

function loadBridge() {
  const listeners = new Map();
  const waiters = [];
  const settle = () => {
    for (const w of waiters.splice(0)) if (!w.check()) waiters.push(w); else w.resolve();
  };
  const until = (check) => new Promise((resolve) => { waiters.push({ check, resolve }); settle(); });
  const posted = [];
  const window = {
    location: { href: "https://omher.example/preview/5173/tok/?__omher_token=secret" },
    innerWidth: 390,
    parent: { postMessage: (msg, origin, transfer) => posted.push({ msg, origin, transfer }) },
    addEventListener(type, fn) { listeners.set(type, fn); settle(); },
    removeEventListener(type, fn) { if (listeners.get(type) === fn) listeners.delete(type); settle(); },
    getComputedStyle: () => ({ display: "inline-flex", color: "rgb(0, 0, 0)" }),
  };
  const document = {
    documentElement: { style: {}, appendChild() {} },
    createElement: () => fakeElement(),
    addEventListener() {},
    removeEventListener() {},
  };
  vm.runInNewContext(designBridgeScript(PARENT), { window, document, MessageChannel, URL, CSS: { escape: (s) => s } });
  return { listeners, posted, until };
}

const tapEvent = (target) => ({ target, preventDefault: vi.fn(), stopPropagation: vi.fn(), stopImmediatePropagation: vi.fn() });

describe("preview Design Mode bridge script", () => {
  it("hands the parent a port, and in Design Mode turns a click into a pick the page never sees", async () => {
    const bridge = loadBridge();
    expect(bridge.posted).toHaveLength(1);
    const ready = bridge.posted[0];
    expect(ready.msg).toEqual({ type: "omher-design-ready", url: "https://omher.example/preview/5173/tok/" });
    expect(ready.origin).toBe(PARENT);
    const port = ready.transfer[0];
    expect(bridge.listeners.has("click")).toBe(false);

    port.postMessage({ type: "omher-design-mode", enabled: true });
    await bridge.until(() => bridge.listeners.has("click"));

    const down = tapEvent(fakeElement());
    bridge.listeners.get("pointerdown")(down);
    expect(down.preventDefault).toHaveBeenCalled();
    expect(down.stopImmediatePropagation).toHaveBeenCalled();

    const click = tapEvent(fakeElement());
    bridge.listeners.get("click")(click);
    expect(click.preventDefault).toHaveBeenCalled();
    expect(click.stopImmediatePropagation).toHaveBeenCalled();
    const pick = bridge.posted[1];
    expect(pick.origin).toBe(PARENT);
    expect(pick.msg.type).toBe("omher-design-pick");
    expect(pick.msg.payload).toMatchObject({
      tag: "button",
      id: "save",
      selector: "#save",
      rect: { x: 10, y: 20, width: 31, height: 12 },
      url: "https://omher.example/preview/5173/tok/",
    });
    expect(pick.msg.payload.text).toBe(`Save ${"x".repeat(195)}`);
    expect(pick.msg.payload.text).toHaveLength(200);

    port.postMessage({ type: "omher-design-mode", enabled: false });
    await bridge.until(() => !bridge.listeners.has("click") && !bridge.listeners.has("pointerdown"));
    port.close();
  });
});
