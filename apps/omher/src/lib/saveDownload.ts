import { phonePage } from "../app/remote";

/** Decode a non-empty base64 payload into bytes, throwing if empty or invalid. */
export function decodeBase64Bytes(b64: string): Uint8Array {
  const trimmed = b64.trim();
  if (!trimmed) throw new Error("empty attachment payload");
  const bin = atob(trimmed);
  if (bin.length === 0) throw new Error("empty attachment payload");
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

function isDesktopTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window && !phonePage();
}

/**
 * Save downloaded bytes under `name`.
 * - In the desktop Tauri app (WKWebView on macOS cancels synthetic `<a download>` links when no
 *   webview download handler is installed and never notifies the page), calls the native
 *   `save_download` command so the system Save dialog writes the file and surfaces any error.
 * - In remote web / phone mode or plain browser E2E, triggers a Blob `<a download>` link.
 * Returns `true` when saved and `false` when the person cancelled the native Save dialog.
 */
export async function saveBytesDownload(name: string, mime: string, bytes: Uint8Array): Promise<boolean> {
  if (bytes.byteLength === 0) throw new Error("empty attachment payload");
  const filename = name || "file";
  if (isDesktopTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<boolean>("save_download", bytes, {
      headers: { "x-name": encodeURIComponent(filename) },
    });
  }
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  const blob = new Blob([copy], { type: mime || "application/octet-stream" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
  return true;
}

/** Decode base64 bytes and save them through [`saveBytesDownload`]. */
export async function saveBase64Download(name: string, mime: string, b64: string): Promise<boolean> {
  const bytes = decodeBase64Bytes(b64);
  return saveBytesDownload(name, mime, bytes);
}
