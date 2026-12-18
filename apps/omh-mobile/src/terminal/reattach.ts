// When the phone's channel to the session drops because the app went to the background, attach to it again.
//
// Android 15 and later cut the network of an app that is not in the foreground and destroy its open sockets: pressing
// HOME on the terminal ends the SSH connection within seconds, while the tmux session on the computer keeps running.
// A channel that closed without an exit status (code null) while the page was hidden, or after it had been hidden,
// is that loss, not the session ending; the terminal opens the channel again when the page is visible. Anything else
// (an exit status, or a drop while the page stayed in view) is shown as the session's end. One reattach per time in
// the background: a reattach that drops again in view is shown, so a computer that keeps refusing cannot loop.

export type ExitAction = "reattach" | "wait" | "end";

export class Reattach {
  private hiddenSinceOpen = false;
  private waiting = false;

  /** A channel opened (the first one, or a reattach); `hidden` is the page's state now. */
  opened(hidden: boolean) {
    this.hiddenSinceOpen = hidden;
    this.waiting = false;
  }

  /** The page went to the background. */
  hidden() {
    this.hiddenSinceOpen = true;
  }

  /** The page is visible again: true when a channel that dropped in the background should be opened now. */
  visible(): boolean {
    const go = this.waiting;
    this.waiting = false;
    return go;
  }

  /** The channel closed with `code` (null: no exit status), the page `hidden` or not. */
  exited(code: number | null, hidden: boolean): ExitAction {
    if (code !== null) return "end";
    if (hidden) {
      this.hiddenSinceOpen = true;
      this.waiting = true;
      return "wait";
    }
    return this.hiddenSinceOpen ? "reattach" : "end";
  }
}
