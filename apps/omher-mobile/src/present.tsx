import type { Bot } from "../../omher/src/lib/protocol";
import { mobileStore, type ServerView } from "./model";
import { m } from "./strings";

export function Avatar({ name }: { name: string }) {
  const letters = Array.from(name.trim());
  const tone = (letters[0]?.codePointAt(0) ?? 0) % 4;
  return <span className="bot-avatar" data-tone={tone} aria-hidden="true">{letters[0]?.toLocaleUpperCase() || "?"}</span>;
}

const states = { available: "✓", online: "✓", offline: "○", connecting: "◌", working: "↻", waiting: "◷", needsYou: "!" } as const;
type State = keyof typeof states;

export function Status({ state }: { state: State }) {
  return <span className="status" data-status={state}><span aria-hidden="true">{states[state]}</span>{m(state)}</span>;
}

export function botStatus(view: ServerView, bot: Bot): State {
  if (view.status !== "online") return view.status;
  const chat = view.turnState.chats[bot.name];
  if (mobileStore.activeAsks(view, bot.name).length) return "needsYou";
  if (chat?.turn || bot.running) return "working";
  if (chat?.bgWaiting) return "waiting";
  if (bot.status === "starting") return "connecting";
  if (chat?.openError || bot.status === "offline") return "offline";
  return "available";
}
