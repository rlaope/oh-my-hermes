// park.ts: when a terminal is due, what rules it out, and (on a real, unopened xterm 6) that the snapshot plus its
// extras makes a terminal equal to the one it came from. innerOf reads xterm internals; the round trips fail when an
// xterm bump moves one of them.
import { Terminal, type IBufferCell } from "@xterm/xterm";
import { SerializeAddon } from "@xterm/addon-serialize";
import { Unicode11Addon } from "@xterm/addon-unicode11";
import { describe, expect, it, vi } from "vitest";
import { writeSnapshot } from "./engine";
import { parkSnapshot } from "./park-snapshot";
import { PARK_HIDDEN_MS, PARK_IDLE_MS, PARK_SWEEP_MS, cannotPark, carriedOf, dueToPark, extras, innerOf, putCarried, type Inner } from "./park";

const MIN = 60_000;

describe("dueToPark", () => {
  const now = 10 * MIN;
  it("needs both: off the page for 2 minutes and quiet for 60 s", () => {
    expect(PARK_HIDDEN_MS).toBe(2 * MIN);
    expect(PARK_IDLE_MS).toBe(MIN);
    expect(PARK_SWEEP_MS).toBe(15_000);
    expect(dueToPark({ hiddenAt: now - 2 * MIN, lastOut: now - MIN, now })).toBe(true);
    expect(dueToPark({ hiddenAt: now - 2 * MIN + 1, lastOut: now - 5 * MIN, now })).toBe(false);
    expect(dueToPark({ hiddenAt: now - 5 * MIN, lastOut: now - MIN + 1, now })).toBe(false);
  });
  it("never while on the page", () => {
    expect(dueToPark({ hiddenAt: null, lastOut: 0, now })).toBe(false);
  });
});

const base: Inner = {
  modes: {
    applicationCursorKeysMode: false,
    applicationKeypadMode: false,
    bracketedPasteMode: false,
    insertMode: false,
    mouseTrackingMode: "none",
    originMode: false,
    reverseWraparoundMode: false,
    sendFocusMode: false,
    showCursor: true,
    synchronizedOutputMode: false,
    win32InputMode: false,
    wraparoundMode: true,
  },
  selection: false,
  scrollTop: 0,
  scrollBottom: 23,
  rows: 24,
  cursorHidden: false,
  cursorStyle: undefined,
  cursorBlink: undefined,
  glevel: 0,
  charsets: 0,
  ground: true,
};

describe("cannotPark", () => {
  it("parks a plain terminal, and one in modes the snapshot restores", () => {
    expect(cannotPark(base)).toBeNull();
    expect(cannotPark({ ...base, modes: { ...base.modes, bracketedPasteMode: true, applicationCursorKeysMode: true, wraparoundMode: false } })).toBeNull();
  });
  it("skips what the snapshot cannot restore", () => {
    expect(cannotPark({ ...base, modes: { ...base.modes, mouseTrackingMode: "vt200" } })).toBe("mouse tracking");
    expect(cannotPark({ ...base, modes: { ...base.modes, originMode: true } })).toBe("origin mode");
    expect(cannotPark({ ...base, modes: { ...base.modes, synchronizedOutputMode: true } })).toBe("synchronized output");
    expect(cannotPark({ ...base, selection: true })).toBe("selection");
    expect(cannotPark({ ...base, scrollTop: 2 })).toBe("scroll region");
    expect(cannotPark({ ...base, scrollBottom: 20 })).toBe("scroll region");
    expect(cannotPark({ ...base, glevel: 1 })).toBe("charset");
    expect(cannotPark({ ...base, charsets: 1 })).toBe("charset");
    expect(cannotPark({ ...base, ground: false })).toBe("mid sequence");
  });
});

describe("extras", () => {
  it("the cursor's shape and visibility, which the add-on leaves out", () => {
    expect(extras(base)).toBe("");
    expect(extras({ ...base, cursorStyle: "bar", cursorBlink: true })).toBe("\x1b[5 q");
    expect(extras({ ...base, cursorStyle: "underline", cursorBlink: false })).toBe("\x1b[4 q");
    expect(extras({ ...base, cursorHidden: true })).toBe("\x1b[?25l");
  });
});

const write = (t: Terminal, d: string) => new Promise<void>((r) => t.write(d, r));
const make = (scrollback = 200) => {
  const t = new Terminal({ cols: 60, rows: 12, scrollback, allowProposedApi: true });
  t.loadAddon(new Unicode11Addon());
  t.unicode.activeVersion = "11";
  return t;
};
/** a colour as xterm draws it: its renderers treat the 16- and 256-colour modes as one palette (`38;5;1` draws as
 *  `31`), and the add-on writes an index under 16 in the short form */
const mode = (m: number) => (m === 0x1000000 || m === 0x2000000 ? "palette" : m);
const cell = (c: IBufferCell) => [c.getChars(), c.getWidth(), mode(c.getFgColorMode()), c.getFgColor(), mode(c.getBgColorMode()), c.getBgColor(), c.isBold(), c.isInverse()];
function state(t: Terminal) {
  const b = t.buffer.active;
  const lines: string[] = [];
  const cells: unknown[] = [];
  for (let y = 0; y < b.length; y++) {
    const l = b.getLine(y)!;
    lines.push(l.translateToString(true));
    for (let x = 0; x < t.cols; x += 7) cells.push(cell(l.getCell(x)!));
  }
  return { type: b.type, lines, cells, cursor: [b.cursorX, b.cursorY, b.baseY], viewportY: b.viewportY, modes: t.modes };
}

/** What the engine does to park and make again, minus the page: snapshot + extras + title into a fresh terminal. */
async function roundTrip(bytes: string, more = "\x1b[1;31mnext\x1b[0m line\r\n$ ", scrollTo?: number) {
  const twin = make();
  const a = make();
  let title = "";
  a.onTitleChange((x) => (title = x));
  await write(twin, bytes);
  await write(a, bytes);
  if (scrollTo !== undefined) {
    twin.scrollToLine(scrollTo);
    a.scrollToLine(scrollTo);
  }
  const carried = carriedOf(a);
  expect(carried).not.toBeNull();
  const inner = innerOf(a);
  expect(inner).not.toBeNull();
  expect(cannotPark(inner!)).toBeNull();
  const ser = new SerializeAddon();
  a.loadAddon(ser);
  let snap = ser.serialize() + extras(inner!);
  if (title) snap += `\x1b]2;${title}\x07`;
  a.dispose();
  const b = make();
  let titleB = "";
  b.onTitleChange((x) => (titleB = x));
  await write(b, snap);
  putCarried(b, carried!);
  expect(state(b)).toEqual(state(twin));
  expect(titleB).toBe(title);
  expect(innerOf(b)).toEqual(innerOf(twin));
  // and the program's next bytes land the same in both
  await write(b, more);
  await write(twin, more);
  expect(state(b)).toEqual(state(twin));
}

describe("saving a long scrollback", () => {
  const line = (i: number) => `\x1b[32m${i}\x1b[0m 한글 😀 ${"text ".repeat(7)}\r\n`;
  const text = Array.from({ length: 620 }, (_, i) => line(i)).join("");

  it.each(["", "\x1b[?1049h\x1b[Halternate"])("keeps the add-on's exact bytes, including the last screen %j", async (screen) => {
    const term = make(800);
    const ser = new SerializeAddon();
    term.loadAddon(ser);
    await write(term, text + screen + "\x1b[?2004h\x1b[?25l");
    const suffix = "\x1b[3;4H\x1b]2;title\x07";
    const expected = ser.serialize() + suffix;
    const calls = vi.spyOn(ser, "serialize");
    const snapshot = parkSnapshot(term, ser, suffix);
    expect(new TextDecoder().decode(snapshot)).toBe(expected);
    const ranges = calls.mock.calls.flatMap(([opts]) => (opts?.range ? [opts.range] : []));
    expect(ranges.length).toBeGreaterThan(1);
    expect(ranges.every(({ start, end }) => Number(end) - Number(start) < 128)).toBe(true);
    expect(calls.mock.calls.at(-1)?.[0]?.scrollback).toBeGreaterThan(0);
    term.dispose();
  });

  it("finishes a wrapped row before cutting and retains blank rows at the bottom", async () => {
    const term = make(800);
    const ser = new SerializeAddon();
    term.loadAddon(ser);
    await write(term, "line\r\n".repeat(127) + "x".repeat(66) + "\r\n" + "more\r\n".repeat(128) + "\r\n".repeat(12));
    const expected = ser.serialize();
    const calls = vi.spyOn(ser, "serialize");
    expect(new TextDecoder().decode(parkSnapshot(term, ser, ""))).toBe(expected);
    expect(calls.mock.calls[0]?.[0]?.range).toEqual({ start: 0, end: 128 });
    expect(calls.mock.calls.at(-1)?.[0]?.scrollback).toBe(1);
    term.dispose();
  });

  it.each([
    ["one long wrapped line", "word ".repeat(4100)],
    ["current style", text + "\x1b[31m"],
    ["style across lines", "\x1b[2m" + "dimmed history\r\n".repeat(350) + "\x1b[0m"],
    ["coloured erase", "start\r\n" + ("ordinary\r\n".repeat(4) + "\x1b[42m\x1b[K\x1b[0m\r\n").repeat(80)],
  ])("keeps a single pass when no boundary is safe (%s)", async (_, body) => {
    const term = make(800);
    const ser = new SerializeAddon();
    term.loadAddon(ser);
    await write(term, body);
    const expected = ser.serialize();
    const calls = vi.spyOn(ser, "serialize");
    expect(new TextDecoder().decode(parkSnapshot(term, ser, ""))).toBe(expected);
    expect(calls).toHaveBeenCalledExactlyOnceWith();
    term.dispose();
  });
});

describe("replaying a parked terminal", () => {
  it.each([true, false])("queues the snapshot before program output with document.hidden = %s", async (hidden) => {
    const term = make(800);
    const writes = vi.spyOn(term, "write");
    const n = 16 * 1024;
    const bytes = new Uint8Array(2 * n + 7).fill(120);
    const order: string[] = [];
    const taken = () => order.push("snapshot");
    vi.stubGlobal("document", { hidden });
    try {
      writeSnapshot(term, bytes, taken);
    } finally {
      vi.unstubAllGlobals();
    }
    const queued = writes.mock.calls.slice();
    await new Promise<void>((resolve) => term.write("next", () => {
      order.push("program");
      resolve();
    }));
    term.dispose();
    expect(queued.map(([part]) => part.length)).toEqual(hidden ? [bytes.length] : [n, n, 7]);
    if (hidden) expect(queued[0][0]).toBe(bytes);
    expect(queued.at(-1)?.[1]).toBe(taken);
    expect(order).toEqual(["snapshot", "program"]);
  });

  it("bounds xterm's retained parser buffer while preserving split UTF-8, escapes and write order", async () => {
    const term = make(800);
    const twin = make(800);
    const encoder = new TextEncoder();
    // Split a Korean character and a colour sequence across successive 16 KiB boundaries.
    const n = 16 * 1024;
    const bytes = encoder.encode("x".repeat(8 * n - 1) + "한" + " ".repeat(n - 4) + "\x1b[31m끝");
    const order: string[] = [];
    const more = "\x1b[0m next";
    await new Promise<void>((resolve) => {
      writeSnapshot(term, bytes, () => order.push("snapshot"));
      term.write(more, () => {
        order.push("program");
        resolve();
      });
    });
    expect(order).toEqual(["snapshot", "program"]);
    await new Promise<void>((resolve) => twin.write(bytes, resolve));
    await write(twin, more);
    const replayed = state(term);
    expect(replayed.lines.join("")).toContain("한");
    expect(replayed.lines.join("")).toContain("끝 next");
    expect(replayed).toEqual(state(twin));
    // The parked handle keeps the disposed xterm until it is reopened. Its parser scratch survives reset.
    term.reset();
    term.dispose();
    twin.dispose();
    const core = (term as unknown as { _core: { _inputHandler: { _parseBuffer: Uint32Array } } })._core;
    expect(core._inputHandler._parseBuffer.byteLength).toBeLessThanOrEqual(64 * 1024);
  });
});

describe("snapshot round trip (xterm 6 + addon-serialize 0.14)", () => {
  const plain = Array.from({ length: 40 }, (_, i) => `line ${i} of plain output`).join("\r\n");
  it("plain lines past one screen", () => roundTrip(plain));
  it("SGR colours: 16, 256, true colour, bold, inverse", () =>
    roundTrip(`\x1b[32mgreen\x1b[0m \x1b[1;38;5;208mbold orange\x1b[0m \x1b[38;5;3m256 low\x1b[0m \x1b[48;2;10;20;30mrgb bg\x1b[0m \x1b[7minv\x1b[0m\r\n`.repeat(15)));
  it("wide CJK and emoji", () => roundTrip("한글 漢字 テスト 😀👍 mixed ✅ text\r\n".repeat(20)));
  it("a TUI in the alternate screen with box drawing, a title and a hidden bar cursor", () =>
    roundTrip(
      plain +
        "\x1b]2;claude — repo\x07\x1b[?1049h\x1b[H\x1b[2J\x1b[?25l\x1b[5 q\x1b[?2004h\x1b[?1h" +
        "╭──────────────────────────╮\r\n│ \x1b[1m✻ Welcome\x1b[0m                │\r\n╰──────────────────────────╯\r\n\x1b[36m> \x1b[0mtype here",
    ));
  it("a line rewritten in place", () => roundTrip("before\r\n\x1b[33m⠋\x1b[0m Working (1s)\r\x1b[2K\x1b[33m⠙\x1b[0m Working (2s)\r\x1b[2K  ⎿ done\r\n$ "));

  // found by the run's independent verify: the add-on's snapshot leaves these out
  it("a saved cursor (DECSC) the program restores after the park", () =>
    roundTrip("\x1b[2J\x1b[H\x1b[3J\x1b[4;9H\x1b[33m\x1b7\x1b[0m\x1b[10;25Hhold", "\x1b8RESTORED"));
  it("custom tab stops", () => roundTrip("\x1b[2J\x1b[H\x1b[3J\x1b[3g\x1b[1;5H\x1bH\x1b[1;14H\x1bH\x1b[H", "\tX\tY"));
  it("where the person had scrolled to", () =>
    roundTrip(Array.from({ length: 150 }, (_, i) => `numbered ${i}`).join("\r\n"), "", 12));
  it("a saved cursor in the alternate screen", () =>
    roundTrip("\x1b[?1049h\x1b[H\x1b[2J\x1b[5;7H\x1b7\x1b[1;1Htop", "\x1b8alt"));

  it("innerOf sees a half-read sequence, a selection and a mouse mode", async () => {
    const t = make();
    await write(t, "abc\x1b[3");
    expect(cannotPark(innerOf(t)!)).toBe("mid sequence");
    await write(t, "1mred\x1b[?1000h");
    expect(cannotPark(innerOf(t)!)).toBe("mouse tracking");
    await write(t, "\x1b[?1000l");
    expect(cannotPark(innerOf(t)!)).toBeNull();
    await write(t, "\x1b[2;8r");
    expect(cannotPark(innerOf(t)!)).toBe("scroll region");
    await write(t, "\x1b[r\x1b(0");
    expect(cannotPark(innerOf(t)!)).toBe("charset");
  });

  it("innerOf is null for a terminal that is not xterm 6's shape", () => {
    expect(innerOf({ modes: base.modes } as unknown as Terminal)).toBeNull();
  });

  it("Kitty keyboard modes pushed inside each other pop back to the outer one after the park", async () => {
    const kitty = () => new Terminal({ cols: 60, rows: 12, allowProposedApi: true, vtExtensions: { kittyKeyboard: true } });
    const flags = (t: Terminal) => (t as unknown as { _core: { coreService: { kittyKeyboard: { flags: number } } } })._core.coreService.kittyKeyboard.flags;
    const a = kitty();
    await write(a, "\x1b[>1u\x1b[>3u");
    expect(flags(a)).toBe(3);
    const carried = carriedOf(a)!;
    expect(carried.kitty).toMatchObject({ flags: 3, mainStack: [0, 1] });
    const ser = new SerializeAddon();
    a.loadAddon(ser);
    const snap = ser.serialize() + extras(innerOf(a)!);
    a.dispose();
    const b = kitty();
    await write(b, snap);
    putCarried(b, carried);
    expect(flags(b)).toBe(3);
    await write(b, "\x1b[<u");
    expect(flags(b)).toBe(1);
    await write(b, "\x1b[<u");
    expect(flags(b)).toBe(0);
  });
});
