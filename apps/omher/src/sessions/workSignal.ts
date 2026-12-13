// Whether a terminal's output means its program is working, not just that something was drawn. Any output used to
// count: the echo of the person's own typing, a focus change's redraw, the braille "stars" Codex scatters round its
// prompt while it waits, and a status line that redraws its clock every second all lit the row's spinner and held
// the computer awake. The rule here (numbers from 2rami/kasaterm's output heartbeat, written fresh):
//
// - a chunk of output is a beat only when it draws something: a chunk of nothing but escape sequences, whitespace,
//   control characters and braille pattern characters (U+2800 to U+28FF) is not one (`drawsText`);
// - beats closer together than BEAT_GAP_MS are one beat (one redraw often arrives as several reads);
// - the output is working when, counting only beats that came KEY_MS or more after the person's last key, there are
//   at least two within WINDOW_MS, spanning at least SPAN_MS (one burst, such as a command that prints a line and
//   exits, is not work), the newest within NEWEST_MS, and no key in the last KEY_MS (a key's echo is not work);
// - and the beats are not only a redraw in place at about once a second: some beat in the window printed new lines
//   (`printsLines`: a line feed with no move back up or to a fixed place, as a build's log does), or the beats come
//   faster than a clock (FAST_BEATS in the window, as every agent's spinner does while it works). kasaterm pairs its
//   heartbeat with a spinner it finds on the screen; omher does not read the screen for this, so it tells a status
//   line's 1 Hz clock from work by this instead;
// - for what the person sees (a row's spinner, the split card's edge, keep-awake) output that read as work keeps
//   reading so for HOLD_MS after its newest beat, unless the person pressed a key since: a CLI goes quiet for seconds
//   mid-run, and the spinner must not go off and on with it (`outputWorkingHeld`). Decisions that wait for the
//   program to be done (a bot's prompt typed in, the restart warning, an agent's own state) read the signal without
//   the hold (`outputWorking`), so they do not wait 6 s longer.
//
// This signal can only say "working". It never lowers what a stronger source says: a program's own OSC 9;4 progress
// report keeps its meaning (termActivity.ts `flowing`).

/** One beat: when it came, and whether that output printed new lines (a log) rather than redrawing in place. */
export interface Beat {
  at: number;
  line: boolean;
}

/** Output closer together than this is one beat. */
export const BEAT_GAP_MS = 250;
/** The window beats are counted in. */
export const WINDOW_MS = 3_500;
/** The first and the newest beat in the window are at least this far apart: one burst is not work. */
export const SPAN_MS = 800;
/** The newest beat is at most this old (a 1 Hz redraw's two ticks and some slack). */
export const NEWEST_MS = 2_200;
/** A key from the person this recent means the output is its echo; beats this soon after a key never count. */
export const KEY_MS = 1_500;
/** Beats in the window that come faster than a clock's once a second: a spinner animating, not a status line. */
export const FAST_BEATS = 6;
/** Output that read as work keeps reading so this long after its newest beat (`outputWorkingHeld`): a CLI's quiet
 *  stretch mid-run (the same 6 s agentState.ts gives an open turn with no growth, QUIET_CLOSE_MS). */
export const HOLD_MS = 6_000;
/** How long a beat is kept: the window, again for every moment of the hold (the hold looks back at the window that
 *  read as work). */
const KEEP_MS = WINDOW_MS + HOLD_MS;
/** Beats kept per terminal: more than KEEP_MS can hold at BEAT_GAP_MS. */
export const BEATS_MAX = 40;

const ESC = 0x1b;

/** Whether output `buf` draws anything: a character that is not whitespace, a control character or braille, outside
 *  escape sequences (CSI, OSC/DCS/APC/PM/SOS up to BEL or ST, and the short `ESC <intermediates> <final>` forms). */
export function drawsText(buf: Uint8Array): boolean {
  let i = 0;
  while (i < buf.length) {
    const b = buf[i]!;
    if (b === ESC) {
      i = skipEscape(buf, i);
      continue;
    }
    // a braille pattern character in UTF-8: E2 A0..A3 80..BF
    if (b === 0xe2 && (buf[i + 1]! & 0xfc) === 0xa0 && (buf[i + 2]! & 0xc0) === 0x80) {
      i += 3;
      continue;
    }
    if (b <= 0x20 || b === 0x7f) {
      i++;
      continue;
    }
    return true;
  }
  return false;
}

/** The index just past the escape sequence that starts at `i` (an ESC). */
function skipEscape(buf: Uint8Array, i: number): number {
  const kind = buf[i + 1];
  if (kind === undefined) return i + 1;
  if (kind === 0x5b) {
    // CSI: parameters and intermediates up to the final byte (0x40..0x7E)
    let j = i + 2;
    while (j < buf.length && !(buf[j]! >= 0x40 && buf[j]! <= 0x7e)) j++;
    return j + 1;
  }
  if (kind === 0x5d || kind === 0x50 || kind === 0x5f || kind === 0x5e || kind === 0x58) {
    // OSC, DCS, APC, PM, SOS: up to BEL or ST (ESC \)
    let j = i + 2;
    while (j < buf.length) {
      if (buf[j] === 0x07) return j + 1;
      if (buf[j] === ESC && buf[j + 1] === 0x5c) return j + 2;
      j++;
    }
    return j;
  }
  // ESC, any intermediates (0x20..0x2F, as in `ESC ( B`), then one final byte
  let j = i + 1;
  while (j < buf.length && buf[j]! >= 0x20 && buf[j]! <= 0x2f) j++;
  return j + 1;
}

/** Whether output `buf` prints new lines, as a log does: it has a line feed, and it never moves the cursor up or to a
 *  fixed place (CSI A, F, H, f, d; a plain CSI u or ESC 8 restoring a saved cursor; ESC M, reverse index), which is
 *  how a program redraws a region it drew before (a status line, a spinner, a full-screen view). */
export function printsLines(buf: Uint8Array): boolean {
  let feed = false;
  let i = 0;
  while (i < buf.length) {
    const b = buf[i]!;
    if (b === 0x0a) feed = true;
    if (b !== ESC) {
      i++;
      continue;
    }
    const kind = buf[i + 1];
    if (kind === 0x38 || kind === 0x4d) return false; // ESC 8, ESC M
    const end = skipEscape(buf, i);
    if (kind === 0x5b && end - 1 < buf.length) {
      const final = buf[end - 1];
      if (final === 0x41 || final === 0x46 || final === 0x48 || final === 0x66 || final === 0x64) return false;
      // CSI u with no parameters restores the cursor; with them (`CSI > 1 u`, `CSI ? u`) it is the keyboard protocol
      if (final === 0x75 && end - 1 === i + 2) return false;
    }
    i = end;
  }
  return feed;
}

/** `beats` with a beat at `at` added: merged into the last one when within BEAT_GAP_MS (a line printed then makes it
 *  a line beat), beats older than KEEP_MS dropped, at most BEATS_MAX kept. The same array when nothing changed. */
export function addBeat(beats: readonly Beat[] | undefined, at: number, line: boolean): readonly Beat[] {
  const list = beats ?? [];
  const last = list[list.length - 1];
  if (last && at - last.at < BEAT_GAP_MS) {
    if (!line || last.line) return list;
    return [...list.slice(0, -1), { at: last.at, line: true }];
  }
  const kept = list.filter((b) => at - b.at < KEEP_MS);
  kept.push({ at, line });
  return kept.length > BEATS_MAX ? kept.slice(kept.length - BEATS_MAX) : kept;
}

/** Whether a terminal's output means work at `now`, from its beats and the person's last key there, with no hold:
 *  what a decision that waits for the program to be done reads. Pure. */
export function outputWorking(beats: readonly Beat[] | undefined, keyAt: number | undefined, now: number): boolean {
  return beatsWork(beats, keyAt, now);
}

/** `outputWorking` as the person sees it: once the newest beat read as work, it keeps reading so for HOLD_MS after
 *  that beat, through a quiet stretch of the program's own (a tool call that prints nothing, a model waiting on its
 *  first token): the row's spinner and lane went off and on with every such pause (owner, 2026-12-02). A key from
 *  the person after that beat ends the hold at once: the program waits on them. Pure. */
export function outputWorkingHeld(beats: readonly Beat[] | undefined, keyAt: number | undefined, now: number): boolean {
  if (beatsWork(beats, keyAt, now)) return true;
  if (!beats) return false;
  // the newest beat at which the output read as work, within HOLD_MS and with no key since: a lone beat that starts
  // the next stretch of work is no work yet by itself, and must not end the hold of the stretch before it
  for (let i = beats.length - 1; i >= 0; i--) {
    const b = beats[i]!;
    if (b.at > now) continue;
    if (now - b.at >= HOLD_MS || (keyAt !== undefined && keyAt >= b.at)) return false;
    if (beatsWork(beats, keyAt, b.at)) return true;
  }
  return false;
}

/** The rule above at `now` itself, with no hold. */
function beatsWork(beats: readonly Beat[] | undefined, keyAt: number | undefined, now: number): boolean {
  if (!beats?.length) return false;
  if (keyAt !== undefined && now - keyAt < KEY_MS) return false;
  // addBeat keeps chronological order. Walk back only through the eligible window, including
  // when checking a past beat for the hold, without building a filtered array for each check.
  let newest = 0;
  let count = 0;
  let line = false;
  for (let i = beats.length - 1; i >= 0; i--) {
    const b = beats[i]!;
    if (b.at > now) continue;
    if (now - b.at >= WINDOW_MS || (keyAt !== undefined && b.at < keyAt + KEY_MS)) break;
    if (count === 0) {
      if (now - b.at >= NEWEST_MS) return false;
      newest = b.at;
    }
    count++;
    line ||= b.line;
    if (newest - b.at >= SPAN_MS && (line || count >= FAST_BEATS)) return true;
  }
  return false;
}

/** When `outputWorking` or `outputWorkingHeld` can next give a different answer with no new beat or key (the newest
 *  beat ages out, a beat leaves the window or its hold, a key's echo time passes): ms since epoch, Infinity when
 *  neither can. */
export function workChangeAt(beats: readonly Beat[] | undefined, keyAt: number | undefined, now: number): number {
  if (!beats?.length) return Infinity;
  let next = Infinity;
  const at = (t: number) => {
    if (t > now && t < next) next = t;
  };
  if (keyAt !== undefined) at(keyAt + KEY_MS);
  at(beats[beats.length - 1]!.at + NEWEST_MS);
  for (const b of beats) {
    at(b.at + WINDOW_MS);
    at(b.at + HOLD_MS);
  }
  return next;
}
