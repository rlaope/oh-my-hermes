// Terminal history across restarts: how kept text is drawn back (dim, under a divider), what is kept of a buffer
// (its newest lines, no modes, no alternate screen), the bottom panel's saved tabs, and the Settings switch.
import { Terminal } from "@xterm/xterm";
import { SerializeAddon } from "@xterm/addon-serialize";
import { afterEach, describe, expect, it, vi } from "vitest";
import { feed } from "./engine";
import { dimmed, divider, HISTORY_EVERY_MS, HISTORY_LINES, HISTORY_SPREAD_MS, restoredText, serializeTail, trimTail, type HistoryHost } from "./history";
import { parseTermSettings, resetTermSettings, TERM_DEFAULTS, writeTermSettings } from "./settings";
import { parseSavedTabs } from "../../terminal/state";

const write = (t: Terminal, d: string) => new Promise<void>((r) => t.write(d, r));
const lines = (t: Terminal) => {
  const b = t.buffer.active;
  const out: string[] = [];
  for (let y = 0; y < b.length; y++) out.push(b.getLine(y)?.translateToString(true) ?? "");
  while (out.length && !out[out.length - 1]) out.pop();
  return out;
};

const host = (got: { text: string; at: number } | null): HistoryHost & { calls: string[] } => {
  const calls: string[] = [];
  return {
    calls,
    historySave: async () => void calls.push("save"),
    historyRead: async (k) => (calls.push(`read ${k}`), got),
    historyRemove: async () => void calls.push("remove"),
    historyPrune: async () => void calls.push("prune"),
    historyClear: async () => void calls.push("clear"),
  };
};

afterEach(() => resetTermSettings());

describe("terminal history", () => {
  it("is on by default and a stored off is kept", () => {
    expect(TERM_DEFAULTS.keepHistory).toBe(true);
    expect(parseTermSettings("{}").keepHistory).toBe(true);
    expect(parseTermSettings(JSON.stringify({ keepHistory: false })).keepHistory).toBe(false);
    expect(parseTermSettings(JSON.stringify({ keepHistory: "no" })).keepHistory).toBe(true);
  });

  it("draws kept text faint, even after its own colour changes and resets", async () => {
    const d = dimmed("\x1b[32mgreen\x1b[0m plain\r\n");
    expect(d.startsWith("\x1b[0m\x1b[2m")).toBe(true);
    expect(d).toContain("\x1b[32m\x1b[2mgreen\x1b[0m\x1b[2m plain");
    const t = new Terminal({ cols: 40, rows: 5, allowProposedApi: true });
    await write(t, d + divider(1_700_000_000) + "new");
    const b = t.buffer.active;
    const cell = (y: number, x: number) => b.getLine(y)!.getCell(x)!;
    expect(cell(0, 0).isDim()).toBeTruthy(); // "green"
    expect(cell(0, 6).isDim()).toBeTruthy(); // "plain", after the reset
    expect(lines(t)[2]).toMatch(/^--- restored .+ ---$/);
    expect(cell(2, 0).isDim()).toBeTruthy();
    expect(cell(3, 0).isDim()).toBeFalsy(); // the program's own output is as it prints it
    t.dispose();
  });

  it("keeps the newest lines of the main screen, without modes or a full-screen program's screen", async () => {
    const t = new Terminal({ cols: 30, rows: 10, scrollback: 5000, allowProposedApi: true });
    t.loadAddon(new SerializeAddon());
    let out = "";
    for (let i = 0; i < HISTORY_LINES + 300; i++) out += `row ${i}\r\n`;
    await write(t, out + "\x1b[?2004h\x1b[?1049h\x1b[Hfull screen app");
    const kept = serializeTail(t, SerializeAddon);
    expect(kept).not.toContain("full screen app");
    expect(kept).not.toContain("\x1b[?2004h");
    expect(kept).not.toContain("\x1b[?1049h");
    const back = new Terminal({ cols: 30, rows: 10, scrollback: 5000, allowProposedApi: true });
    await write(back, kept);
    const got = lines(back);
    expect(got.length).toBeLessThanOrEqual(HISTORY_LINES);
    expect(got[got.length - 1]).toBe(`row ${HISTORY_LINES + 299}`);
    expect(got).not.toContain("row 0");
    t.dispose();
    back.dispose();
  });

  it.each([false, true])("replays a full history before live output with document.hidden = %s", async (hidden) => {
    const size = 16 * 1024;
    const row = "x".repeat(78) + "\r\n";
    // The dim prefix takes eight code units. Put an emoji and an SGR across consecutive boundaries.
    const block = row.repeat(Math.floor(size / row.length));
    const first = block.padEnd(size - 9, "a") + "😀한\r\n";
    const second = (first + block).padEnd(2 * size - 10, "b") + "\x1b[31m색\x1b[0m\r\n";
    const body = second + row.repeat(HISTORY_LINES - second.split("\r\n").length) + "last";
    const back = await restoredText(host({ text: body, at: 1_700_000_000 }), "s1");
    expect(back.slice(size - 1, size + 1)).toBe("😀");
    expect(back.slice(2 * size - 2, 2 * size + 3)).toBe("\x1b[31m");
    const make = () => new Terminal({ cols: 100, rows: 12, scrollback: HISTORY_LINES + 10, allowProposedApi: true });
    const term = make();
    const twin = make();
    const order: string[] = [];
    const writes = vi.spyOn(term, "write");
    try {
      vi.stubGlobal("document", { hidden });
      feed(term, back, () => order.push("divider"));
      const queued = writes.mock.calls.length;
      await new Promise<void>((resolve) => feed(term, new TextEncoder().encode("live"), () => {
        order.push("live");
        resolve();
      }));
      await write(twin, back + "live");
      expect(order).toEqual(["divider", "live"]);
      const actual = lines(term);
      expect(actual).toEqual(lines(twin));
      expect(actual.at(-1)).toBe("live");
      expect(serializeTail(term, SerializeAddon)).toBe(serializeTail(twin, SerializeAddon));
      if (hidden) expect(queued).toBe(1);
      else {
        // This scratch space survives parking, including xterm's reset and disposal.
        const core = (term as unknown as { _core: { _inputHandler: { _parseBuffer: Uint32Array } } })._core;
        expect(core._inputHandler._parseBuffer.byteLength).toBeLessThanOrEqual(64 * 1024);
      }
    } finally {
      vi.unstubAllGlobals();
      term.dispose();
      twin.dispose();
    }
  });

  it("gives nothing to write back when nothing was kept, or history is off", async () => {
    expect(await restoredText(host(null), "s1")).toBe("");
    expect(await restoredText(host({ text: "  \r\n", at: 1 }), "s1")).toBe("");
    const h = host({ text: "kept", at: 1 });
    expect(await restoredText(h, "s1")).toContain("kept");
    expect(h.calls).toEqual(["read s1"]);
    writeTermSettings({ keepHistory: false });
    const off = host({ text: "kept", at: 1 });
    expect(await restoredText(off, "s1")).toBe("");
    expect(off.calls).toEqual([]);
  });

  it("a terminal closed while the session ends keeps its history, which goes once that end is called off", async () => {
    const { forgetHistory, trackHistory } = await import("./history");
    const { onEndNotice } = await import("../../app/sessionEnd");
    const removed: string[] = [];
    const h: HistoryHost = { ...host(null), historyRemove: async (k) => void removed.push(k) };
    const t = new Terminal({ cols: 20, rows: 3, allowProposedApi: true });
    trackHistory(h, "gone", () => t);
    trackHistory(h, "back", () => t);
    try {
      // the end begins (no save asked here), and two rows close as their programs die
      await onEndNotice({ ending: true, ttlMs: 120_000 });
      forgetHistory(h, "gone");
      forgetHistory(h, "back");
      expect(removed).toEqual([]);
      // one comes back under the same key meanwhile; then the logoff is cancelled
      trackHistory(h, "back", () => t);
      await onEndNotice({ ending: false, ttlMs: 0 });
      expect(removed).toEqual(["gone"]);
      // a close outside an end removes at once, as before
      forgetHistory(h, "back");
      expect(removed).toEqual(["gone", "back"]);
    } finally {
      await onEndNotice({ ending: false, ttlMs: 0 });
      forgetHistory(h, "gone");
      forgetHistory(h, "back");
      t.dispose();
    }
  });

  it("each save carries when history was last turned on, so the shell can refuse one from before a clear", async () => {
    const { flushHistory, trackHistory, watchHistorySetting } = await import("./history");
    const sent: number[] = [];
    const h: HistoryHost = { ...host(null), historySave: async (_k, _t, since) => void sent.push(since) };
    watchHistorySetting(h);
    const t = new Terminal({ cols: 20, rows: 3, allowProposedApi: true });
    await write(t, "x");
    const tr = trackHistory(h, "s1", () => t);
    // the serializer loads on first use
    await new Promise((r) => setTimeout(r, 50));
    tr.touch();
    flushHistory();
    expect(sent).toHaveLength(1);
    writeTermSettings({ keepHistory: false });
    await new Promise((r) => setTimeout(r, 5));
    writeTermSettings({ keepHistory: true });
    tr.touch();
    flushHistory();
    expect(sent).toHaveLength(2);
    expect(sent[1]).toBeGreaterThan(sent[0]);
    tr.stop();
    t.dispose();
  });

  it("a terminal closed while its save is on its way has its history removed after that save, and one opened again under its key saves", async () => {
    const { flushHistory, forgetHistory, trackHistory } = await import("./history");
    const kept = new Map<string, string>();
    const gates: (() => void)[] = [];
    // the shell runs a save on a worker, so it may start only after a removal sent later has run
    const h: HistoryHost = {
      ...host(null),
      historySave: (k, text) => new Promise<void>((done) => gates.push(() => (kept.set(k, text), done()))),
      historyRemove: async (k) => void kept.delete(k),
    };
    const settled = () => new Promise((r) => setTimeout(r, 0));
    const ts = ["one", "two"].map(() => new Terminal({ cols: 20, rows: 3, allowProposedApi: true }));
    try {
      await write(ts[0], "old");
      await write(ts[1], "other");
      const [a, other] = [trackHistory(h, "s8", () => ts[0]), trackHistory(h, "s9", () => ts[1])];
      // the serializer loads on first use
      await new Promise((r) => setTimeout(r, 50));
      a.touch();
      other.touch();
      flushHistory();
      expect(gates).toHaveLength(2);
      forgetHistory(h, "s8");
      // opened again under the same key before that save ran: its own save waits for the removal
      await write(ts[0], " new");
      trackHistory(h, "s8", () => ts[0]).touch();
      flushHistory();
      await settled();
      for (const run of gates.splice(0)) run();
      await settled();
      expect([...kept.keys()]).toEqual(["s9"]);
      for (const run of gates.splice(0)) run();
      await settled();
      expect(kept.get("s8")).toBe("old new");
      // closed for good, with a save on its way again
      await write(ts[0], "!");
      trackHistory(h, "s8", () => ts[0]).touch();
      flushHistory();
      forgetHistory(h, "s8");
      await settled();
      for (const run of gates.splice(0)) run();
      await settled();
      expect([...kept]).toEqual([["s9", "other"]]);
    } finally {
      forgetHistory(h, "s8");
      forgetHistory(h, "s9");
      for (const t of ts) t.dispose();
    }
  });

  it("the 30-s tick saves each changed terminal in a task of its own, not all of them at once", async () => {
    const { trackHistory, watchHistorySetting } = await import("./history");
    const saved: string[] = [];
    const h: HistoryHost = { ...host(null), historySave: async (k) => void saved.push(k) };
    watchHistorySetting(h);
    const ts = [0, 1, 2].map(() => new Terminal({ cols: 20, rows: 3, allowProposedApi: true }));
    for (const t of ts) await write(t, "x");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    try {
      const trs = ts.map((t, i) => trackHistory(h, `s${i}`, () => t));
      await vi.dynamicImportSettled();
      for (const tr of trs) tr.touch();
      // + 1: a timer set during a fake tick with no delay runs 1 ms later
      // A second snapshot waits for the previous write to settle.
      await vi.advanceTimersByTimeAsync(HISTORY_EVERY_MS + 1);
      expect(saved).toEqual(["s0"]);
      vi.advanceTimersByTime(HISTORY_SPREAD_MS);
      expect(saved).toEqual(["s0", "s1"]);
      vi.advanceTimersByTime(HISTORY_SPREAD_MS);
      expect(saved).toEqual(["s0", "s1", "s2"]);
      // nothing printed since: the next tick saves nothing
      vi.advanceTimersByTime(HISTORY_EVERY_MS + 3 * HISTORY_SPREAD_MS);
      expect(saved).toHaveLength(3);
      for (const tr of trs) tr.stop();
    } finally {
      vi.useRealTimers();
      for (const t of ts) t.dispose();
    }
  });
});

describe("a cleared screen", () => {
  it("is saved again on the next tick though nothing printed (Clear, Reset): a restart does not bring the cleared text back", async () => {
    const { historyChanged, trackHistory, watchHistorySetting } = await import("./history");
    const saved: string[] = [];
    const h: HistoryHost = { ...host(null), historySave: async (k, text) => void saved.push(`${k}:${text.includes("secret") ? "secret" : "clean"}`) };
    watchHistorySetting(h);
    const t = new Terminal({ cols: 20, rows: 3, allowProposedApi: true });
    await write(t, "secret");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    try {
      const tr = trackHistory(h, "s7", () => t);
      await vi.dynamicImportSettled();
      tr.touch();
      // A second snapshot waits for the previous write to settle.
      await vi.advanceTimersByTimeAsync(HISTORY_EVERY_MS + 1);
      expect(saved).toEqual(["s7:secret"]);
      t.reset();
      // nothing printed: without the mark the next tick would keep the old text
      historyChanged(t);
      // A second snapshot waits for the previous write to settle.
      await vi.advanceTimersByTimeAsync(HISTORY_EVERY_MS + 1);
      expect(saved).toEqual(["s7:secret", "s7:clean"]);
      tr.stop();
    } finally {
      vi.useRealTimers();
      t.dispose();
    }
  });
});

describe("the bottom panel's saved tabs", () => {
  it("come back with their folders, checked, as restored one-pane tabs", () => {
    const raw = JSON.stringify({ tabs: [{ key: 3, cwd: "/home/you/code/api" }, { key: 5, cwd: null }, { key: 3, cwd: "/dup" }, { key: "x" }, { key: 7, cwd: "relative/path" }], active: 5 });
    expect(parseSavedTabs(raw)).toEqual({
      tabs: [
        { key: 3, want: "/home/you/code/api", cwd: null, layout: { pane: 3 }, panes: [{ id: 3, want: "/home/you/code/api", cwd: null, restored: true }], focus: 3 },
        { key: 5, want: null, cwd: null, layout: { pane: 5 }, panes: [{ id: 5, want: null, cwd: null, restored: true }], focus: 5 },
        { key: 7, want: null, cwd: null, layout: { pane: 7 }, panes: [{ id: 7, want: null, cwd: null, restored: true }], focus: 7 },
      ],
      active: 5,
    });
    for (const bad of [null, "", "{", "[]", "42", JSON.stringify({ tabs: "x" })]) expect(parseSavedTabs(bad)).toEqual({ tabs: [], active: null });
    expect(parseSavedTabs(JSON.stringify({ tabs: [{ key: 2, cwd: "/a" }], active: 9 })).active).toBe(2);
  });
});

describe("trimTail", () => {
  const old = (s: string) => s.replace(/(?:\s|\x1b\[[0-9;]*m)+$/, "");
  it("drops the trailing whitespace and colour escapes, as the regex it replaces did", () => {
    const cases = [
      "",
      "plain",
      "line  \r\n  \r\n",
      "text\x1b[0m",
      "text \x1b[38;5;12m  \x1b[0m\r\n\x1b[m ",
      "\x1b[0m   ",
      "keep\x1b[2Jm",
      "ends in m",
      "a\x1b[1;2",
      "[0m",
      "x\u00a0\t",
    ];
    for (const c of cases) expect(trimTail(c)).toBe(old(c));
  });
  it("keeps every line of a footer padded with long space runs, in time linear in its length", () => {
    const line = `status${" ".repeat(200)}right\r\n`;
    const text = line.repeat(2000) + " ".repeat(300);
    expect(trimTail(text)).toBe(line.repeat(2000).replace(/\r\n$/, ""));
  });
});
