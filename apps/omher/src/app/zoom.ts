// Global UI zoom (75%..125%, saved in localStorage). Works alongside Shape by Asking's optional `zoom` field in
// `~/.omher/layout.json` so users can scale the whole desktop via Settings, Cmd/Ctrl+(=/-/0), or by asking an agent.
import { useSyncExternalStore } from "react";
import { getLayoutSnapshot, writeLayout } from "../layout/layoutConfig";

export const ZOOM_MIN = 0.75;
export const ZOOM_MAX = 1.25;
export const ZOOM_STEP = 0.05;
export const ZOOM_PRESETS = [0.8, 0.9, 1, 1.1, 1.25] as const;
export const ZOOM_KEY = "omher.zoom";

/** Clamp and round a scale factor to two decimal places within `[ZOOM_MIN, ZOOM_MAX]`. */
export function clampZoom(value: number): number {
  if (!Number.isFinite(value)) return 1;
  const clamped = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
  return Math.round(clamped * 100) / 100;
}

export function readZoom(storage: Pick<Storage, "getItem"> | undefined = typeof localStorage === "undefined" ? undefined : localStorage): number {
  try {
    const raw = storage?.getItem(ZOOM_KEY);
    if (!raw) return 1;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? clampZoom(parsed) : 1;
  } catch {
    return 1;
  }
}

let currentZoom = readZoom();
const subs = new Set<() => void>();

function emit(): void {
  for (const fn of subs) fn();
}

export function getUiZoom(): number {
  return currentZoom;
}

export function setUiZoom(next: number): number {
  const clamped = clampZoom(next);
  if (clamped === currentZoom) return clamped;
  currentZoom = clamped;
  try {
    if (typeof localStorage !== "undefined") {
      if (clamped === 1) localStorage.removeItem(ZOOM_KEY);
      else localStorage.setItem(ZOOM_KEY, String(clamped));
    }
  } catch {
    /* private/unavailable storage */
  }
  emit();
  return clamped;
}

export function stepUiZoom(dir: 1 | -1, base = currentZoom): number {
  return setUiZoom(Math.round((clampZoom(base) + dir * ZOOM_STEP) * 100) / 100);
}

export function resetUiZoom(): number {
  return setUiZoom(1);
}

/** Update user UI zoom and keep any custom `~/.omher/layout.json` zoom override in sync so manual zoom always wins. */
export function applyUserZoom(next: number): number {
  const clamped = setUiZoom(next);
  const snap = getLayoutSnapshot();
  if (snap.config.zoom !== undefined) {
    const rest = { ...snap.config };
    if (clamped === 1) delete rest.zoom;
    else rest.zoom = clamped;
    void writeLayout(rest).catch(() => undefined);
  }
  return clamped;
}

export function stepUserZoom(dir: 1 | -1): number {
  const active = getLayoutSnapshot().config.zoom ?? currentZoom;
  return applyUserZoom(Math.round((clampZoom(active) + dir * ZOOM_STEP) * 100) / 100);
}

export function resetUserZoom(): number {
  return applyUserZoom(1);
}

export function useUiZoom(): number {
  return useSyncExternalStore(
    (fn) => {
      subs.add(fn);
      return () => subs.delete(fn);
    },
    () => currentZoom,
    () => currentZoom,
  );
}

/** Apply CSS zoom to `document.documentElement` (no-op at 100% so default rendering stays untouched). */
export function applyDocumentZoom(scale: number): void {
  if (typeof document === "undefined") return;
  const z = clampZoom(scale);
  const el = document.documentElement;
  if (z === 1) {
    el.style.removeProperty("zoom");
    delete el.dataset.uiZoom;
  } else {
    el.style.setProperty("zoom", String(z));
    el.dataset.uiZoom = String(Math.round(z * 100));
  }
  if (typeof window !== "undefined" && typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  }
}

/** Tests: reset in-memory zoom state from storage (or 1). */
export function resetUiZoomForTest(value = 1): void {
  currentZoom = clampZoom(value);
  subs.clear();
}
