// The result of a login or key change whose view was left before the answer came, for this run of the app only.
// Holds the address and username, or the name of the app, of a form that did not work, never a password, master password or 2FA key.
import { useSyncExternalStore } from "react";
import type { SavedLogin } from "../../lib/protocol";

export type About = "keys" | "apps";
export interface Late {
  n: number;
  bot: string;
  /** Set for the views of model keys and app keys; otherwise it is about the site logins. */
  about?: About;
  name: string;
  text: string;
  bad: boolean;
  /** The form to open again, with what was typed; `row` is the login as the form showed it. */
  form?: { row?: SavedLogin; address?: string; who?: string; /** The name of a new app. */ app?: string; /** That secret fields were emptied, if any was typed. */ cleared: string };
}
interface State {
  items: readonly Late[];
  /** The bot whose view the person asked to see. */
  show: { bot: string; about?: About } | null;
}
let state: State = { items: [], show: null };
let made = 0;
const listeners = new Set<() => void>();
const set = (next: State) => {
  state = next;
  for (const l of [...listeners]) l();
};
export const late = {
  add: (x: Omit<Late, "n">) => set({ ...state, items: [...state.items, { ...x, n: ++made }] }),
  drop: (x: Late) => state.items.includes(x) && set({ ...state, items: state.items.filter((i) => i !== x) }),
  show: (view: State["show"]) => set({ ...state, show: view }),
};
const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l));
export const useLate = (): State => useSyncExternalStore(subscribe, () => state, () => state);
