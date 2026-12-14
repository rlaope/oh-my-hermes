import { readFileSync } from "node:fs";
import { afterEach, expect, it, vi } from "vitest";
import { ComposerAura } from "./ComposerAura";

// Supply the canvas ref before running the component's effects. Record actual drawing requests
// without depending on a particular GPU, canvas implementation or wall clock.
const hooks = vi.hoisted(() => ({
  refs: [] as { current: unknown }[], index: 0,
  effects: [] as (() => void | (() => void))[],
}));
vi.mock("react", () => ({
  useRef: (value: unknown) => hooks.refs[hooks.index++] ??= { current: value },
  useEffect: (effect: () => void) => hooks.effects.push(effect),
}));

function surface() {
  const pass = () => {};
  const gradient = () => ({ addColorStop: pass });
  const ctx = {
    clearRect: vi.fn(), drawImage: vi.fn(), arc: vi.fn(), lineTo: vi.fn(),
    createRadialGradient: gradient, createLinearGradient: gradient,
    beginPath: pass, closePath: pass, fill: pass, stroke: pass, clip: pass, rect: pass,
    setTransform: pass, save: pass, restore: pass, translate: pass, scale: pass,
  };
  return { width: 0, height: 0, ctx, getContext: () => ctx };
}

let unmount: () => void;
function mount(reduced = false, focused = true) {
  vi.useFakeTimers();
  const css = readFileSync(new URL("../chat.css", import.meta.url), "utf8");
  const height = Number(/\.composer-aura \{[^}]*\bheight: (\d+)px/.exec(css)?.[1]);
  const canvas = { ...surface(), clientWidth: 960, clientHeight: height, parentElement: { clientHeight: 76 } };
  const buffers: ReturnType<typeof surface>[] = [];
  const attrs: Record<string, string> = { "data-theme": "dark", "data-palette": "omh" };
  const doc = Object.assign(new EventTarget(), {
    hidden: false, hasFocus: () => focused, documentElement: { getAttribute: (key: string) => attrs[key] },
    createElement() { const c = surface(); buffers.push(c); return c; },
  });
  const win = Object.assign(new EventTarget(), { devicePixelRatio: 2 });
  const motion = Object.assign(new EventTarget(), { matches: reduced });
  vi.stubGlobal("document", doc);
  vi.stubGlobal("window", win);
  vi.stubGlobal("matchMedia", () => motion);
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "#888" }));
  let resize!: () => void, theme!: () => void, intersect!: (entries: { isIntersecting: boolean }[]) => void;
  const disconnect = vi.fn();
  class Observer { observe() {} disconnect = disconnect; }
  vi.stubGlobal("IntersectionObserver", class extends Observer { constructor(f: typeof intersect) { super(); intersect = f; } });
  vi.stubGlobal("ResizeObserver", class extends Observer { constructor(f: typeof resize) { super(); resize = f; } });
  vi.stubGlobal("MutationObserver", class extends Observer { constructor(f: typeof theme) { super(); theme = f; } });
  const render = (pulse: number, spark = false) => {
    hooks.index = hooks.effects.length = 0;
    const view = ComposerAura({ active: !!pulse, typing: !!pulse, running: false, pulse, spark });
    view.props.ref.current = canvas;
    if (!pulse) unmount = hooks.effects[0]() as () => void;
    hooks.effects[1]();
  };
  render(0);
  return { canvas, cache: buffers[0], buffers, attrs, doc, win, motion, resize, theme, disconnect, render,
    show: (isIntersecting: boolean) => intersect([{ isIntersecting }]) };
}

afterEach(() => {
  unmount();
  hooks.refs.length = 0;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("preserves the frost and restores only the animated strip for idle, typing and send bursts", () => {
  const { canvas, cache, show, render } = mount();
  const { ctx } = canvas;
  expect(vi.getTimerCount()).toBe(0);
  show(true);
  expect([canvas.width, canvas.height, cache.width, cache.height]).toEqual([1920, 240, 1920, 148]);
  expect(cache.ctx.drawImage).toHaveBeenCalledExactlyOnceWith(canvas, 0, 0, 1920, 148, 0, 0, 1920, 148);
  expect(Math.max(...ctx.lineTo.mock.calls.map(([, y]) => y))).toBeLessThan(canvas.clientHeight);
  ctx.clearRect.mockClear();
  ctx.lineTo.mockClear();
  vi.advanceTimersByTime(120);
  expect(ctx.drawImage).toHaveBeenCalledWith(cache, 0, 0);
  for (let pulse = 1; pulse <= 16; pulse++) {
    render(pulse, pulse === 16);
    vi.advanceTimersByTime(24);
  }
  vi.advanceTimersByTime(1300);
  expect(ctx.clearRect.mock.calls.length).toBeGreaterThan(40);
  for (const clear of ctx.clearRect.mock.calls) expect(clear).toEqual([0, 0, 1920, 148]);
  const glints = ctx.lineTo.mock.calls.map(([, y]) => y);
  expect(glints.length).toBeGreaterThan(0);
  expect(Math.max(...glints)).toBeLessThan(74);
  for (const [image, , y, , h] of ctx.drawImage.mock.calls) if (image !== cache) expect(y + h).toBeLessThan(74);
  expect(cache.ctx.drawImage).toHaveBeenCalledTimes(1);
});

it("caps tall drafts, reuses sprites on resize, and updates palette and fractional display scale", () => {
  const { canvas, cache, buffers, attrs, win, show, resize, theme } = mount();
  show(true);
  canvas.parentElement.clientHeight = 90;
  resize();
  canvas.parentElement.clientHeight = 300;
  resize();
  expect(cache.ctx.drawImage).toHaveBeenCalledTimes(2);
  expect([canvas.height, cache.height]).toEqual([240, 148]);
  canvas.clientWidth = 505;
  win.devicePixelRatio = 1.25;
  win.dispatchEvent(new Event("resize"));
  expect([canvas.width, canvas.height, cache.width, cache.height]).toEqual([631, 150, 631, 93]);
  expect(buffers).toHaveLength(5);
  attrs["data-theme"] = "light";
  theme();
  attrs["data-palette"] = "ocean";
  theme();
  expect(cache.ctx.drawImage).toHaveBeenCalledTimes(5);
  expect(buffers).toHaveLength(13);
  expect(vi.getTimerCount()).toBe(1);
});

it("stops timers, frees surfaces and skips hidden palette changes, then resumes without stale sparks", () => {
  const { canvas, cache, attrs, doc, motion, show, theme, render, disconnect } = mount(true);
  show(true);
  expect(vi.getTimerCount()).toBe(0);
  motion.matches = false;
  motion.dispatchEvent(new Event("change"));
  let pulse = 0;
  for (const toggle of [
    (off: boolean) => show(!off),
    (off: boolean) => { doc.hidden = off; doc.dispatchEvent(new Event("visibilitychange")); },
    (off: boolean) => { motion.matches = off; motion.dispatchEvent(new Event("change")); },
    (off: boolean) => { attrs["data-palette"] = off ? "hermes" : "omh"; theme(); },
  ]) {
    expect(vi.getTimerCount()).toBe(1);
    toggle(true);
    render(++pulse, true);
    theme();
    canvas.ctx.clearRect.mockClear();
    vi.advanceTimersByTime(500);
    expect(canvas.ctx.clearRect).not.toHaveBeenCalled();
    expect([canvas.width, cache.width, vi.getTimerCount()]).toEqual([0, 0, 0]);
    toggle(false);
    canvas.ctx.lineTo.mockClear();
    vi.advanceTimersByTime(200);
    expect(canvas.ctx.lineTo).not.toHaveBeenCalled();
    render(++pulse);
  }
  unmount();
  show(true);
  theme();
  expect(disconnect).toHaveBeenCalledTimes(3);
  expect([canvas.width, cache.width, vi.getTimerCount()]).toEqual([0, 0, 0]);
});

it("keeps only static frost in a secondary window and resumes a single animation on focus", () => {
  const { canvas, cache, show, win, render, attrs, theme, resize, buffers } = mount(false, false);
  show(true);
  expect(canvas.width).toBe(1920);
  expect(canvas.ctx.lineTo).toHaveBeenCalled();
  expect([buffers.length, cache.width, vi.getTimerCount()]).toEqual([1, 0, 0]);
  win.dispatchEvent(new Event("focus"));
  win.dispatchEvent(new Event("focus"));
  expect([cache.width, vi.getTimerCount()]).toEqual([1920, 1]);
  render(2, true);
  vi.advanceTimersByTime(48);
  win.dispatchEvent(new Event("blur"));
  expect(canvas.ctx.drawImage).toHaveBeenLastCalledWith(cache, 0, 0);
  expect([canvas.width, cache.width, vi.getTimerCount()]).toEqual([1920, 0, 0]);
  canvas.ctx.clearRect.mockClear();
  render(3, true);
  vi.advanceTimersByTime(500);
  expect(canvas.ctx.clearRect).not.toHaveBeenCalled();
  attrs["data-theme"] = "light";
  theme();
  canvas.clientWidth = 390;
  resize();
  expect([canvas.width, cache.width, vi.getTimerCount()]).toEqual([780, 0, 0]);
  win.dispatchEvent(new Event("focus"));
  expect([cache.width, vi.getTimerCount()]).toEqual([780, 1]);
  canvas.ctx.lineTo.mockClear();
  vi.advanceTimersByTime(200);
  expect(canvas.ctx.lineTo).not.toHaveBeenCalled();
  expect(canvas.ctx.drawImage).toHaveBeenCalledWith(cache, 0, 0);
  show(false);
  win.dispatchEvent(new Event("blur"));
  win.dispatchEvent(new Event("focus"));
  expect([canvas.width, cache.width, vi.getTimerCount()]).toEqual([0, 0, 0]);
});
