// The opt-in next-prompt suggestion's keys on the composer (BOUNDARY rule 96). The chat's last turn offered one prompt
// (`turn.end` `suggestion`); the empty box shows it as ghost text. A key here only fills the box with it or drops it:
// nothing is ever sent, Enter stays the person's.

import { commandQuery } from "./commands";
import { findTokens, SIGIL } from "./skillTokens";
import { threadCommand } from "./threadCommand";

/** A suggestion this composer would take as a command when sent: `./thread` (a new thread), a `$` lead, a `$skill`
 *  token anywhere in it (`toWire` lifts it to a leading `/skill`; `names` are the bot's skills) or a whole `/` or `$`
 *  word (the command menu). Such a suggestion is not shown; the bridge refuses the same leads, and OMH's contract
 *  already refuses `/` and `!`. */
export function commandLike(text: string, names: readonly string[]): boolean {
  return !!threadCommand(text) || text.trimStart().startsWith(SIGIL) || findTokens(text, names).length > 0 || !!commandQuery(text);
}

/** The parts of a key event the suggestion reads (a React or DOM KeyboardEvent). */
export interface SuggestionKeyEvent {
  key: string;
  shiftKey: boolean;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
}

/** What `e` does to the ghost `ghost` ("" when none shows): "fill" for a bare Tab, or a bare ArrowRight with the caret
 *  at the end (`atEnd`); "drop" for Escape; null for every other key, which goes on as it would (typing then drops
 *  the suggestion through the box's change). Nothing while an input method composes: its keys are the composition's. */
export function suggestionKey(e: SuggestionKeyEvent, ghost: string, composing: boolean, atEnd: boolean): "fill" | "drop" | null {
  if (!ghost || composing) return null;
  const bare = !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey;
  if (bare && (e.key === "Tab" || (e.key === "ArrowRight" && atEnd))) return "fill";
  if (e.key === "Escape") return "drop";
  return null;
}
