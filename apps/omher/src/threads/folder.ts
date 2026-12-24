// Where a thread runs, for what starts on this computer: a new Shell (⌘T) and the terminal panel's next tab.
import { remoteOnly } from "../app/remote";
import { isRemote } from "../peers/peerKey";
import type { AppState } from "../state/store";

/** The folder of this computer that `thread` of `bot` runs in, or null. Null too for a bot on another computer
 *  (BOUNDARY rule 31) and for every bot of a server in remote-only mode (rule 47): their folders are paths over there,
 *  which name nothing here, or something else. */
export function threadFolderHere(state: Pick<AppState, "bots" | "threads">, bot: string | null, thread: string | null): string | null {
  if (!bot || !thread || remoteOnly() || isRemote(bot) || state.bots.find((b) => b.name === bot)?.host) return null;
  return state.threads[bot]?.find((r) => r.thread === thread)?.cwd || null;
}
