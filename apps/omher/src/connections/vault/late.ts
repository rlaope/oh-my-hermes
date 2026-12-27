// The result of a login change whose view was left before the answer came, for this run of the app only.
// Holds the address and username of a form that did not work, never a password, master password or 2FA key.
import { useSyncExternalStore } from "react";
import type { SavedLogin } from "../../lib/protocol";

export interface Late {
  n: number;
  bot: string;
  name: string;
  text: string;
  bad: boolean;
  /** The form to open again, with what was typed; `row` is the login as the form showed it. */
  form?: { row?: SavedLogin; address?: string; who?: string; /** That secret fields were emptied, if any was typed. */ cleared: string };
}
interface State {
  items: readonly Late[];
  /** The bot whose view the person asked to see. */
  show: string | null;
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
  show: (bot: string | null) => set({ ...state, show: bot }),
};
const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l));
export const useLate = (): State => useSyncExternalStore(subscribe, () => state, () => state);
