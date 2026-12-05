// Tauri bridge for the localhost-only authenticated preview proxy (src-tauri/src/preview.rs).
// In a plain browser / test environment without Tauri internals, falls back directly to `http://127.0.0.1:<port>`.

function hasTauri(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

function defaultParentOrigin(): string | undefined {
  if (typeof window === "undefined") return undefined;
  const origin = window.location?.origin;
  if (!origin || origin === "null") return undefined;
  return origin;
}

/** Build the iframe URL and strict expected origin from a proxy URL (preserving any `__omher_token` query param). */
export function buildPreviewFrameUrl(proxyUrl: string, path: string): { src: string; origin: string } | null {
  try {
    const base = new URL(proxyUrl);
    if (base.protocol !== "http:") return null;
    const safePath = path.startsWith("/") && !path.startsWith("//") ? path : "/";
    const targetUrl = new URL(safePath, base.origin);
    const token = base.searchParams.get("__omher_token");
    if (token) {
      targetUrl.searchParams.set("__omher_token", token);
    }
    return { src: targetUrl.toString(), origin: base.origin };
  } catch {
    return null;
  }
}

/** Start (or reuse) the local preview proxy for `port`, returning `http://127.0.0.1:<proxy_port>/?__omher_token=<token>`. */
export async function startPreviewProxy(port: number, parentOrigin?: string): Promise<string> {
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error("Invalid port");
  }
  const resolvedOrigin = parentOrigin ?? defaultParentOrigin();
  if (hasTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<string>("preview_proxy_start", { port, parentOrigin: resolvedOrigin });
  }
  return `http://127.0.0.1:${port}`;
}

/** Stop the local preview proxy for `port` if running. */
export async function stopPreviewProxy(port: number): Promise<void> {
  if (!Number.isInteger(port) || port < 1 || port > 65_535) return;
  if (hasTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("preview_proxy_stop", { port });
  }
}
