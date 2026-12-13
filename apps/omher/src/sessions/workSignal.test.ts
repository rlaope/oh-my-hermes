import { describe, expect, it } from "vitest";
import { addBeat, BEAT_GAP_MS, drawsText, HOLD_MS, outputWorking, outputWorkingHeld, printsLines, workChangeAt, type Beat } from "./workSignal";

const enc = new TextEncoder();
const b = (s: string) => enc.encode(s);

/** A terminal fed `chunks` (time, text) and the person's `keys` (times): what outputWorking says every 50 ms from
 *  `from` to `to`, as [time, working] pairs where it changes. */
function run(chunks: [number, string][], keys: number[], to: number, working = outputWorking) {
  let beats: readonly Beat[] = [];
  let keyAt: number | undefined;
  const ev = [...chunks.map(([at, s]) => ({ at, s })), ...keys.map((at) => ({ at, s: null as string | null }))].sort((x, y) => x.at - y.at);
  const flips: [number, boolean][] = [];
  let last = false;
  let i = 0;
  for (let now = 0; now <= to; now += 50) {
    for (; i < ev.length && ev[i]!.at <= now; i++) {
      const e = ev[i]!;
      if (e.s === null) keyAt = e.at;
      else if (drawsText(b(e.s))) beats = addBeat(beats, e.at, printsLines(b(e.s)));
    }
    const w = working(beats, keyAt, now);
    if (w !== last) flips.push([now, w]);
    last = w;
  }
  return flips;
}

const every = (from: number, to: number, step: number, s: (n: number) => string): [number, string][] => {
  const out: [number, string][] = [];
  for (let t = from, n = 0; t <= to; t += step, n++) out.push([t, s(n)]);
  return out;
};

describe("what output is a beat", () => {
  it("escape sequences, whitespace and braille alone draw nothing", () => {
    // Codex's idle stars: cursor moves and colours round braille dots
    expect(drawsText(b("\x1b[3;5H\x1b[38;5;240m⠁\x1b[7;9H⠂ \x1b[0m"))).toBe(false);
    expect(drawsText(b("\x1b[?25l\x1b[?25h\r\n  \t"))).toBe(false);
    expect(drawsText(b("\x1b]0;claude\x07\x1b]9;4;1;50\x1b\\\x1b(B"))).toBe(false);
    expect(drawsText(b(""))).toBe(false);
  });
  it("any word, digit or other character is a beat, braille spinner beside it too", () => {
    expect(drawsText(b("\x1b[2K\r⠋ Computing… (3s)"))).toBe(true);
    expect(drawsText(b("12:00:01"))).toBe(true);
    expect(drawsText(b("✻"))).toBe(true);
    expect(drawsText(b("한"))).toBe(true);
  });
  it("a log prints lines; a redraw in place does not", () => {
    expect(printsLines(b("\r\x1b[K   Compiling serde v1.0.200\r\n"))).toBe(true);
    expect(printsLines(b("test a ... ok\ntest b ... ok\n"))).toBe(true);
    // a status line: save, go to a fixed place, write, restore
    expect(printsLines(b("\x1b7\x1b[1;1H12:00:01\x1b8"))).toBe(false);
    // Ink redraws its region: erase and move up, then the lines again with line feeds
    expect(printsLines(b("\x1b[2K\x1b[1A\x1b[2K\x1b[1A\x1b[2K\r✻ Thinking… (4s)\n\n> \n"))).toBe(false);
    expect(printsLines(b("\x1b[s\x1b[5d\nclock\x1b[u"))).toBe(false);
    expect(printsLines(b("\x1bM\n"))).toBe(false);
    // the keyboard protocol's CSI u is not a cursor restore
    expect(printsLines(b("\x1b[>1u\x1b[?u line\n"))).toBe(true);
    expect(printsLines(b("12:00:01"))).toBe(false);
  });
  it("output closer than BEAT_GAP_MS is one beat, and a line printed in it makes it a line beat", () => {
    let beats = addBeat(undefined, 1_000, false);
    const same = addBeat(beats, 1_000 + BEAT_GAP_MS - 1, false);
    expect(same).toBe(beats);
    beats = addBeat(beats, 1_100, true);
    expect(beats).toEqual([{ at: 1_000, line: true }]);
    beats = addBeat(beats, 1_000 + BEAT_GAP_MS, false);
    expect(beats.length).toBe(2);
    // old beats leave; never more than BEATS_MAX
    expect(addBeat(beats, 100_000, false)).toEqual([{ at: 100_000, line: false }]);
    let many: readonly Beat[] = [];
    for (let t = 0; t < 3_000; t += 100) many = addBeat(many, t, false);
    expect(many.length).toBeLessThanOrEqual(16);
  });
});

describe("whether the output means work", () => {
  it("typing: the echo of keys is never work, during or after", () => {
    // a key every 200 ms for 3 s, each echoed 20 ms later
    const keys = every(1_000, 4_000, 200, () => "").map(([t]) => t);
    const echo = keys.map((t, n): [number, string] => [t + 20, "abcdefghijklmnopq"[n % 17]!]);
    expect(run(echo, keys, 10_000)).toEqual([]);
  });

  it("a focus change's redraw of an agent's screen is one burst: not work", () => {
    expect(run([[1_000, "\x1b[2J\x1b[H> type here"], [1_040, "\x1b[3;1H? for shortcuts"]], [], 6_000)).toEqual([]);
  });

  it("braille-only frames, at any rate, are not work", () => {
    expect(run(every(0, 10_000, 80, (n) => `\x1b[${(n % 5) + 1};${(n % 7) + 1}H${"⠁⠂⠄⡀⢀"[n % 5]}`), [], 10_000)).toEqual([]);
  });

  it("a status line redrawing its clock once a second, with nothing else, is not work", () => {
    expect(run(every(0, 20_000, 1_000, (n) => `\x1b7\x1b[40;1H12:00:${String(n).padStart(2, "0")}\x1b8`), [], 20_000)).toEqual([]);
  });

  it("steady build output is work from its second second until it stops, without a gap", () => {
    const flips = run(every(1_000, 30_000, 300, (n) => `   Compiling crate-${n} v0.1.0\r\n`), [], 40_000);
    expect(flips.length).toBe(2);
    const [on, off] = flips as [[number, boolean], [number, boolean]];
    expect(on[1]).toBe(true);
    expect(on[0]).toBeGreaterThanOrEqual(1_800);
    expect(on[0]).toBeLessThanOrEqual(2_500);
    expect(off[1]).toBe(false);
    // it stops within NEWEST_MS of the last line
    expect(off[0]).toBeGreaterThan(30_000);
    expect(off[0]).toBeLessThanOrEqual(30_000 + 2_250);
  });

  it("a build printing a line every 1.5 s still reads as working throughout", () => {
    const flips = run(every(0, 30_000, 1_500, (n) => `test ${n} ... ok\n`), [], 30_000);
    expect(flips.map(([, w]) => w)).toEqual([true]);
  });

  it("an agent's spinner animating in place is work", () => {
    const flips = run(every(0, 10_000, 100, (n) => `\x1b[2K\r${"✻✶✳✢"[n % 4]} Thinking… (${Math.floor(n / 10)}s)`), [], 14_000);
    expect(flips[0]).toEqual([expect.any(Number), true]);
    expect(flips.length).toBe(2);
  });

  it("one burst then silence, as a command that prints a line and exits: never work, no flap", () => {
    expect(run([[1_000, "hello\r\n"]], [], 8_000)).toEqual([]);
    // a burst spread over half a second is still one burst
    expect(run(every(1_000, 1_500, 100, (n) => `line ${n}\r\n`), [], 8_000)).toEqual([]);
  });

  it("an agent working while the person types: not work while they type, work again once the echo time passes", () => {
    const out = every(0, 20_000, 300, (n) => `step ${n}\r\n`);
    const flips = run(out, [5_000, 5_200, 5_400], 25_000);
    expect(flips.map(([, w]) => w)).toEqual([true, false, true, false]);
    expect(flips[1]![0]).toBe(5_000);
    expect(flips[2]![0]).toBeGreaterThanOrEqual(5_400 + 1_500 + 800);
  });

  it("held as shown: steady build output stays working until HOLD_MS after its last line", () => {
    const flips = run(every(0, 30_000, 300, (n) => `step ${n}\r\n`), [], 40_000, outputWorkingHeld);
    expect(flips.map(([, w]) => w)).toEqual([true, false]);
    // the last line is at 30_000: the raw signal stops within NEWEST_MS, the shown one HOLD_MS after it
    expect(flips[1]![0]).toBeGreaterThanOrEqual(30_000 + HOLD_MS);
    expect(flips[1]![0]).toBeLessThanOrEqual(30_000 + HOLD_MS + 50);
  });

  it("held as shown: an agent quiet for a few seconds mid-run (a tool call that prints nothing) stays working, without a flap", () => {
    // work, 5 s of silence, work again: the raw signal flaps, the shown one flips on once and off HOLD_MS after the end
    const out = [...every(0, 4_000, 300, (n) => `step ${n}\r\n`), ...every(9_000, 12_000, 300, (n) => `step ${n}\r\n`)];
    expect(run(out, [], 20_000).map(([, w]) => w)).toEqual([true, false, true, false]);
    const flips = run(out, [], 20_000, outputWorkingHeld);
    expect(flips.map(([, w]) => w)).toEqual([true, false]);
    expect(flips[1]![0]).toBeGreaterThanOrEqual(12_000 + HOLD_MS - 300);
  });

  it("held as shown: a key after the last work ends the hold at once (the program waits on the person)", () => {
    const flips = run(every(0, 4_000, 300, (n) => `step ${n}\r\n`), [5_000], 12_000, outputWorkingHeld);
    expect(flips.map(([, w]) => w)).toEqual([true, false]);
    expect(flips[1]![0]).toBe(5_000);
  });

  it("counts a line at the span boundary but excludes key echoes and future beats from a historical hold", () => {
    const beats = [{ at: 1_500, line: true }, { at: 2_300, line: false }, { at: 6_000, line: true }];
    expect(outputWorking(beats, 0, 2_299)).toBe(false);
    expect(outputWorking(beats, 0, 2_300)).toBe(true);
    expect(outputWorking(beats, 1, 2_300)).toBe(false);
    expect(outputWorkingHeld(beats, 0, 6_000)).toBe(true);
    expect(outputWorkingHeld(beats, 1, 6_000)).toBe(false);
    expect(outputWorkingHeld(beats, 0, 2_300 + HOLD_MS)).toBe(false);
  });

  it("workChangeAt names the next time the answer can change by the clock alone", () => {
    let beats: readonly Beat[] = [];
    for (let t = 0; t <= 3_000; t += 300) beats = addBeat(beats, t, true);
    const keyAt = 1_000;
    for (let now = 0; now <= 9_000; now += 37) {
      const at = workChangeAt(beats, keyAt, now);
      for (const f of [outputWorking, outputWorkingHeld]) {
        const w = f(beats, keyAt, now);
        if (at === Infinity) {
          expect(f(beats, keyAt, now + 60_000)).toBe(w);
          continue;
        }
        expect(at).toBeGreaterThan(now);
        // nothing changes before it, raw or held
        for (let t = now; t < at; t += 25) expect(f(beats, keyAt, t)).toBe(w);
      }
    }
    expect(workChangeAt([], undefined, 0)).toBe(Infinity);
  });
});
