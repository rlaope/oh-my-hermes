import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The desktop app's notification plugin and event bus, as the page sees them.
const sent: Array<{ id?: number; title: string; body: string }> = [];
let clickListener: ((e: { payload: unknown }) => void) | null = null;
vi.mock("@tauri-apps/plugin-notification", () => ({
  isPermissionGranted: async () => true,
  requestPermission: async () => "granted",
  sendNotification: (o: { id?: number; title: string; body: string }) => void sent.push(o),
}));
vi.mock("@tauri-apps/api/event", () => ({
  listen: async (name: string, fn: (e: { payload: unknown }) => void) => {
    if (name === "note-click") clickListener = fn;
    return () => {};
  },
}));

const focusListeners: Array<() => void> = [];
const g = globalThis as unknown as Record<string, unknown>;

async function load() {
  vi.resetModules();
  return import("./notify");
}
const note = (bot: string) => ({ title: bot, body: "done", bot, tag: `${bot}:message` });
const click = (id: unknown) => clickListener?.({ payload: id });
const focus = () => focusListeners.forEach((fn) => fn());

beforeEach(() => {
  vi.useFakeTimers();
  sent.length = 0;
  clickListener = null;
  focusListeners.length = 0;
  g.window = { __TAURI_INTERNALS__: {}, addEventListener: (t: string, fn: () => void) => t === "focus" && focusListeners.push(fn) };
  g.document = { visibilityState: "hidden", hasFocus: () => false, documentElement: {} };
});
afterEach(() => {
  vi.useRealTimers();
  delete g.window;
  delete g.document;
});

describe("createNoteClicks: a desktop note's click by its number", () => {
  it("hands each click out once, by number, and keeps only the newest", async () => {
    const { createNoteClicks } = await load();
    const clicks = createNoteClicks(2, 10);
    const opened: string[] = [];
    const a = clicks.add(() => opened.push("a"));
    const b = clicks.add(() => opened.push("b"));
    const c = clicks.add(() => opened.push("c"));
    expect([a, b, c]).toEqual([10, 11, 12]);
    expect(clicks.take(a)).toBeUndefined(); // over the cap: dropped
    clicks.take(c)?.();
    expect(clicks.take(c)).toBeUndefined(); // once
    expect(clicks.take("11")).toBeUndefined(); // not a number the shell would send
    clicks.take(b)?.();
    expect(opened).toEqual(["c", "b"]);
    expect(clicks.size()).toBe(0);
  });

  it("numbers stay inside a positive i32 and a note with no click takes a number but keeps nothing", async () => {
    const { createNoteClicks } = await load();
    const clicks = createNoteClicks(5, 0x7fffffff);
    expect(clicks.add()).toBe(0x7fffffff);
    expect(clicks.add(() => {})).toBe(1);
    expect(clicks.size()).toBe(1);
  });
});

describe("showNote in the desktop app: a click opens what the note was about", () => {
  it("the clicked note's own target opens, not the last note's", async () => {
    const { showNote } = await load();
    const opened: string[] = [];
    await showNote(note("kami"), () => opened.push("kami"), true);
    await showNote(note("rex"), () => opened.push("rex"), true);
    expect(sent.map((s) => s.title)).toEqual(["kami", "rex"]);
    const [kami, rex] = sent.map((s) => s.id);
    expect(typeof kami).toBe("number");
    expect(rex).not.toBe(kami);
    click(kami);
    // the click's focus comes with it: the focus fallback must not open "rex" as well
    focus();
    await vi.advanceTimersByTimeAsync(1000);
    expect(opened).toEqual(["kami"]);
    click(kami); // a second click of the same toast opens nothing more
    expect(opened).toEqual(["kami"]);
    click(rex);
    expect(opened).toEqual(["kami", "rex"]);
  });

  it("a click on a note no longer kept opens nothing, and no guessed note on the focus it brings", async () => {
    const { showNote } = await load();
    const opened: string[] = [];
    await showNote(note("kami"), () => opened.push("kami"), true);
    click(123); // a toast left over from an earlier page
    focus();
    await vi.advanceTimersByTimeAsync(1000);
    expect(opened).toEqual([]);
  });

  it("a click the system never reports still opens the note when omher next gets focus", async () => {
    const { showNote } = await load();
    const opened: string[] = [];
    await showNote(note("kami"), () => opened.push("kami"), true);
    focus();
    expect(opened).toEqual([]); // waits a moment for a reported click
    await vi.advanceTimersByTimeAsync(1000);
    expect(opened).toEqual(["kami"]);
  });

  it("a note without focusOpen opens only on its click", async () => {
    const { showNote } = await load();
    const opened: string[] = [];
    await showNote(note("s1"), () => opened.push("s1"));
    focus();
    await vi.advanceTimersByTimeAsync(1000);
    expect(opened).toEqual([]);
    click(sent[0].id);
    expect(opened).toEqual(["s1"]);
  });

  it("a disk or CPU warning opens Settings on its click, never because omher was opened", async () => {
    const { showWarning } = await load();
    const opened: string[] = [];
    await showWarning({ ...note(""), tag: "disk:low" }, () => opened.push("settings"));
    focus();
    await vi.advanceTimersByTimeAsync(1000);
    expect(opened).toEqual([]);
    click(sent[0].id);
    expect(opened).toEqual(["settings"]);
  });

  it("a note with no target is still numbered and keeps nothing", async () => {
    const { showNote } = await load();
    await showNote(note("plain"));
    expect(typeof sent[0].id).toBe("number");
    expect(clickListener).toBeNull(); // nobody needed the clicks yet
  });
});
