// Store for the opt-in Built-in Preview split pane.
// When `Settings › Terminal › Built-in preview & Design Mode` (`term.preview`) is turned off, any open preview closes
// immediately and its localhost proxy stops.
import { useSyncExternalStore } from "react";
import { NARROW_QUERY } from "../app/narrow";
import { onTermSettings, readTermSettings } from "../sessions/term/settings";
import { isPhoneWeb } from "./proxy";

function mobilePreviewAllowed(): boolean {
  if (isPhoneWeb()) return true;
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(NARROW_QUERY).matches;
}

export interface PreviewTarget {
  port: number;
  name: string;
  path: string;
}

let current: PreviewTarget | null = null;
const subs = new Set<() => void>();
let watchedSettings = false;

function notify(): void {
  for (const fn of [...subs]) fn();
}

function ensureSettingsWatch(): void {
  if (watchedSettings) return;
  watchedSettings = true;
  onTermSettings((s) => {
    if (!s.preview && !mobilePreviewAllowed() && current) {
      closePreview();
    }
  });
}

/** Open (or switch) the built-in localhost split preview. On desktop, no-op if `term.preview` is off; on mobile/phone-web, always available. */
export function openPreview(port: number, name = "", path = "/"): void {
  ensureSettingsWatch();
  if (!readTermSettings().preview && !mobilePreviewAllowed()) return;
  if (!Number.isInteger(port) || port < 1 || port > 65_535) return;
  const cleanPath = path.startsWith("/") && !path.startsWith("//") ? path : "/";
  current = { port, name, path: cleanPath };
  notify();
}

/** Update the current path (or port) inside the open preview. */
export function navigatePreview(port: number, path: string): void {
  if (!current || (!readTermSettings().preview && !mobilePreviewAllowed())) return;
  openPreview(port, current.port === port ? current.name : "", path);
}

/** Unmounting the preview releases its proxy, even if startup is still pending. */
export function closePreview(): void {
  if (!current) return;
  current = null;
  notify();
}

export function getPreview(): PreviewTarget | null {
  return current;
}

function subscribe(fn: () => void): () => void {
  ensureSettingsWatch();
  subs.add(fn);
  return () => subs.delete(fn);
}

export function usePreview(): PreviewTarget | null {
  return useSyncExternalStore(subscribe, getPreview, getPreview);
}
