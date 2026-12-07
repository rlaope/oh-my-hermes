import type { Skill } from "../../lib/protocol";
import { botNames, chatTarget, type Store } from "../../state/store";

// Keep even a failed lookup for these turn summaries: opening another turn never becomes polling. The store's
// own cache coalesces this read with the composer; a new store (connection lifetime) gets a new cache.
const lists = new WeakMap<Store, Map<string, Promise<Skill[]>>>();
export function usedSkillCatalog(store: Store, key: string): Promise<Skill[]> {
  const bot = chatTarget(key, botNames(store.getSnapshot())).bot;
  let cache = lists.get(store);
  if (!cache) lists.set(store, cache = new Map());
  let list = cache.get(bot);
  if (!list) {
    list = store.actions.skills(bot).catch(() => []);
    cache.set(bot, list);
  }
  return list;
}

/** Preserve the event's whole name; a slash is presentation, not part of the catalogue slug. */
export const skillName = (name: string) => name.startsWith("/") ? name : `/${name}`;
export const skillDescription = (name: string, catalog: readonly Skill[]) => catalog.find((s) => skillName(s.name) === skillName(name))?.description ?? "";
