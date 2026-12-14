/** React reads the current store when notified. Keep only a pending wake-up, never a
 *  queue of chunks or snapshots. An isolated chunk goes through immediately. In a
 *  burst, one wake-up per frame follows the first, until a frame passes quietly. */
export function createViewUpdates() {
  const listeners = new Set<() => void>();
  let frame: number | null = null;
  let fallback: ReturnType<typeof setTimeout> | null = null;

  function cancel() {
    if (frame !== null) cancelAnimationFrame(frame);
    if (fallback !== null) clearTimeout(fallback);
    frame = fallback = null;
  }

  function onFrame() {
    frame = null;
    if (fallback !== null) notify("append");
  }

  function notify(kind: "now" | "first" | "append") {
    if (!listeners.size) return;
    if (kind === "append" && frame !== null) {
      // Hidden webviews can suspend animation frames. Later chunks must not reset the deadline.
      fallback ??= setTimeout(() => notify("now"), 50);
      return;
    }
    cancel();
    if (kind !== "now" && typeof requestAnimationFrame === "function") frame = requestAnimationFrame(onFrame);
    for (const listener of [...listeners]) listener();
  }

  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
        if (!listeners.size) cancel();
      };
    },
    notify,
    dispose() {
      cancel();
      listeners.clear();
    },
  };
}
