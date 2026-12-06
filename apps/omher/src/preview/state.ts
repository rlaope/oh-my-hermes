// Store for the opt-in Built-in Preview split pane.
// When `Settings › Terminal › Built-in preview & Design Mode` (`term.preview`) is turned off, any open preview closes
// immediately and its localhost proxy stops.
import { useSyncExternalStore } from "react";
import { onTermSettings, readTermSettings } from "../sessions/term/settings";
import { stopPreviewProxy } from "./proxy";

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
    if (!s.preview && current) {
      closePreview();
    }
  });
}

/** Open (or switch) the built-in localhost split preview. No-op if `term.preview` is off. */
export function openPreview(port: number, name = "", path = "/"): void {
  ensureSettingsWatch();
  if (!readTermSettings().preview) return;
  if (!Number.isInteger(port) || port < 1 || port > 65_535) return;
  const cleanPath = path.startsWith("/") && !path.startsWith("//") ? path : "/";
  const prevPort = current?.port;
  if (prevPort && prevPort !== port) {
    void stopPreviewProxy(prevPort).catch(() => {});
  }
  current = { port, name, path: cleanPath };
  notify();
}

/** Update the current path (or port) inside the open preview. */
export function navigatePreview(port: number, path: string): void {
  if (!current || !readTermSettings().preview) return;
  openPreview(port, current.port === port ? current.name : "", path);
}

/** Close the built-in split preview and stop its proxy. */
export function closePreview(): void {
  if (!current) return;
  const port = current.port;
  current = null;
  notify();
  void stopPreviewProxy(port).catch(() => {});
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
