// Reactive per-composer-key store for Design Mode attached UI element chips.
// Keeps the composer textarea clean while preserving full element metadata for send.
import { useSyncExternalStore } from "react";
import { onTerminalDraftRelease } from "../app/drafts";
import { activeComposerKey } from "./attachToComposer";
import type { DesignPickPayload } from "./designPick";

export const MAX_DESIGN_ELEMENTS = 4;

const EMPTY: readonly DesignPickPayload[] = Object.freeze([]);

const elementsByKey = new Map<string, readonly DesignPickPayload[]>();
const focusTickByKey = new Map<string, number>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}

onTerminalDraftRelease(released => {
  let changed = false;
  for (const entries of [elementsByKey, focusTickByKey]) {
    for (const key of entries.keys()) {
      if (released(key)) {
        entries.delete(key);
        changed = true;
      }
    }
  }
  if (changed) emit();
});

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Current attached Design Mode element picks for `key` (referentially stable when unchanged). */
export function getDesignElements(key: string): readonly DesignPickPayload[] {
  return elementsByKey.get(key) ?? EMPTY;
}

/** Monotonic focus-signal counter for `key`: increments whenever an element is attached to that composer. */
export function getDesignFocusTick(key: string): number {
  return focusTickByKey.get(key) ?? 0;
}

/** Attach a picked UI element to `key` (or the currently active composer when `key` is omitted).
 *  Deduplicates by `selector` (updating an existing pick in place) and caps at 4 elements per composer.
 *  Returns true if a target composer key was resolved and updated. */
export function attachDesignElement(pick: DesignPickPayload, key?: string): boolean {
  const target = key ?? activeComposerKey();
  if (!target) return false;

  const prev = elementsByKey.get(target) ?? EMPTY;
  const idx = prev.findIndex((p) => p.selector === pick.selector);
  let next: DesignPickPayload[];
  if (idx >= 0) {
    next = prev.slice();
    next[idx] = pick;
  } else {
    next = [...prev, pick];
    if (next.length > MAX_DESIGN_ELEMENTS) {
      next = next.slice(next.length - MAX_DESIGN_ELEMENTS);
    }
  }

  elementsByKey.set(target, next);
  focusTickByKey.set(target, (focusTickByKey.get(target) ?? 0) + 1);
  emit();
  return true;
}

/** Remove one attached Design Mode element matching `selector` from `key`. */
export function removeDesignElement(key: string, selector: string): void {
  const prev = elementsByKey.get(key);
  if (!prev?.length) return;
  const next = prev.filter((p) => p.selector !== selector);
  if (next.length === prev.length) return;
  if (next.length === 0) {
    elementsByKey.delete(key);
  } else {
    elementsByKey.set(key, next);
  }
  emit();
}

/** Clear all attached Design Mode elements for `key` (called on message send). */
export function clearDesignElements(key: string): void {
  if (!elementsByKey.has(key)) return;
  elementsByKey.delete(key);
  emit();
}

/** Restore previously cleared Design Mode elements for `key` (e.g. when a file upload send fails). */
export function restoreDesignElements(key: string, picks: readonly DesignPickPayload[]): void {
  if (!picks.length) return;
  const cur = elementsByKey.get(key) ?? EMPTY;
  const merged: DesignPickPayload[] = [];
  const seen = new Set<string>();
  for (const p of [...picks, ...cur]) {
    if (seen.has(p.selector)) {
      const idx = merged.findIndex((m) => m.selector === p.selector);
      if (idx >= 0) merged[idx] = p;
    } else {
      seen.add(p.selector);
      merged.push(p);
    }
  }
  const capped = merged.length > MAX_DESIGN_ELEMENTS ? merged.slice(merged.length - MAX_DESIGN_ELEMENTS) : merged;
  elementsByKey.set(key, capped);
  emit();
}

/** Subscribe a composer to the attached Design Mode elements for `key`. */
export function useDesignElements(key: string): readonly DesignPickPayload[] {
  return useSyncExternalStore(
    subscribe,
    () => getDesignElements(key),
    () => getDesignElements(key),
  );
}

/** Subscribe a composer to the focus-signal counter for `key`. */
export function useDesignFocusTick(key: string): number {
  return useSyncExternalStore(
    subscribe,
    () => getDesignFocusTick(key),
    () => getDesignFocusTick(key),
  );
}
