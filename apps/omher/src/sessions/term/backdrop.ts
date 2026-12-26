// What is drawn behind the terminals (Settings › Terminal › Background): a gradient or a picture, under a veil of the
// theme's own background. The page draws it, once behind all the panes of a split (sessions.css, `--term-backdrop`),
// and xterm draws no background over it: look.ts gives the terminal the theme `backdropFor` returns.
//
// That theme's background is fully transparent, and its red, green and blue are not the theme's own but the colour the
// text really stands on (the picture's mean under the veil). xterm blends dim text and the selection into it and lifts
// text against it, so with the theme's own colour a dim word would sit in a box.
//
// A picture is loaded once from its theme's folder (../theme-host.ts), and blurred then if the theme softens it. Until it
// is there, and when it cannot be read, the terminals look as they do with no background; when a picture that was there
// is replaced by one that cannot be read, the old one stays.
import type { ITheme } from "@xterm/xterm";
import { themeHost } from "../theme-host";
import { decodePicture, fitWithin, isJpeg, MAX_SIDE, pixelsOf, redraw, SOFT_SIDE } from "./picture";
import { TERM_VEIL, type TermFit } from "./theme-files";
import type { TermBackground, TermLook } from "./themes";
import { rgbOf, tonesOf, veiled, veilFloor, type Tones } from "./veil";

type Image = Extract<TermBackground, { type: "image" }>;
interface Loaded {
  /** which picture, softened how */
  file: string;
  url: string;
  /** how wide one repeat is, whatever was done to the pixels */
  width: number;
  /** of every pixel that is drawn */
  tones: Tones;
  /** the theme background that was drawn behind it; null: a JPEG, which covers it whole */
  over: string | null;
}
/** By theme: the picture asked for, and the one there is. */
interface Slot {
  want: string;
  now: Loaded | null;
  failed: boolean;
  /** one at a time: while a colour is dragged, only the last one asked for is drawn */
  loading: Promise<unknown>;
}
const slots = new Map<string, Slot>();
/** Themes whose picture is kept in memory: the ones for the dark and the light app theme, and two looked at. */
const MAX_SLOTS = 4;
const listeners = new Set<() => void>();
let version = 0;

/** Hear that a picture arrived, or turned out not to be one: the terminals take their look again. */
export function onBackdrop(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
/** Grows with each of those (a component reads it to draw again). */
export const backdropVersion = (): number => version;

// later, not now: what is on the screen may draw with it for a moment yet
const release = (p: Loaded | null) => void (p && setTimeout(() => URL.revokeObjectURL(p.url), 1000));

async function load({ id, soften }: Image, file: string, over: string): Promise<Loaded> {
  let bytes: ArrayBuffer | Uint8Array = await themeHost()!.picture(id);
  const jpeg = isJpeg(bytes);
  let url = URL.createObjectURL(new Blob([bytes]));
  try {
    let img = await decodePicture(url);
    const [width] = fitWithin(img.naturalWidth, img.naturalHeight, MAX_SIDE);
    // only a JPEG is drawn as it came: a PNG or a WebP could move, and may be partly clear
    if (!jpeg || soften !== "none" || width < img.naturalWidth) {
      const soft = soften !== "none";
      bytes = await redraw(bytes, soft ? SOFT_SIDE : MAX_SIDE, soften, over, soft || jpeg ? "image/jpeg" : "image/png");
      URL.revokeObjectURL(url);
      url = URL.createObjectURL(new Blob([bytes as BlobPart]));
      img = await decodePicture(url);
    }
    return { file, url, width, over: jpeg ? null : over, tones: tonesOf(pixelsOf(img))! };
  } catch (e) {
    URL.revokeObjectURL(url);
    throw e;
  }
}

function picture(b: Image, over: string): Loaded | null {
  if (!b.picture || !themeHost()) return null;
  let slot = slots.get(b.id);
  const file = `${b.picture}/${b.soften}`;
  const want = `${file}/${over}`;
  if (slot) slots.delete(b.id); // to the end: the last one asked for is the last to go
  else slot = { want: "", now: null, failed: false, loading: Promise.resolve() };
  slots.set(b.id, slot);
  for (const [id, old] of slots) {
    if (slots.size <= MAX_SLOTS) break;
    slots.delete(id);
    old.want = "";
    release(old.now);
  }
  // a picture that is not a JPEG is drawn again on another background, as it may be partly clear
  if (slot.now?.file === file && (slot.now.over ?? over) === over) {
    slot.want = want; // whatever was asked for in between, and failed or is still on its way
    slot.failed = false;
  } else if (slot.want !== want) {
    const s = slot;
    s.want = want;
    s.failed = false;
    s.loading = s.loading
      .then(() => (s.want === want ? load(b, file, over) : null))
      .catch(() => null)
      .then((p) => {
        if (s.want !== want) return release(p); // replaced or let go while it came
        s.failed = !p;
        if (p) {
          release(s.now);
          s.now = p;
        }
        version++;
        for (const fn of listeners) fn();
      });
  }
  return slot.now;
}

/** The theme's picture is there but cannot be drawn: Settings says so, nothing else does. */
export const pictureFailed = (b: TermBackground | undefined): boolean => b?.type === "image" && !!slots.get(b.id)?.failed;

const PLACE: Record<TermFit, (width: number) => string> = {
  cover: () => "center / cover no-repeat",
  contain: () => "center / contain no-repeat",
  tile: (width) => `0 0 / ${width}px auto repeat`,
};

/** Enough steps to find the darkest point between two colours, which need not be either of them. */
const STEPS = 32;
export function gradientTones(from: string, to: string): Tones | null {
  const [a, b] = [rgbOf(from), rgbOf(to)];
  if (!a || !b) return null;
  const px: number[] = [];
  for (let i = 0; i <= STEPS; i++) px.push(...a.map((v, k) => Math.round(v + ((b[k] - v) * i) / STEPS)), 255);
  return tonesOf([px]);
}

/** The layer under the veil, as one CSS background layer, and its tones; null: nothing to draw (now). */
function under(b: Exclude<TermBackground, { type: "none" }>, own: string): { layer: string; tones: Tones } | null {
  if (b.type === "gradient") {
    const tones = gradientTones(b.from, b.to);
    return tones && { layer: `linear-gradient(${b.angle}deg, ${b.from}, ${b.to})`, tones };
  }
  const p = picture(b, own);
  return p && { layer: `url("${p.url}") ${PLACE[b.fit](p.width)}`, tones: p.tones };
}

export interface Backdrop {
  /** the theme a terminal draws with over it */
  theme: ITheme;
  /** the colour its text stands on, opaque: for what must cover a cell or sit on the terminal as its own surface */
  solid: string;
  /** the CSS `background` of the box behind the terminals */
  css: string;
  /** the veil in force, and the least this picture and theme allow */
  veil: number;
  floor: number;
}

/** One per theme object: a terminal handed an equal but new theme would draw all its glyphs again. */
const made = new WeakMap<ITheme, { key: string; backdrop: Backdrop }>();

/** What the terminals draw over with these settings; null: no background, everything as it is without this file. */
export function backdropFor(theme: ITheme, { background: b }: TermLook): Backdrop | null {
  if (!b || b.type === "none") return null;
  const bg = rgbOf(theme.background);
  const u = bg && under(b, theme.background!);
  if (!bg || !u) return null;
  const key = `${u.layer}|${b.veil}`;
  const had = made.get(theme);
  if (had?.key === key) return had.backdrop;
  const own = theme.background!;
  const floor = Math.max(TERM_VEIL.min, veilFloor(u.tones, own, theme.foreground ?? "#ffffff"));
  const veil = Math.max(floor, b.veil);
  const solid = veiled(u.tones, own, veil);
  const cover = `rgba(${bg.join(", ")}, ${veil})`;
  const backdrop: Backdrop = {
    theme: { ...theme, background: `${solid}00` },
    solid,
    css: `linear-gradient(${cover}, ${cover}), ${u.layer}, ${own}`,
    veil,
    floor,
  };
  made.set(theme, { key, backdrop });
  return backdrop;
}

/** Tests: forget every picture. */
export const resetBackdrop = (): void => slots.clear();
