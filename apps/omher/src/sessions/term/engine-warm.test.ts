import type { Terminal } from "@xterm/xterm";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const { FakeWebglAddon, FakeUnicodeAddon } = vi.hoisted(() => {
  /** Controllable fake WebglAddon that tracks every instance, disposal, and context-loss callback. */
  class FakeWebglAddon {
    static instances: FakeWebglAddon[] = [];
    disposed = 0;
    private lossListeners: (() => void)[] = [];
    private atlasListeners: (() => void)[] = [];

    constructor(_options?: unknown) {
      FakeWebglAddon.instances.push(this);
    }

    onContextLoss(cb: () => void) {
      this.lossListeners.push(cb);
      return {
        dispose: () => {
          this.lossListeners = this.lossListeners.filter((fn) => fn !== cb);
        },
      };
    }

    onChangeTextureAtlas(cb: () => void) {
      this.atlasListeners.push(cb);
      return {
        dispose: () => {
          this.atlasListeners = this.atlasListeners.filter((fn) => fn !== cb);
        },
      };
    }

    clearTextureAtlas(): void {}

    dispose(): void {
      this.disposed++;
    }

    triggerContextLoss(): void {
      for (const cb of [...this.lossListeners]) cb();
    }
  }

  class FakeUnicodeAddon {
    dispose(): void {}
  }

  return { FakeWebglAddon, FakeUnicodeAddon };
});

type FakeWebglAddonInstance = InstanceType<typeof FakeWebglAddon>;

vi.mock("@xterm/addon-webgl", () => ({ WebglAddon: FakeWebglAddon }));
vi.mock("@xterm/addon-unicode-graphemes", () => ({ UnicodeGraphemesAddon: FakeUnicodeAddon }));
vi.mock("./engine-links", () => ({ attachLinks: () => () => {} }));
vi.mock("./engine-file-links", () => ({ attachFileLinks: () => () => {} }));
vi.mock("./engine-input", () => ({ attachInput: () => () => {} }));
vi.mock("./engine-ime", () => ({ attachIme: () => () => {} }));
vi.mock("./engine-marks", () => ({ attachMarks: () => () => {} }));
vi.mock("./engine-osc52", () => ({ attachOsc52: () => () => {} }));
vi.mock("./engine-find", () => ({ FIND_EVENT: "omher-term-find", makeFinder: () => ({ dispose: () => {} }) }));
vi.mock("./engine-image", () => ({
  attachImages: () => false,
  detachImages: () => {},
  loadImages: () => Promise.resolve(class {}),
  virtualImages: () => null,
}));
vi.mock("./look", () => ({ GPU_OPTIONS: {}, snapBlockGlyphs: () => false, seeThroughCells: () => {}, trueOpacity: () => {}, emptyCanvas: () => {} }));

import {
  afterOpen,
  CELLS_EVENT,
  gpuComing,
  onVisible,
  WEBGL_TOTAL_CAP,
  WEBGL_WARM_GRACE_MS,
  WEBGL_WARM_MAX,
  webglWarmCount,
  webglWarmLimits,
} from "./engine";
import { readTermSettings, resetTermSettings, writeTermSettings, type TermSettings } from "./settings";

const gpuOn: TermSettings = { ...readTermSettings(), gpu: "on", images: false };

interface FakeTermHandle {
  term: Terminal;
  el: HTMLElement;
  undo: () => void;
  addons: FakeWebglAddonInstance[];
  loadAddonCalls: FakeWebglAddonInstance[];
  refreshes: [number, number][];
  cellsEvents: number;
  selectionDrawn: number;
  triggerSelection: () => void;
}

const openHandles: FakeTermHandle[] = [];

function createTerminal(connected = true): FakeTermHandle {
  const addons: FakeWebglAddonInstance[] = [];
  const loadAddonCalls: FakeWebglAddonInstance[] = [];
  const refreshes: [number, number][] = [];
  let cellsEvents = 0;
  let selectionDrawn = 0;

  class RenderService {
    _selectionState = { start: undefined as unknown, end: undefined as unknown, columnSelectMode: false };
    _needsSelectionRefresh = false;
    handleSelectionChanged(start: unknown, end: unknown, columnSelectMode: boolean) {
      this._selectionState = { start, end, columnSelectMode };
      selectionDrawn++;
    }
  }
  const rs = new RenderService();

  const target = new EventTarget();
  const el = Object.assign(target, {
    isConnected: connected,
    querySelectorAll: () => [],
  }) as unknown as HTMLElement;
  el.addEventListener(CELLS_EVENT, () => {
    cellsEvents++;
  });

  const term = {
    rows: 24,
    cols: 80,
    element: el,
    _core: { _renderService: rs },
    loadAddon(addon: unknown) {
      if (addon instanceof FakeWebglAddon) {
        addons.push(addon);
        loadAddonCalls.push(addon);
      }
    },
    refresh(start: number, end: number) {
      refreshes.push([start, end]);
    },
    clearTextureAtlas() {},
  } as unknown as Terminal;

  const undo = afterOpen(term, el, gpuOn);
  const handle: FakeTermHandle = {
    term,
    el,
    undo,
    addons,
    loadAddonCalls,
    refreshes,
    get cellsEvents() {
      return cellsEvents;
    },
    get selectionDrawn() {
      return selectionDrawn;
    },
    triggerSelection() {
      rs.handleSelectionChanged([0, 0], [4, 0], false);
    },
  };
  openHandles.push(handle);
  return handle;
}

/** Flush async dynamic `import("@xterm/addon-webgl")` + `.then()` continuations without advancing fake timers. */
async function flushMicrotasks(): Promise<void> {
  await new Promise<void>((r) => setImmediate(r));
  for (let i = 0; i < 6; i++) await Promise.resolve();
}

describe("engine WebGL MRU keep-warm pool", () => {
  beforeAll(async () => {
    // Prime engine.ts's lazy dynamic import caches (`webglLoad`, `unicodeLoad`) once before fake timers run.
    const warmup = createTerminal(true);
    try {
      // A fixed number of event loop turns can elapse before Vitest resolves the mocked import on Windows.
      await vi.waitFor(() => expect(warmup.loadAddonCalls).toHaveLength(1));
    } finally {
      warmup.undo();
      openHandles.length = 0;
    }
  });

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    FakeWebglAddon.instances = [];
    Object.assign(webglWarmLimits, {
      max: WEBGL_WARM_MAX,
      graceMs: WEBGL_WARM_GRACE_MS,
      totalCap: WEBGL_TOTAL_CAP,
    });
    resetTermSettings();
  });

  afterEach(() => {
    for (const h of openHandles.splice(0)) h.undo();
    Object.assign(webglWarmLimits, {
      max: WEBGL_WARM_MAX,
      graceMs: WEBGL_WARM_GRACE_MS,
      totalCap: WEBGL_TOTAL_CAP,
    });
    resetTermSettings();
    vi.useRealTimers();
  });

  it("exports expected default limits", () => {
    expect(WEBGL_WARM_MAX).toBe(4);
    expect(WEBGL_WARM_GRACE_MS).toBe(20_000);
    expect(WEBGL_TOTAL_CAP).toBe(6);
    expect(webglWarmLimits).toEqual({ max: 4, graceMs: 20_000, totalCap: 6 });
  });

  it("keeps hidden WebGL addon warm within grace period and reuses it on re-show with 0 extra loadAddon calls", async () => {
    const t = createTerminal(true);
    await flushMicrotasks();

    expect(t.loadAddonCalls).toHaveLength(1);
    const addon = t.loadAddonCalls[0]!;
    expect(addon.disposed).toBe(0);
    expect(gpuComing(t.term)).toBe(false);
    expect(webglWarmCount()).toBe(0);

    const cellsBeforeHide = t.cellsEvents;
    onVisible(t.term, false);

    // Hidden terminal still pauses row/selection drawing immediately while keeping WebGL warm.
    t.triggerSelection();
    expect(t.selectionDrawn).toBe(0);
    expect(addon.disposed).toBe(0);
    expect(webglWarmCount()).toBe(1);

    // Still warm partway through grace period.
    vi.advanceTimersByTime(WEBGL_WARM_GRACE_MS / 2);
    expect(addon.disposed).toBe(0);
    expect(webglWarmCount()).toBe(1);

    const refreshesBeforeShow = t.refreshes.length;
    onVisible(t.term, true);

    // Synchronous warm hit: zero loadWebgl/loadAddon calls, zero CELLS_EVENT refit, gpuComing is false.
    expect(webglWarmCount()).toBe(0);
    expect(gpuComing(t.term)).toBe(false);
    expect(t.loadAddonCalls).toHaveLength(1);
    expect(t.loadAddonCalls[0]).toBe(addon);
    expect(addon.disposed).toBe(0);
    expect(t.cellsEvents).toBe(cellsBeforeHide);
    expect(t.refreshes.length).toBeGreaterThan(refreshesBeforeShow);

    // Grace timer was cancelled on show; advancing past grace period keeps addon alive.
    vi.advanceTimersByTime(WEBGL_WARM_GRACE_MS * 2);
    expect(addon.disposed).toBe(0);
    expect(webglWarmCount()).toBe(0);
  });

  it("detaches warm hidden WebGL addon automatically when grace timer expires", async () => {
    const t = createTerminal(true);
    await flushMicrotasks();
    const firstAddon = t.loadAddonCalls[0]!;

    onVisible(t.term, false);
    expect(webglWarmCount()).toBe(1);

    vi.advanceTimersByTime(WEBGL_WARM_GRACE_MS - 1);
    expect(firstAddon.disposed).toBe(0);
    expect(webglWarmCount()).toBe(1);

    vi.advanceTimersByTime(1);
    expect(firstAddon.disposed).toBe(1);
    expect(webglWarmCount()).toBe(0);

    // Re-showing after expiry is a cold miss and attaches a brand-new WebGL addon.
    onVisible(t.term, true);
    expect(gpuComing(t.term)).toBe(true);
    await flushMicrotasks();

    expect(t.loadAddonCalls).toHaveLength(2);
    expect(t.loadAddonCalls[1]).not.toBe(firstAddon);
    expect(gpuComing(t.term)).toBe(false);
  });

  it("evicts oldest (LRU) hidden warm terminal when exceeding WEBGL_WARM_MAX and updates order on reuse", async () => {
    const terms = Array.from({ length: 6 }, () => createTerminal(true));
    await flushMicrotasks();
    const [t1, t2, t3, t4, t5, t6] = terms as [
      FakeTermHandle,
      FakeTermHandle,
      FakeTermHandle,
      FakeTermHandle,
      FakeTermHandle,
      FakeTermHandle,
    ];

    // Hide 4 terminals: all 4 fit in WEBGL_WARM_MAX = 4.
    onVisible(t1.term, false);
    onVisible(t2.term, false);
    onVisible(t3.term, false);
    onVisible(t4.term, false);
    expect(webglWarmCount()).toBe(4);
    for (const h of [t1, t2, t3, t4]) expect(h.loadAddonCalls[0]!.disposed).toBe(0);

    // Hiding a 5th evicts t1 (oldest), keeping t2..t5 warm.
    onVisible(t5.term, false);
    expect(webglWarmCount()).toBe(4);
    expect(t1.loadAddonCalls[0]!.disposed).toBe(1);
    for (const h of [t2, t3, t4, t5]) expect(h.loadAddonCalls[0]!.disposed).toBe(0);

    // Re-showing and re-hiding t2 promotes t2 to MRU so t3 becomes oldest.
    onVisible(t2.term, true);
    expect(t2.loadAddonCalls).toHaveLength(1);
    expect(webglWarmCount()).toBe(3);
    onVisible(t2.term, false);
    expect(webglWarmCount()).toBe(4);

    // Hiding t6 evicts t3 (now oldest), NOT t2.
    onVisible(t6.term, false);
    expect(webglWarmCount()).toBe(4);
    expect(t3.loadAddonCalls[0]!.disposed).toBe(1);
    for (const h of [t2, t4, t5, t6]) expect(h.loadAddonCalls[0]!.disposed).toBe(0);
  });

  it("enforces hard WEBGL_TOTAL_CAP by evicting oldest warm contexts when visible terminals need slots", async () => {
    // Start with 6 attached terminals (at WEBGL_TOTAL_CAP = 6), then hide 4 -> 2 visible + 4 warm = 6.
    const t1 = createTerminal(true);
    const t2 = createTerminal(true);
    const t3 = createTerminal(true);
    const t4 = createTerminal(true);
    const t5 = createTerminal(true);
    const t6 = createTerminal(true);
    await flushMicrotasks();

    onVisible(t1.term, false);
    onVisible(t2.term, false);
    onVisible(t3.term, false);
    onVisible(t4.term, false);
    expect(webglWarmCount()).toBe(4);
    for (const h of [t1, t2, t3, t4, t5, t6]) expect(h.loadAddonCalls[0]!.disposed).toBe(0);

    // Showing a 3rd visible terminal (cold miss) needs a slot -> evicts oldest warm (t1).
    const t7 = createTerminal(false);
    onVisible(t7.term, true);
    expect(t1.loadAddonCalls[0]!.disposed).toBe(1);
    expect(webglWarmCount()).toBe(3);
    await flushMicrotasks();
    expect(t7.loadAddonCalls).toHaveLength(1);
    expect(t2.loadAddonCalls[0]!.disposed).toBe(0);

    // Opening two more visible terminals concurrently evicts t2 and t3 (visible 5 + warm 1 = 6).
    const t8 = createTerminal(false);
    const t9 = createTerminal(false);
    onVisible(t8.term, true);
    onVisible(t9.term, true);
    await flushMicrotasks();

    expect(t8.loadAddonCalls).toHaveLength(1);
    expect(t9.loadAddonCalls).toHaveLength(1);
    expect(t2.loadAddonCalls[0]!.disposed).toBe(1);
    expect(t3.loadAddonCalls[0]!.disposed).toBe(1);
    expect(t4.loadAddonCalls[0]!.disposed).toBe(0);
    expect(webglWarmCount()).toBe(1);
  });

  it("immediately evicts all warm hidden contexts on webglcontextlost for a visible terminal", async () => {
    const t1 = createTerminal(true);
    const t2 = createTerminal(true);
    const visible = createTerminal(true);
    await flushMicrotasks();

    onVisible(t1.term, false);
    onVisible(t2.term, false);
    expect(webglWarmCount()).toBe(2);

    const visibleAddon = visible.loadAddonCalls[0]!;
    visibleAddon.triggerContextLoss();

    // All warm hidden contexts are evicted synchronously before the retry timer fires.
    expect(webglWarmCount()).toBe(0);
    expect(t1.loadAddonCalls[0]!.disposed).toBe(1);
    expect(t2.loadAddonCalls[0]!.disposed).toBe(1);
    expect(visibleAddon.disposed).toBe(1);

    // Visible terminal retries after RETRY_AFTER_MS (2000ms) and gets a fresh addon.
    vi.advanceTimersByTime(2000);
    await flushMicrotasks();
    expect(visible.loadAddonCalls).toHaveLength(2);
    expect(visible.loadAddonCalls[1]!.disposed).toBe(0);
  });

  it("clears timer and decrements webglWarmCount() to 0 when disposing (undo) a warm hidden terminal", async () => {
    const t = createTerminal(true);
    await flushMicrotasks();
    const addon = t.loadAddonCalls[0]!;

    onVisible(t.term, false);
    expect(webglWarmCount()).toBe(1);

    t.undo();
    expect(webglWarmCount()).toBe(0);
    expect(addon.disposed).toBe(1);

    // No dangling grace timer fires later.
    vi.advanceTimersByTime(WEBGL_WARM_GRACE_MS * 2);
    expect(addon.disposed).toBe(1);
    expect(webglWarmCount()).toBe(0);
  });

  it("clears warm contexts and timers when GPU setting is turned off", async () => {
    const t = createTerminal(true);
    await flushMicrotasks();
    const addon = t.loadAddonCalls[0]!;

    onVisible(t.term, false);
    expect(webglWarmCount()).toBe(1);

    writeTermSettings({ gpu: "off" });
    expect(webglWarmCount()).toBe(0);
    expect(addon.disposed).toBe(1);

    vi.advanceTimersByTime(WEBGL_WARM_GRACE_MS * 2);
    expect(addon.disposed).toBe(1);
  });

  it("respects dev/test webglWarmLimits overrides deterministically", async () => {
    webglWarmLimits.max = 2;
    webglWarmLimits.graceMs = 5_000;
    webglWarmLimits.totalCap = 3;

    const t1 = createTerminal(true);
    const t2 = createTerminal(true);
    const t3 = createTerminal(true);
    await flushMicrotasks();

    onVisible(t1.term, false);
    onVisible(t2.term, false);
    expect(webglWarmCount()).toBe(2);

    // 3rd hidden exceeds overridden max=2 -> evicts oldest (t1).
    onVisible(t3.term, false);
    expect(webglWarmCount()).toBe(2);
    expect(t1.loadAddonCalls[0]!.disposed).toBe(1);
    expect(t2.loadAddonCalls[0]!.disposed).toBe(0);
    expect(t3.loadAddonCalls[0]!.disposed).toBe(0);

    // Overridden graceMs=5_000 releases remaining warm contexts at 5s.
    vi.advanceTimersByTime(5_000);
    expect(webglWarmCount()).toBe(0);
    expect(t2.loadAddonCalls[0]!.disposed).toBe(1);
    expect(t3.loadAddonCalls[0]!.disposed).toBe(1);
  });
});
