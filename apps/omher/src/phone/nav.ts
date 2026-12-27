// Where the phone page is. The store says whether a chat or a room is open (`ui.view`); this holds what is under it (the
// three tabs) and the thread list over a chat. One Back takes off one screen (app/phoneBack.ts).
import { useSyncExternalStore } from "react";
import type { PhoneLayer } from "../app/phoneBack";

export type Tab = "bots" | "needs" | "settings";
export interface Nav {
  tab: Tab;
  threads: boolean;
  /** The request whose sheet is open (AskSheet.tsx): its chat's key and the card's id. */
  ask: { bot: string; id: string } | null;
}

let now: Nav = { tab: "bots", threads: false, ask: null };
const subs = new Set<() => void>();
const set = (next: Partial<Nav>) => {
  now = { ...now, ...next };
  for (const f of subs) f();
};

let moves = 0;
/** The person went somewhere. A chat that is still on its way opens only while its own move is the last one. */
export const move = (): number => {
  set({ ask: null }); // a sheet left over another bot's chat would take a password meant for that one
  return ++moves;
};
export const lastMove = (n: number): boolean => n === moves;
export const showTab = (tab: Tab) => {
  move();
  set({ tab, threads: false });
};
export const openThreads = () => set({ threads: true });
export const closeThreads = () => set({ threads: false });
export const openAsk = (ask: NonNullable<Nav["ask"]>) => set({ ask });
export const closeAsk = () => set({ ask: null });
export const useNav = (): Nav =>
  useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => now,
  );

/** The screens over the bot list, bottom first. */
export function phoneScreens(p: { tab: Tab; view: string; thread: string | null; threads: boolean; overlays: number }): PhoneLayer[] {
  const chat = p.view === "chat";
  return [
    ...(p.tab !== "bots" ? (["page"] as const) : []),
    ...(chat || p.view === "rooms" ? (["view"] as const) : []),
    ...(chat && p.thread ? (["max"] as const) : []),
    ...(chat && p.threads ? (["drawer"] as const) : []),
    ...Array.from({ length: p.overlays }, () => "overlay" as const),
  ];
}
