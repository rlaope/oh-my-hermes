// The characters she can be: the ones shipped beside the page (BUILTIN) and the person's own VRM files (own.ts). The
// picker lists them and searches them by name; prefs.ts keeps the chosen id. A new shipped character is one more entry
// in BUILTIN, with its file under public/her/.

export interface Character {
  /** A shipped character's own id ("nous"), or `own:<n>` for a file of the person's own. */
  id: string;
  /** As written, in any language. */
  name: string;
  /** A shipped character's address beside the page; null for the person's own (its bytes are in IndexedDB). */
  url: string | null;
}

export const BUILTIN: readonly { id: string; name: string; file: string }[] = [
  { id: "nous", name: "Nous", file: "her/nous.vrm" },
  { id: "kami", name: "Kami", file: "her/kami.vrm" },
];

/** The shipped character drawn when nothing else is chosen, and in place of one that does not load. */
export const DEFAULT_ID = BUILTIN[0].id;

/** The shipped characters with their addresses under the page's base (`import.meta.env.BASE_URL`). */
export const builtins = (base: string): Character[] => BUILTIN.map((b) => ({ id: b.id, name: b.name, url: `${base}${b.file}` }));

const OWN = "own:";
export const ownId = (key: number): string => `${OWN}${key}`;
/** The IndexedDB key of an own file's id; null for anything else. */
export function ownKey(id: string): number | null {
  if (!id.startsWith(OWN)) return null;
  const n = Number(id.slice(OWN.length));
  return Number.isSafeInteger(n) && n > 0 ? n : null;
}

/** A name as it is matched: one form for composed and decomposed Hangul and kana (a macOS file name comes decomposed),
 *  full-width letters as plain ones, and no case. */
export const fold = (s: string): string => s.normalize("NFKC").toLocaleLowerCase();

/** The entries whose name holds every word of `query`, in their own order; all of them for an empty query. */
export function filterCharacters<T extends { name: string }>(list: readonly T[], query: string): T[] {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return [...list];
  return list.filter((c) => {
    const name = fold(c.name);
    return words.every((w) => name.includes(w));
  });
}

/** The name an added file is listed under: its file name without a folder or `.vrm`. */
export function nameFromFile(file: string): string {
  const base = file.split(/[\\/]/).pop() ?? file;
  return (base.replace(/\.vrm$/i, "").trim() || base).normalize("NFC");
}

/** A VRM file is a binary glTF: its first four bytes are `glTF`. */
export const isGlb = (head: Uint8Array): boolean => head.length >= 4 && head[0] === 0x67 && head[1] === 0x6c && head[2] === 0x54 && head[3] === 0x46;

/** What is to be drawn for the prefs: the chosen id when it names a character, else the address an older version kept
 *  in `model` (read as before until the person picks), else the default. */
export type Choice =
  | { kind: "builtin"; id: string; url: string }
  | { kind: "own"; id: string; key: number }
  | { kind: "url"; url: string };

export function choose(prefs: { character: string | null; model: string | null }, shipped: readonly Character[]): Choice {
  const id = prefs.character;
  if (id) {
    const b = shipped.find((c) => c.id === id);
    if (b?.url) return { kind: "builtin", id, url: b.url };
    const key = ownKey(id);
    if (key !== null) return { kind: "own", id, key };
  }
  if (!id && prefs.model) return { kind: "url", url: prefs.model };
  const d = shipped.find((c) => c.id === DEFAULT_ID) ?? shipped[0];
  return { kind: "builtin", id: d.id, url: d.url ?? "" };
}
