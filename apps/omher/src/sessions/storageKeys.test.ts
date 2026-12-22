import { afterEach, expect, it, vi } from "vitest";

const key = "omher.terminalScope";
function browser(initial?: string, locks = true) {
  const values = new Map<string, string>(initial ? [[key, initial]] : []);
  const win = Object.assign(new EventTarget(), { __OMHER_RELAY__: "test" });
  vi.stubGlobal("window", win);
  const local = {
    getItem: (k: string) => values.get(k) ?? null,
    setItem: (k: string, v: string) => { values.set(k, v); },
    removeItem: (k: string) => { values.delete(k); },
  };
  vi.stubGlobal("localStorage", local);
  vi.stubGlobal("navigator", locks ? { locks: { request: async (_: string, opts: LockOptions, run: () => void) => {
    await Promise.resolve();
    if (!opts.signal?.aborted) run();
  } } } : {});
  return { values, win, local };
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  vi.useRealTimers();
});

it("leaves desktop keys unchanged", async () => {
  const s = await import("./storageKeys");
  expect(s.rowStorageKey("s2", undefined)).toBe("s2");
  expect(s.panelStorageKey(3, undefined)).toBe("panel-3");
  expect(s.terminalStorageReady()).toBe(true);
});

it("serializes first use and preserves the winner across reloads", async () => {
  const { values, win } = browser();
  const a = await import("./storageKeys");
  vi.resetModules();
  const b = await import("./storageKeys");
  await Promise.all([a.prepareTerminalStorage(), b.prepareTerminalStorage()]);
  const scope = values.get(key);
  expect(scope).toMatch(/^w[a-f0-9]{32}$/);
  expect(a.rowStorageKey("s1", "abcdefgh23")).toBe(scope + "-rabcdefgh23");
  expect(b.rowStorageKey("s9", "abcdefgh23")).toBe(a.rowStorageKey("s1", "abcdefgh23"));
  expect(b.rowStorageKey("s1", "bcdefgha23")).not.toBe(a.rowStorageKey("s1", "abcdefgh23"));
  expect(b.rowStorageKey("s1", undefined)).toBe("");
  const id = a.newPaneId();
  expect(id).toMatch(/^[a-f0-9]{32}$/);
  expect(a.panelStorageKey(1, id)).toBe(b.panelStorageKey(1, id));
  expect(a.panelStorageKey(1, id)).not.toBe(b.panelStorageKey(1, b.newPaneId()));
  expect(a.panelStorageKey(1, "../s1")).toBe("");
  values.delete(key);
  win.dispatchEvent(Object.assign(new Event("storage"), { key, newValue: null }));
  expect(a.terminalStorageReady()).toBe(false);
  expect(b.terminalStorageReady()).toBe(false);
});

it.each(["no lock", "unreadable", "unwritable", "corrupt", "timeout"])("keeps attachments isolated without saving history on %s", async (failure) => {
  vi.useFakeTimers();
  const { local, values } = browser(failure === "corrupt" ? "s1" : undefined, failure !== "no lock");
  const reject = () => { throw new Error("blocked"); };
  if (failure === "unreadable") local.getItem = reject;
  if (failure === "unwritable") local.setItem = reject;
  let late: (() => void) | undefined;
  if (failure === "timeout") vi.stubGlobal("navigator", { locks: { request: (_: string, __: unknown, run: () => void) => new Promise(() => { late = run; }) } });
  const a = await import("./storageKeys");
  const pending = a.prepareTerminalStorage();
  await vi.advanceTimersByTimeAsync(2000);
  await pending;
  late?.();
  expect(a.terminalStorageReady()).toBe(false);
  expect(a.rowStorageKey("s1", "abcdefgh23")).toMatch(/^w[a-f0-9]{32}-rabcdefgh23$/);
  expect(values.get(key)).toBe(failure === "corrupt" ? "s1" : undefined);
});

it("a second tab disabling history notifies live terminals before a subsequent enable", async () => {
  const { win } = browser();
  const settings = await import("./term/settings");
  const changes: boolean[] = [];
  settings.onTermSettings((s) => changes.push(s.keepHistory));
  for (const keepHistory of [false, true]) {
    win.dispatchEvent(Object.assign(new Event("storage"), { key: settings.TERM_KEY, newValue: JSON.stringify({ keepHistory }) }));
  }
  expect(changes).toEqual([false, true]);
});

it("declines the panel lock after a scope change while the grant is pending", async () => {
  const { win } = browser("w" + "1".repeat(32));
  const s = await import("./storageKeys");
  await s.prepareTerminalStorage();
  let grant!: () => void;
  vi.stubGlobal("navigator", { locks: { request: (_: string, __: LockOptions, run: (lock: unknown) => void) =>
    new Promise<void>(resolve => { grant = () => resolve(run({})); }),
  } });
  const result = s.holdPanelStorage(s.panelStorageKey(1, s.newPaneId()));
  win.dispatchEvent(Object.assign(new Event("storage"), { key, newValue: null }));
  grant();
  expect(await result).toBeNull();
});

it("starts without a history lock if the browser never invokes the callback and discards late grants", async () => {
  vi.useFakeTimers();
  browser("w" + "2".repeat(32));
  const s = await import("./storageKeys");
  await s.prepareTerminalStorage();
  let grant!: () => void;
  const released = vi.fn();
  vi.stubGlobal("navigator", { locks: { request: (_: string, __: LockOptions, run: (lock: unknown) => void) =>
    new Promise<void>(resolve => { grant = () => resolve(run({})); }).then(released),
  } });
  const result = s.holdPanelStorage(s.panelStorageKey(1, s.newPaneId()));
  const started = vi.fn();
  void result.then(started);
  await vi.advanceTimersByTimeAsync(1500);
  expect(started).toHaveBeenCalledWith(null);
  grant();
  await vi.advanceTimersByTimeAsync(1);
  expect(released).toHaveBeenCalledOnce();
});

it("releases a panel only after the pane closes and refuses a second tab while it is open", async () => {
  browser("w" + "3".repeat(32));
  const s = await import("./storageKeys");
  await s.prepareTerminalStorage();
  let busy = false;
  vi.stubGlobal("navigator", { locks: { request: async (_: string, opts: LockOptions, run: (lock: unknown) => Promise<void>) => {
    expect(opts.ifAvailable).toBe(true);
    if (busy) return run(null);
    busy = true;
    await run({});
    busy = false;
  } } });
  const panel = s.panelStorageKey(1, s.newPaneId());
  const release = await s.holdPanelStorage(panel);
  expect(release).toBeTypeOf("function");
  expect(await s.holdPanelStorage(panel)).toBeNull();
  release!();
  await Promise.resolve();
  expect(busy).toBe(false);
});

it("keeps the same history boundary across tabs, a clock rollback and restart after a failed clear", async () => {
  const { values } = browser("w" + "4".repeat(32));
  const now = vi.spyOn(Date, "now").mockReturnValue(2000);
  const init = async () => {
    const keys = await import("./storageKeys");
    await keys.prepareTerminalStorage();
    const settings = await import("./term/settings");
    const history = await import("./term/history");
    return { ...history, ...settings };
  };
  const host = {
    historySave: vi.fn(async () => {}),
    historyRead: vi.fn(async () => ({ text: "private", at: 1 })),
    historyRemove: vi.fn(async () => {}),
    historyPrune: vi.fn(async () => {}),
    historyClear: vi.fn(async (_through?: number) => { throw Error("offline"); }),
  };
  try {
    const first = await init();
    first.watchHistorySetting(host);
    first.writeTermSettings({ keepHistory: false });
    first.writeTermSettings({ keepHistory: true });
    expect(await first.flushHistoryNow()).toBe(false);
    const through = host.historyClear.mock.calls[0]?.[0];
    expect(through).toBeGreaterThan(0);
    expect(JSON.parse(values.get(first.TERM_KEY)!)).toMatchObject({ historyThrough: through });
    now.mockReturnValue(1000);
    vi.resetModules();
    const page = await init();
    page.watchHistorySetting(host);
    expect(await page.restoredText(host, "tab")).toBe("");
    expect(host.historyRead).not.toHaveBeenCalled();
    expect(host.historyClear.mock.calls[1]?.[0]).toBe(through);
    page.writeTermSettings({ keepHistory: false });
    expect(host.historyClear.mock.calls.at(-1)?.[0]).toBeGreaterThan(through!);
    await page.flushHistoryNow();
  } finally { now.mockRestore(); }
});

it("a stalled settings lock cannot silently enable recording after a later refusal", async () => {
  vi.useFakeTimers();
  const { values } = browser();
  const prefs = await import("./term/settings");
  const original = JSON.stringify({ keepHistory: false, programResume: false, historyThrough: 90 });
  values.set(prefs.TERM_KEY, original);
  let late: (() => void) | undefined;
  vi.stubGlobal("navigator", { locks: { request: (_: string, __: LockOptions, run: () => void) => new Promise(() => { late = run; }) } });
  prefs.writeTermSettings({ keepHistory: true, programResume: true });
  await vi.advanceTimersByTimeAsync(2500);
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false });
  expect(prefs.termSaveStatus()).toBe("failed");
  late?.();
  expect(values.get(prefs.TERM_KEY)).toBe(original);
});

it("an unrelated edit cannot turn on persistence after removal or a corrupt phone record", async () => {
  const { values, win } = browser();
  const prefs = await import("./term/settings");
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: false, programResume: false, historyThrough: 92 }));
  prefs.readTermSettings();
  values.delete(prefs.TERM_KEY);
  prefs.writeTermSettings({ fontSize: 17 });
  await Promise.resolve();
  expect(JSON.parse(values.get(prefs.TERM_KEY)!)).toMatchObject({ keepHistory: false, programResume: false, fontSize: 17, historyThrough: 92 });
  values.set(prefs.TERM_KEY, "{bad");
  win.dispatchEvent(Object.assign(new Event("storage"), { key: prefs.TERM_KEY, newValue: "{bad" }));
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false });
  prefs.resetTermSettings();
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false });
});

it("a failed request to keep output never rides along with the next font change", async () => {
  const { values, local } = browser();
  const prefs = await import("./term/settings");
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: false, programResume: false }));
  const restore = local.setItem;
  local.setItem = () => { throw Error("full"); };
  prefs.writeTermSettings({ keepHistory: true, programResume: true });
  await Promise.resolve();
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false });
  local.setItem = restore;
  prefs.writeTermSettings({ fontSize: 18 });
  await Promise.resolve();
  expect(JSON.parse(values.get(prefs.TERM_KEY)!)).toMatchObject({ keepHistory: false, programResume: false, fontSize: 18 });
});

it("on waking, refreshes the privacy settings before a delayed event can expose the previous state", async () => {
  const { values, win } = browser();
  const prefs = await import("./term/settings");
  const old = JSON.stringify({ keepHistory: true, programResume: true, historyThrough: 80 });
  values.set(prefs.TERM_KEY, old);
  expect(prefs.readTermSettings().programResume).toBe(true);
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: false, programResume: false, historyThrough: 81 }));
  win.dispatchEvent(new Event("pageshow"));
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false, historyThrough: 81 });
  win.dispatchEvent(Object.assign(new Event("storage"), { key: prefs.TERM_KEY, newValue: old }));
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false, historyThrough: 81 });
});

it("a late conflicting edit cannot approve an older recording opt-in", async () => {
  const { values } = browser();
  const prefs = await import("./term/settings");
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: false, programResume: false, historyThrough: 100 }));
  prefs.writeTermSettings({ keepHistory: true, programResume: true });
  const external = JSON.stringify({ keepHistory: false, programResume: false, historyThrough: 101, fontSize: 18 });
  values.set(prefs.TERM_KEY, external);
  await Promise.resolve();
  expect(prefs.termSaveStatus()).toBe("failed");
  expect(values.get(prefs.TERM_KEY)).toBe(external);
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false, historyThrough: 101, fontSize: 18 });
});

it("malformed privacy bits stay off even if the rest of a phone's record can be read", async () => {
  const { values } = browser();
  const prefs = await import("./term/settings");
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: "no", programResume: 0, fontSize: 15 }));
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false, fontSize: 15 });
});
