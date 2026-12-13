// The sidebar + and Settings › All bots share these operations. In remote mode the same router as the store keeps
// listings and bot-scoped reads consistent with the active SSH links.
import { BridgeClient } from "../lib/bridge";
import type { Bot } from "../lib/protocol";
import type { Store } from "../state/store";
import { modeKnown, remoteOnly } from "../app/remote";
import { directBridge } from "../peers/direct";

export async function withBridge<T>(fn: (b: Pick<BridgeClient, "request">) => Promise<T>): Promise<T> {
  await modeKnown();
  if (remoteOnly()) return fn(directBridge);
  const b = new BridgeClient();
  try {
    await b.connect();
    return await fn(b);
  } finally {
    b.close();
  }
}

/** bots.list -> store. Returns the fresh list. */
export async function refreshBots(store: Store): Promise<Bot[]> {
  const { bots } = await withBridge((b) => b.request("bots.list", {}));
  store.dispatch({ type: "bots", bots });
  return bots;
}

/**
 * Attach a profile's gateway with one harmless read (`models.options`, which the bridge serves only after
 * attaching), then re-read bots.list. A profile that still cannot start replies `bot_offline`; the list is
 * re-read anyway so the row shows the bridge's view. Returns the bot as the bridge now reports it.
 */
export async function connectProfile(store: Store, name: string): Promise<Bot | undefined> {
  return withBridge(async (b) => {
    let err: unknown = null;
    try {
      const options = await b.request("models.options", { bot: name });
      store.dispatch({ type: "models", bot: name, options });
    } catch (e) {
      err = e;
    }
    const { bots } = await b.request("bots.list", {});
    store.dispatch({ type: "bots", bots });
    const bot = bots.find((x) => x.name === name);
    if (err && bot?.status !== "online") throw err;
    return bot;
  });
}

/**
 * One click from `+` (or Settings › All bots): the bot joins the sidebar list, its chat opens (Settings passes
 * `open: false` and stays on its page), and its gateway is attached as Connect did. A profile that cannot start
 * still joins; its chat shows the usual offline line.
 */
export async function addToList(store: Store, name: string, { open = true }: { open?: boolean } = {}): Promise<void> {
  store.actions.listBot(name, true);
  await Promise.all([open ? store.actions.selectBot(name) : undefined, connectProfile(store, name).catch(() => undefined)]);
}

/**
 * Add multiple unlisted bots to the sidebar in one click, reusing a single bridge connection to warm their models
 * and refresh `bots.list`. When `open` is true, opens the first added bot's chat.
 */
export async function addAllToList(
  store: Store,
  names: readonly string[],
  { open = false }: { open?: boolean } = {},
): Promise<void> {
  const unique = [...new Set(names.filter(Boolean))];
  if (!unique.length) return;
  for (const name of unique) store.actions.listBot(name, true);
  await Promise.all([
    open ? store.actions.selectBot(unique[0]!) : undefined,
    withBridge(async (b) => {
      await Promise.all(
        unique.map(async (name) => {
          try {
            const options = await b.request("models.options", { bot: name });
            store.dispatch({ type: "models", bot: name, options });
          } catch {
            /* offline profile still stays listed */
          }
        }),
      );
      const { bots } = await b.request("bots.list", {});
      store.dispatch({ type: "bots", bots });
    }).catch(() => undefined),
  ]);
}
