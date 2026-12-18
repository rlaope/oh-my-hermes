import { describe, expect, it } from "vitest";
import { createResizeHold, panelSizeSender, RESIZE_SETTLE_MS, sizeSender, type Timers } from "./resizeHold";

/** Timers moved by hand. */
function clock() {
  let now = 0;
  let next = 1;
  const due = new Map<number, { at: number; fn: () => void }>();
  const timers: Timers = {
    set: (fn, ms) => {
      const id = next++;
      due.set(id, { at: now + ms, fn });
      return id;
    },
    clear: (id) => void due.delete(id as number),
  };
  const run = (ms: number) => {
    now += ms;
    for (const [id, d] of [...due].sort((a, b) => a[1].at - b[1].at)) {
      if (d.at > now) continue;
      due.delete(id);
      d.fn();
    }
  };
  return { timers, run };
}

/** A window that takes events. */
const win = () => new EventTarget() as unknown as Window & EventTarget;
const move = (buttons: number) => Object.assign(new Event("pointermove"), { buttons });

function setup() {
  const w = win();
  const hold = createResizeHold(w);
  const c = clock();
  let sent = 0;
  const s = sizeSender(() => sent++, hold, RESIZE_SETTLE_MS, c.timers);
  return { w, hold, c, s, sent: () => sent };
}

describe("the bottom panel's shell starting during a resize", () => {
  function panel() {
    const hold = createResizeHold(undefined);
    const c = clock();
    const sizes: number[][] = [];
    const sender = panelSizeSender((cols, rows) => sizes.push([cols, rows]), hold, c.timers);
    return { hold, c, sizes, sender };
  }

  it.each([0, 149, 151, 180])("sends exactly the final fit when start returns after %d ms", (delay) => {
    const { c, sizes, sender } = panel();
    sender.resized(120, 30);
    sender.resized(80, 24);
    c.run(delay);
    expect(sizes).toEqual([]);
    sender.started(120, 30);
    c.run(500);
    expect(sizes).toEqual([[80, 24]]);
    expect(sender.pending()).toBe(false);
    sender.resized(80, 24);
    c.run(500);
    expect(sizes).toHaveLength(1);
  });

  it("sends only the latest split size after the drag ends, even after a previous settle", () => {
    const { c, hold, sizes, sender } = panel();
    sender.resized(110, 28);
    c.run(180);
    const release = hold.begin();
    sender.started(120, 30);
    sender.resized(90, 27);
    sender.resized(75, 22);
    c.run(500);
    expect(sizes).toEqual([]);
    release();
    expect(sizes).toEqual([[75, 22]]);
  });

  it("skips a fit already used to start the shell and drops a disposed pane's pending resize", () => {
    const { c, sizes, sender } = panel();
    sender.resized(120, 30);
    sender.started(120, 30);
    c.run(500);
    expect(sizes).toEqual([]);
    const closed = panel();
    closed.sender.resized(80, 24);
    closed.sender.cancel();
    closed.sender.started(120, 30);
    closed.c.run(500);
    expect(closed.sizes).toEqual([]);
  });
});

describe("a terminal's size to its program", () => {
  it("outside a drag: a burst of changes goes out once, when the size has held RESIZE_SETTLE_MS", () => {
    const { c, s, sent } = setup();
    for (let i = 0; i < 5; i++) {
      s.changed();
      c.run(16);
    }
    expect(sent()).toBe(0);
    c.run(RESIZE_SETTLE_MS - 17);
    expect(sent()).toBe(0);
    c.run(1);
    expect(sent()).toBe(1);
    c.run(5000);
    expect(sent()).toBe(1);
    expect(s.pending()).toBe(false);
  });

  it("during a drag: nothing goes out however long it lasts; one size when it ends", () => {
    const { w, hold, c, s, sent } = setup();
    hold.begin();
    for (let i = 0; i < 40; i++) {
      s.changed();
      c.run(50);
    }
    expect(sent()).toBe(0);
    expect(s.pending()).toBe(true);
    w.dispatchEvent(new Event("pointerup"));
    expect(sent()).toBe(1);
    expect(hold.held()).toBe(false);
    c.run(5000);
    expect(sent()).toBe(1);
  });

  it("a size that did not change during a drag sends nothing when it ends; a terminal not resized is never held", () => {
    const { w, hold, c, s, sent } = setup();
    hold.begin();
    c.run(500);
    expect(s.pending()).toBe(false);
    w.dispatchEvent(new Event("pointerup"));
    c.run(5000);
    expect(sent()).toBe(0);
  });

  it.each([
    ["a cancelled pointer", () => new Event("pointercancel")],
    ["a lost capture", () => new Event("lostpointercapture")],
    ["the window losing focus", () => new Event("blur")],
    ["a move with the button up (let go outside the window)", () => move(0)],
  ])("the drag ends at %s, and the last size goes out at once", (_, ev) => {
    const { w, hold, s, sent } = setup();
    hold.begin();
    s.changed();
    w.dispatchEvent(move(1));
    expect(sent()).toBe(0);
    w.dispatchEvent(ev());
    expect(sent()).toBe(1);
    expect(hold.held()).toBe(false);
  });

  it("the resizer's own end ends it; ending twice is once; two drags at once release when both end", () => {
    const { hold, s, sent } = setup();
    const a = hold.begin();
    const b = hold.begin();
    s.changed();
    a();
    a();
    expect(hold.held()).toBe(true);
    expect(sent()).toBe(0);
    b();
    expect(sent()).toBe(1);
  });

  it("a pane taken off the page mid-drag tells its size at once and not again; a terminal that is gone tells nothing", () => {
    const { w, hold, s, sent } = setup();
    hold.begin();
    s.changed();
    s.flush();
    expect(sent()).toBe(1);
    w.dispatchEvent(new Event("pointerup"));
    expect(sent()).toBe(1);
    // flush with nothing waiting sends nothing
    s.flush();
    expect(sent()).toBe(1);

    const g = setup();
    g.hold.begin();
    g.s.changed();
    g.s.cancel();
    g.w.dispatchEvent(new Event("pointerup"));
    expect(g.sent()).toBe(0);
  });

  it("a resize settling when a drag begins waits for the drag instead; after it, resizes settle again", () => {
    const { w, hold, c, s, sent } = setup();
    s.changed();
    c.run(10);
    hold.begin();
    s.changed();
    c.run(RESIZE_SETTLE_MS * 2);
    expect(sent()).toBe(0);
    w.dispatchEvent(new Event("pointerup"));
    expect(sent()).toBe(1);
    s.changed();
    c.run(RESIZE_SETTLE_MS);
    expect(sent()).toBe(2);
  });

  it("what goes out is the size the terminal has when it goes out: the last of the drag, never its first", () => {
    const w = win();
    const hold = createResizeHold(w);
    const c = clock();
    let size = 80;
    const got: number[] = [];
    const s = sizeSender(() => got.push(size), hold, RESIZE_SETTLE_MS, c.timers);
    hold.begin();
    for (const n of [90, 100, 110, 104]) {
      size = n;
      s.changed();
    }
    w.dispatchEvent(new Event("pointerup"));
    expect(got).toEqual([104]);
    // outside a drag too: the size it has when the wait ends
    size = 70;
    s.changed();
    size = 60;
    s.changed();
    c.run(RESIZE_SETTLE_MS);
    expect(got).toEqual([104, 60]);
  });

  it("hold() stays held across stray pointermove (buttons===0) and pointerup, firing onRelease once on dispose", () => {
    const { w, hold, s, sent } = setup();
    let released = 0;
    hold.onRelease(() => released++);
    const dispose = hold.hold();
    s.changed();
    expect(hold.held()).toBe(true);

    w.dispatchEvent(move(0));
    w.dispatchEvent(new Event("pointerup"));
    w.dispatchEvent(new Event("pointercancel"));
    w.dispatchEvent(new Event("blur"));
    expect(hold.held()).toBe(true);
    expect(released).toBe(0);
    expect(sent()).toBe(0);

    dispose();
    expect(hold.held()).toBe(false);
    expect(released).toBe(1);
    expect(sent()).toBe(1);

    // idempotent: disposing again does not double-fire or underflow
    dispose();
    expect(hold.held()).toBe(false);
    expect(released).toBe(1);
    expect(sent()).toBe(1);
  });
});
