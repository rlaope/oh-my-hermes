import { useEffect, useEffectEvent } from "react";

export type MobileShortcut = "bots" | "voice";

export function readShortcut(value: unknown): MobileShortcut | null {
  return value === "bots" || value === "voice" ? value : null;
}

export function iosDevice(userAgent: string, touchPoints: number): boolean {
  return /iPhone|iPad|iPod/.test(userAgent) || (/Macintosh/.test(userAgent) && touchPoints > 1);
}

export function useMobileShortcut(onShortcut: (shortcut: MobileShortcut) => void) {
  const receive = useEffectEvent(onShortcut);
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window) || !iosDevice(navigator.userAgent, navigator.maxTouchPoints)) return;
    let timer: ReturnType<typeof setInterval> | undefined;
    let reading = false;
    let disposed = false;
    async function consume() {
      if (disposed || document.hidden || reading) return;
      reading = true;
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        // Native consumes the pending App Intent and applies its expiry before returning it.
        if (disposed || document.hidden) return;
        const shortcut = readShortcut(await invoke("mobile_take_shortcut"));
        if (!disposed && shortcut) receive(shortcut);
      } catch { /* No intent is available from this shell. */ }
      finally { reading = false; }
    }
    function sync() {
      clearInterval(timer);
      if (document.hidden) return;
      void consume();
      timer = setInterval(() => { void consume(); }, 1000);
    }
    document.addEventListener("visibilitychange", sync);
    window.addEventListener("focus", sync);
    sync();
    return () => {
      disposed = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", sync);
      window.removeEventListener("focus", sync);
    };
  }, []);
}
