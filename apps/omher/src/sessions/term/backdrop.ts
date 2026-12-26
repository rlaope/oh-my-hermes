// What is drawn behind the terminals (Settings › Terminal › Background): a gradient or a picture, under a veil of the
// theme's own background. The page draws it, once behind all the panes of a split (sessions.css, `--term-backdrop`),
// and xterm draws no background over it: look.ts gives the terminal the theme `backdropFor` returns.
//
// That theme's background is fully transparent, and its red, green and blue are not the theme's own but the colour the
// text really stands on (the picture's mean under the veil). xterm blends dim text and the selection into it and lifts
// text against it, so with the theme's own colour a dim word would sit in a box.
//
// A picture is loaded once, by id, from the shell's copy (../picture-host.ts). Until it is there, and when it is missing
// or cannot be read, the terminals look as they do with no background.
import type { ITheme } from "@xterm/xterm";
import { pictureHost } from "../picture-host";
import { TERM_VEIL, type TermBackground, type TermFit, type TermSettings } from "./settings";
import { rgbOf, tonesOf, veiled, veilFloor, type Tones } from "./veil";

interface Loaded {
  url: string;
  tones: Tones;
}
/** By id: loaded, on its way, or not to be had. */
const pictures = new Map<string, Loaded | "loading" | "missing">();
const listeners = new Set<() => void>();
let version = 0;

/** Hear that a picture arrived, or turned out to be missing: the terminals take their look again. */
export function onBackdrop(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
/** Grows with each of those (a component reads it to draw again). */
export const backdropVersion = (): number => version;

function settle(id: string, to: Loaded | "missing"): void {
  if (pictures.get(id) !== "loading") {
    // removed or replaced while it came
    if (typeof to === "object") URL.revokeObjectURL(to.url);
    return;
  }
  pictures.set(id, to);
  version++;
  for (const fn of listeners) fn();
}

/** Drop what was loaded for `id` (its copy was removed). */
export function forgetPicture(id: string): void {
  const p = pictures.get(id);
  pictures.delete(id);
  if (typeof p === "object") URL.revokeObjectURL(p.url);
}

/** Pixels read for a picture's tones, each way. Read as they are, not averaged, so a thin bright line still counts. */
const SAMPLE = 256;

export async function decodePicture(url: string): Promise<HTMLImageElement> {
  const img = new Image();
  img.src = url;
  await img.decode();
  return img;
}

async function load(id: string): Promise<void> {
  let url = "";
  try {
    url = URL.createObjectURL(new Blob([await pictureHost()!.read(id)], { type: "image/jpeg" }));
    const img = await decodePicture(url);
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(SAMPLE, img.naturalWidth);
    canvas.height = Math.min(SAMPLE, img.naturalHeight);
    const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    settle(id, { url, tones: tonesOf(ctx.getImageData(0, 0, canvas.width, canvas.height).data)! });
  } catch {
    if (url) URL.revokeObjectURL(url);
    settle(id, "missing");
  }
}

/** Load `id`'s copy if nothing has yet; settled once it is there or known to be missing (at once when it is on its
 *  way already). */
export async function loadPicture(id: string): Promise<void> {
  if (pictures.has(id)) return;
  pictures.set(id, "loading");
  await load(id);
}

function picture(id: string): Loaded | null {
  if (!id || !pictureHost()) return null;
  void loadPicture(id);
  const p = pictures.get(id);
  return typeof p === "object" ? p : null;
}

/** The picked picture's copy is gone or damaged: Settings says so, nothing else does. */
export const pictureMissing = (b: TermBackground): boolean => b.kind === "image" && pictures.get(b.image) === "missing";

const PLACE: Record<TermFit, string> = { cover: "center / cover no-repeat", contain: "center / contain no-repeat", tile: "0 0 / auto repeat" };

/** Enough steps to find the darkest point between two colours, which need not be either of them. */
const STEPS = 32;
function gradientTones(from: string, to: string): Tones | null {
  const [a, b] = [rgbOf(from), rgbOf(to)];
  if (!a || !b) return null;
  const px: number[] = [];
  for (let i = 0; i <= STEPS; i++) px.push(...a.map((v, k) => Math.round(v + ((b[k] - v) * i) / STEPS)), 255);
  return tonesOf(px);
}

/** The layer under the veil, as one CSS background layer, and its tones; null: nothing to draw (now). */
function under(b: TermBackground): { layer: string; tones: Tones } | null {
  if (b.kind === "gradient") {
    const tones = gradientTones(b.from, b.to);
    return tones && { layer: `linear-gradient(${b.angle}deg, ${b.from}, ${b.to})`, tones };
  }
  if (b.kind !== "image") return null;
  const p = picture(b.image);
  return p && { layer: `url("${p.url}") ${PLACE[b.fit]}`, tones: p.tones };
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
export function backdropFor(theme: ITheme, s: TermSettings): Backdrop | null {
  const b = s.background;
  if (b.kind === "none") return null;
  const bg = rgbOf(theme.background);
  const u = bg && under(b);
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
export function resetBackdrop(): void {
  for (const id of [...pictures.keys()]) forgetPicture(id);
}
