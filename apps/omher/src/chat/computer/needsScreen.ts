// The chat's computer-use line (ComputerLine.tsx, BOUNDARY rule 52): whether a bot's latest answer shows it needed this
// computer's screen, and whether the line may offer to turn the bot's `computer_use` on. Pure, so the rule reads the
// same in a test as in the chat. Kept narrow on purpose: a line that shows when it should not costs more than one that
// waits for the next answer.
import type { ComputerStatus, ComputerSwitch } from "../../lib/protocol";
import type { ChatItem, MessageItem } from "../../state/store";

/** A fenced block is quoted code or a log, not the bot saying what it needs. */
const FENCE = /```[\s\S]*?(?:```|$)/g;
/** The tool's own name, or a short phrase per language that says the bot would have to work the screen. */
const SIGNALS: readonly RegExp[] = [
  /(?<![\w-])computer_use(?![\w-])/,
  /\b(?:control your screen|computer use)\b/i,
  // "use your computer" only as the whole object of the sentence ("I can't use your computer.", "… use your computer
  // for you", "… use your computer from here"): "use your computer's terminal" and "use your computer vision dataset"
  // name something else on or about the computer, not its screen
  /\buse your computer(?=\s*(?:[.,!?;:)]|$)|\s+(?:for you|directly|from here|here)\b)/i,
  /화면을\s*(?:제어|조작)|컴퓨터를\s*(?:제어|조작)/,
  /画面を操作/,
  /操作屏幕|控制电脑/,
];

/** The answer names `computer_use` or says, in one of omher's four languages, that it would have to work the screen. */
export const needsScreen = (text: string): boolean => {
  const prose = text.replace(FENCE, " ");
  return SIGNALS.some((r) => r.test(prose));
};

/** The bot's latest finished answer, or null when the person spoke after it, it is still being written, or there is
 *  none. A `/usage` or `/status` answer is skipped: it is no answer of a turn. */
export function latestAnswer(items: readonly ChatItem[] | undefined): MessageItem | null {
  if (!items) return null;
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i];
    if (it.kind === "user") return null;
    if (it.kind === "assistant" && !it.command) return it.previewOnly ? null : it;
  }
  return null;
}

export type BotSwitch = { state: ComputerSwitch; why: string };

/** Every condition must hold for the line to show: a bot of this computer, online, not mid-turn, not dismissed, whose
 *  latest answer needed the screen; a computer Hermes can run computer use on, with the toolsets not pinned (the toggle
 *  would refuse); and the bot's switch read as off by its own gateway (never offline, unread or unknown). */
export function lineShows(o: {
  remote: boolean;
  peer: boolean;
  offline: boolean;
  running: boolean;
  dismissed: boolean;
  needs: boolean;
  status: ComputerStatus | null;
  read: BotSwitch | null;
}): boolean {
  if (o.remote || o.peer || o.offline || o.running || o.dismissed || !o.needs) return false;
  const st = o.status;
  if (!st || !st.read || st.pinned || !st.platform_supported) return false;
  return !!o.read && o.read.state === "off" && (o.read.why === "" || o.read.why === "disabled");
}

/** What the line says once the switch is on, from "This computer" read again: Hermes' driver still to install
 *  (`setup`), a macOS grant missing or not known yet (`allow`), else nothing left (`done`). A status that could not
 *  be read says `done`: the switch is on, and Settings › Computer tells the rest. */
export function afterOn(st: ComputerStatus | null): "setup" | "allow" | "done" {
  if (!st || !st.read) return "done";
  if (!st.installed) return "setup";
  if (st.can_grant && (st.accessibility !== true || st.screen_recording !== true)) return "allow";
  return "done";
}

/** "this Mac", "this PC" or "this computer", from the platform Hermes reported. */
export const placeOf = (platform: string): "mac" | "pc" | "other" => (platform === "darwin" ? "mac" : platform === "win32" ? "pc" : "other");
