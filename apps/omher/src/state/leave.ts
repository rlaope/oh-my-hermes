// A form that holds typed text can ask before the page it is on goes away. The store asks here before an action leaves
// a Settings page, so every way out is covered: another page, closing Settings, a bot, a chat, a terminal, a shortcut.

type Hold = (go: () => void) => boolean;
let hold: Hold | null = null;

/** `h` answers whether it holds the page back; it then calls `go` when the person agreed. Returns how to let go. */
export function holdLeave(h: Hold): () => void {
  hold = h;
  return () => {
    if (hold === h) hold = null;
  };
}
export const heldBack = (go: () => void): boolean => hold?.(go) ?? false;
