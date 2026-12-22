// The OS draws a child webview above the main DOM. Keep its bounds inside the visible
// pane, hide it for overlays, and serialize open / resize / close across React remounts.
type Bounds = { x: number; y: number; width: number; height: number; viewportHeight: number };
let pending = Promise.resolve();
let nextId = 0;

function visibleBounds(host: HTMLElement): Bounds | null {
  if (document.hidden || !host.isConnected || host.closest("[inert]") || document.querySelector('[aria-modal="true"], dialog[open]')) return null;
  const rect = host.getBoundingClientRect();
  const left = Math.max(rect.left, 0);
  const top = Math.max(rect.top, 0);
  const right = Math.min(rect.right, window.innerWidth);
  const bottom = Math.min(rect.bottom, window.innerHeight);
  if (right - left < 20 || bottom - top < 20) return null;
  // A small floating menu can fall between all nine sample points.
  for (const overlay of document.querySelectorAll('[role="menu"], [role="dialog"], [role="listbox"], .ui-pop')) {
    if (overlay.contains(host) || host.contains(overlay)) continue;
    const box = overlay.getBoundingClientRect();
    if (box.width > 0 && box.height > 0 && box.left < right && box.right > left && box.top < bottom && box.bottom > top) return null;
  }
  // Check for other surfaces covering the edges or the center.
  for (const x of [left + 8, (left + right) / 2, right - 8]) {
    for (const y of [top + 8, (top + bottom) / 2, bottom - 8]) {
      if (!host.contains(document.elementFromPoint(x, y))) return null;
    }
  }
  const scale = window.devicePixelRatio || 1;
  const x = Math.ceil(left * scale);
  const y = Math.ceil(top * scale);
  return {
    x, y, width: Math.floor(right * scale) - x, height: Math.floor(bottom * scale) - y,
    viewportHeight: Math.round(window.innerHeight * scale),
  };
}

export function mountNativeWeb(
  container: HTMLElement, url: string, onError: () => void, onNavigate?: (url: string) => void,
): () => void {
  const id = Date.now().toString(36) + "x" + String(++nextId);
  let unlisten: (() => void) | undefined;
  let stopped = false;
  let started = false;
  let last = "";
  let frame = 0;
  let version = 0;
  function update() {
    frame = 0;
    if (stopped) return;
    const bounds = visibleBounds(container);
    const key = JSON.stringify(bounds);
    if (key === last) return;
    last = key;
    const current = ++version;
    pending = pending.then(async () => {
      if (stopped || current !== version || (!bounds && !started)) return;
      const { invoke } = await import("@tauri-apps/api/core");
      if (stopped || current !== version) return;
      // Register before creation so even an immediate redirect reaches the right panel.
      if (onNavigate && !unlisten) {
        const { listen } = await import("@tauri-apps/api/event");
        unlisten = await listen<{ id: string; url: string }>("site-preview-navigation", ({ payload }) => {
          if (stopped || payload?.id !== id) return;
          let next: URL;
          try {
            next = new URL(payload.url);
          } catch {
            return;
          }
          if (/^https?:$/.test(next.protocol) && !next.username && !next.password) onNavigate(next.href);
        }, { target: { kind: "Webview", label: "main" } });
        if (stopped || current !== version) return;
      }
      await invoke("web_preview", {
        id, url: started ? null : url, visible: !!bounds,
        bounds: bounds ?? { x: 0, y: 0, width: 0, height: 0, viewportHeight: 0 },
      });
      started = true;
    }).catch(() => {
      if (!stopped) {
        dispose();
        onError();
      }
    });
  }
  function schedule() {
    if (!frame && !stopped) frame = requestAnimationFrame(update);
  }
  const size = new ResizeObserver(schedule);
  size.observe(container);
  const overlays = new MutationObserver(schedule);
  overlays.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["inert", "aria-modal", "open"] });
  window.addEventListener("resize", schedule);
  document.addEventListener("scroll", schedule, true);
  document.addEventListener("transitionend", schedule, true);
  document.addEventListener("visibilitychange", update);
  schedule();
  function dispose() {
    if (stopped) return;
    stopped = true;
    cancelAnimationFrame(frame);
    size.disconnect();
    overlays.disconnect();
    window.removeEventListener("resize", schedule);
    document.removeEventListener("scroll", schedule, true);
    document.removeEventListener("transitionend", schedule, true);
    document.removeEventListener("visibilitychange", update);
    pending = pending.then(async () => {
      // Serialized after any in-flight listen(), including disposal before creation.
      unlisten?.();
      if (!started) return;
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("web_preview", { id, url: null, visible: false, bounds: null });
    }).catch(() => {});
  }
  return dispose;
}
