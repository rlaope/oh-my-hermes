// After Hermes deleted a bot (BOUNDARY rule 76): what omher itself kept about it goes too, from this computer's storage
// for the app and the page's memory only: its place in the sidebar list and the pins, its pending steps, the face it
// was given and its threads' rows; then the bot list is read again, which moves an open chat of it to another bot.
// No file of Hermes is touched here.
import { ROSTER_KEY, type Store } from "../state/store";
import { forgetFace } from "../ui/Avatar";
import { forgetBot } from "./spec";

const PINNED_KEY = "omher.pinned";

const save = (key: string, v: string[]) => {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* no storage */
  }
};

export async function afterDelete(store: Store, bot: string): Promise<void> {
  const { ui } = store.getState();
  if (ui.roster?.includes(bot)) {
    const roster = ui.roster.filter((n) => n !== bot);
    store.dispatch({ type: "ui.roster", roster });
    save(ROSTER_KEY, roster);
  }
  if (ui.pinned.includes(bot)) {
    store.dispatch({ type: "ui.pin", bot, on: false });
    save(PINNED_KEY, store.getState().ui.pinned);
  }
  store.dispatch({ type: "threads", bot, threads: [] });
  forgetBot(bot);
  forgetFace(bot);
  // the open settings page of the bot goes back to All bots
  if (ui.view === "settings" && ui.settingsPage === `bot:${bot}`) store.actions.openSettings("bots");
  await store.actions.reloadBots();
}
