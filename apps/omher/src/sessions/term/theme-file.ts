// A terminal theme as a file people can pass on: a folder with `theme.json` and at most one picture beside it. This is
// its format, version 1, and the check every such file goes through before anything of it is used. It comes from
// somebody else, so the check is strict: a field that is missing, unknown, of the wrong type or out of range refuses
// the whole file, and the picture can only be a plain file name in the same folder.
import { cleanHex, TERM_CUSTOM_KEYS, TERM_FITS, TERM_SOFTENS, TERM_VEIL, type TermCustomKey, type TermFit, type TermSoften } from "./settings";

export type ThemeFileBackground =
  | { type: "none" }
  /** two `#rrggbb` colours, a CSS angle in whole degrees and, when it is not omher's default, the veil */
  | { type: "gradient"; from: string; to: string; angle: number; veil?: number }
  | { type: "image"; file: string; fit: TermFit; soften: TermSoften; veil: number };

export interface ThemeFile {
  version: 1;
  id: string;
  name: string;
  author: string;
  license: string;
  kind: "dark" | "light";
  /** left out, or a slot left out: omher's own colour of that kind */
  colors?: Partial<Record<TermCustomKey, string>>;
  background: ThemeFileBackground;
}

/** A theme, or the field that refused it (`background.file`; "" for the file as a whole). */
export type ThemeFileResult = { ok: true; theme: ThemeFile } | { ok: false; at: string };

/** Longer than any real one: 21 colours and a few names. */
export const THEME_FILE_MAX = 16 * 1024;

class Refused extends Error {}
const refuse = (at: string): never => {
  throw new Refused(at);
};
type Fields = Record<string, unknown>;

/** `v` as an object holding `must`, maybe some of `may`, and nothing else. */
function fields(v: unknown, at: string, must: readonly string[], may: readonly string[] = []): Fields {
  if (!v || typeof v !== "object" || Array.isArray(v)) return refuse(at);
  const path = (k: string) => (at ? `${at}.${k}` : k);
  for (const k of must) if (!Object.hasOwn(v, k)) refuse(path(k));
  for (const k of Object.keys(v)) if (!must.includes(k) && !may.includes(k)) refuse(path(k));
  return v as Fields;
}
const text = (v: unknown, at: string, max: number): string => (typeof v === "string" && v === v.trim() && v.length > 0 && v.length <= max && !/\p{C}/u.test(v) ? v : refuse(at));
const match = (v: unknown, at: string, re: RegExp): string => (typeof v === "string" && re.test(v) ? v : refuse(at));
const one = <T extends string>(v: unknown, at: string, list: readonly T[]): T => list.find((x) => x === v) ?? refuse(at);
const within = (v: unknown, at: string, min: number, max: number): number => (typeof v === "number" && v >= min && v <= max ? v : refuse(at));
const hex = (v: unknown, at: string): string => (typeof v === "string" && v.startsWith("#") && cleanHex(v)) || refuse(at);
/** A picture beside `theme.json`: letters, digits, dots, hyphens and underscores, never a path, a hidden file or a
 *  name Windows keeps for a device. */
const FILE = /^(?!(?:con|prn|aux|nul|com\d|lpt\d)\.)[a-z0-9][a-z0-9._-]{0,95}\.(?:png|jpe?g|webp)$/i;

function background(v: unknown): ThemeFileBackground {
  const at = "background";
  const type = one((v as Fields | null)?.type, `${at}.type`, ["none", "gradient", "image"]);
  if (type === "none") {
    fields(v, at, ["type"]);
    return { type };
  }
  const veil = (o: Fields) => within(o.veil, `${at}.veil`, TERM_VEIL.min, TERM_VEIL.max);
  if (type === "gradient") {
    const o = fields(v, at, ["type", "from", "to", "angle"], ["veil"]);
    const angle = within(o.angle, `${at}.angle`, 0, 360);
    if (!Number.isInteger(angle)) refuse(`${at}.angle`);
    return { type, from: hex(o.from, `${at}.from`), to: hex(o.to, `${at}.to`), angle, ...(o.veil === undefined ? {} : { veil: veil(o) }) };
  }
  const o = fields(v, at, ["type", "file", "fit", "soften", "veil"]);
  return { type, file: match(o.file, `${at}.file`, FILE), fit: one(o.fit, `${at}.fit`, TERM_FITS), soften: one(o.soften, `${at}.soften`, TERM_SOFTENS), veil: veil(o) };
}

function theme(v: unknown): ThemeFile {
  const o = fields(v, "", ["version", "id", "name", "author", "license", "kind", "background"], ["colors"]);
  if (o.version !== 1) refuse("version");
  const out: ThemeFile = {
    version: 1,
    id: match(o.id, "id", /^[a-z0-9][a-z0-9-]{0,63}$/),
    name: text(o.name, "name", 80),
    author: text(o.author, "author", 80),
    license: match(o.license, "license", /^[A-Za-z0-9][A-Za-z0-9.+() -]{0,79}$/),
    kind: one(o.kind, "kind", ["dark", "light"]),
    background: background(o.background),
  };
  if (o.colors !== undefined) {
    const colours = fields(o.colors, "colors", [], TERM_CUSTOM_KEYS);
    out.colors = Object.fromEntries(Object.entries(colours).map(([k, c]) => [k, hex(c, `colors.${k}`)]));
  }
  return out;
}

/** The text of a `theme.json` -> the theme, every field checked. */
export function parseThemeFile(json: string): ThemeFileResult {
  if (json.length > THEME_FILE_MAX) return { ok: false, at: "" };
  try {
    return { ok: true, theme: theme(JSON.parse(json)) };
  } catch (e) {
    return { ok: false, at: e instanceof Refused ? e.message : "" };
  }
}
