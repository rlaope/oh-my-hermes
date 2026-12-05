// Tauri bridge for the localhost-only preview proxy (src-tauri/src/preview.rs).
// In a plain browser / test environment without Tauri internals, falls back directly to `http://127.0.0.1:<port>`.

function hasTauri(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

/** Start (or reuse) the local preview proxy for `port`, returning `http://127.0.0.1:<proxy_port>`. */
export async function startPreviewProxy(port: number): Promise<string> {
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error("Invalid port");
  }
  if (hasTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<string>("preview_proxy_start", { port });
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
