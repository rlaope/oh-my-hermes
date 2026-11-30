// The Add-bot list of this computer's other profiles: OMH's own runtime profile left out, a search past
// SEARCH_FROM rows (every typed word in the name or display name, as typed or with separators dropped, like the model
// picker), and profiles sharing the part before their first `-` folded into one group row once GROUP_FROM of them are
// there (a machine's scratch A/B profiles: `h2h5-glm-omn`, `h2h5-glm-van`, ...). A search lists its matches flat.
import { OMH_PROFILES } from "./templates";

/** More rows than this and the list gets a search field. */
export const SEARCH_FROM = 8;
/** This many profiles with one prefix fold into a group. */
export const GROUP_FROM = 3;

export interface ListBot {
  name: string;
  display_name: string;
}

export type ListRow<B extends ListBot> = { kind: "bot"; bot: B } | { kind: "group"; prefix: string; bots: B[] };

const compact = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/** Does `query` find this bot? Every word, case ignored, in its name or display name, plain or compacted. */
export function matchesBot(query: string, bot: ListBot): boolean {
  const words = query.toLowerCase().normalize("NFC").split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const fields = [bot.name, bot.display_name].map((f) => (f ?? "").toLowerCase().normalize("NFC"));
  const tight = fields.map(compact);
  return words.every((w) => {
    if (fields.some((f) => f.includes(w))) return true;
    const cw = compact(w);
    return cw.length > 0 && tight.some((f) => f.includes(cw));
  });
}

/** The part before the first `-`, or null for a name without one (or starting with it). */
export function prefixOf(name: string): string | null {
  const at = name.indexOf("-");
  return at > 0 ? name.slice(0, at) : null;
}

/** The profiles the list may show: never OMH's own runtime profile. */
export function listable<B extends ListBot>(bots: readonly B[]): B[] {
  return bots.filter((b) => !OMH_PROFILES.includes(b.name));
}

/** The rows to show, in the bots' order; a group sits where its first member was. */
export function listRows<B extends ListBot>(bots: readonly B[], query = ""): ListRow<B>[] {
  const shown = listable(bots);
  if (query.trim()) return shown.filter((b) => matchesBot(query, b)).map((bot) => ({ kind: "bot", bot }));
  const by = new Map<string, B[]>();
  for (const b of shown) {
    const p = prefixOf(b.name);
    if (p) by.set(p, [...(by.get(p) ?? []), b]);
  }
  const rows: ListRow<B>[] = [];
  const placed = new Set<string>();
  for (const b of shown) {
    const p = prefixOf(b.name);
    const group = p ? by.get(p) : undefined;
    if (p && group && group.length >= GROUP_FROM) {
      if (!placed.has(p)) rows.push({ kind: "group", prefix: p, bots: group });
      placed.add(p);
    } else rows.push({ kind: "bot", bot: b });
  }
  return rows;
}
