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

it("a second tab disabling history notifies live terminals before a subsequent enable", async () => {
  const { win } = browser();
  const settings = await import("./settings");
  const changes: boolean[] = [];
  settings.onTermSettings((s) => changes.push(s.keepHistory));
  for (const keepHistory of [false, true]) {
    win.dispatchEvent(Object.assign(new Event("storage"), { key: settings.TERM_KEY, newValue: JSON.stringify({ keepHistory }) }));
  }
  expect(changes).toEqual([false, true]);
});

it("a stalled settings lock cannot silently enable recording after a later refusal", async () => {
  vi.useFakeTimers();
  const { values } = browser();
  const prefs = await import("./settings");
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
  const prefs = await import("./settings");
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
  const prefs = await import("./settings");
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
  const prefs = await import("./settings");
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
  const prefs = await import("./settings");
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
  const prefs = await import("./settings");
  values.set(prefs.TERM_KEY, JSON.stringify({ keepHistory: "no", programResume: 0, fontSize: 15 }));
  expect(prefs.readTermSettings()).toMatchObject({ keepHistory: false, programResume: false, fontSize: 15 });
});
