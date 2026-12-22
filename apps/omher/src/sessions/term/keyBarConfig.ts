// Customizable mobile terminal key bar configuration (BOUNDARY rule 96).
// Persists user-ordered keys, sticky modifiers, coding-agent presets, and up to 64 custom user keys/snippets
// inside the single `omher.term` terminal settings record (settings.ts) with bounded Undo and Reset defaults.
import type { NamedKey } from "./keys";
import { onTermSettings, readTermSettings, writeTermSettings } from "./settings";

export const MAX_CUSTOM_KEYS = 64;
export const MAX_KEY_LABEL = 16;
export const MAX_KEY_SNIPPET = 256;

export type ModifierName = "ctrl" | "alt" | "shift";

export type KeyBarItem =
  | { id: string; kind: "named"; key: NamedKey; label: string; ctrl?: boolean; alt?: boolean; shift?: boolean; repeat?: boolean; wide?: boolean; custom?: boolean }
  | { id: string; kind: "text"; text: string; label: string; ctrl?: boolean; alt?: boolean; shift?: boolean; wide?: boolean; custom?: boolean }
  | { id: string; kind: "modifier"; mod: ModifierName; label: string }
  | { id: string; kind: "action"; action: "paste" | "upload" | "camera" | "pasteImage" | "find" | "select" | "secret" | "edit"; label?: string; wide?: boolean };

export interface KeyBarConfig {
  v: 1;
  items: KeyBarItem[];
}

export const DEFAULT_KEYBAR_ITEMS: readonly KeyBarItem[] = [
  { id: "esc", kind: "named", key: "esc", label: "Esc" },
  { id: "tab", kind: "named", key: "tab", label: "Tab" },
  { id: "ctrl", kind: "modifier", mod: "ctrl", label: "Ctrl" },
  { id: "int", kind: "text", text: "c", ctrl: true, label: "^C" },
  { id: "alt", kind: "modifier", mod: "alt", label: "Alt" },
  { id: "shift", kind: "modifier", mod: "shift", label: "Shift" },
  { id: "up", kind: "named", key: "up", label: "↑", repeat: true },
  { id: "down", kind: "named", key: "down", label: "↓", repeat: true },
  { id: "left", kind: "named", key: "left", label: "←", repeat: true },
  { id: "right", kind: "named", key: "right", label: "→", repeat: true },
  { id: "eof", kind: "text", text: "d", ctrl: true, label: "^D" },
  { id: "stab", kind: "named", key: "tab", shift: true, label: "⇧Tab" },
  { id: "slash", kind: "text", text: "/", label: "/" },
  { id: "pipe", kind: "text", text: "|", label: "|" },
  { id: "tilde", kind: "text", text: "~", label: "~" },
  { id: "dash", kind: "text", text: "-", label: "-" },
  { id: "paste", kind: "action", action: "paste", wide: true },
  { id: "upload", kind: "action", action: "upload" },
  { id: "camera", kind: "action", action: "camera" },
  { id: "pasteImage", kind: "action", action: "pasteImage" },
  { id: "select", kind: "action", action: "select" },
  { id: "secret", kind: "action", action: "secret" },
  { id: "find", kind: "action", action: "find" },
  { id: "edit", kind: "action", action: "edit" },
];

export const AGENT_KEY_PRESETS: readonly KeyBarItem[] = [
  { id: "preset-ctrl-z", kind: "text", text: "z", ctrl: true, label: "^Z" },
  { id: "preset-ctrl-r", kind: "text", text: "r", ctrl: true, label: "^R" },
  { id: "preset-ctrl-l", kind: "text", text: "l", ctrl: true, label: "^L" },
  { id: "preset-ctrl-b", kind: "text", text: "b", ctrl: true, label: "^B" },
  { id: "preset-shift-tab", kind: "named", key: "tab", shift: true, label: "⇧Tab" },
  { id: "preset-shift-enter", kind: "named", key: "enter", shift: true, label: "⇧↵" },
  { id: "preset-home", kind: "named", key: "home", label: "Home" },
  { id: "preset-end", kind: "named", key: "end", label: "End" },
  { id: "preset-pgup", kind: "named", key: "pgup", label: "PgUp", repeat: true },
  { id: "preset-pgdn", kind: "named", key: "pgdn", label: "PgDn", repeat: true },
  { id: "preset-f1", kind: "named", key: "f1", label: "F1" },
  { id: "preset-f2", kind: "named", key: "f2", label: "F2" },
  { id: "preset-f5", kind: "named", key: "f5", label: "F5" },
  { id: "preset-f10", kind: "named", key: "f10", label: "F10" },
  { id: "preset-f12", kind: "named", key: "f12", label: "F12" },
];

const VALID_NAMED = new Set<NamedKey>([
  "esc", "tab", "enter", "up", "down", "left", "right", "home", "end", "pgup", "pgdn",
  "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
]);
const VALID_MOD = new Set<ModifierName>(["ctrl", "alt", "shift"]);
const VALID_ACTION = new Set(["paste", "upload", "camera", "pasteImage", "find", "select", "secret", "edit"]);

export function defaultKeyBarConfig(): KeyBarConfig {
  return { v: 1, items: DEFAULT_KEYBAR_ITEMS.map((item) => ({ ...item })) };
}

function sanitizeItem(raw: unknown): KeyBarItem | null {
  if (!raw || typeof raw !== "object") return null;
  const o = raw as Record<string, unknown>;
  const id = typeof o.id === "string" && o.id.trim().length > 0 && o.id.length <= 64 ? o.id.trim() : null;
  if (!id) return null;
  if (o.kind === "modifier") {
    if (typeof o.mod !== "string" || !VALID_MOD.has(o.mod as ModifierName)) return null;
    const label = typeof o.label === "string" && o.label.trim() ? o.label.trim().slice(0, MAX_KEY_LABEL) : o.mod[0].toUpperCase() + o.mod.slice(1);
    return { id, kind: "modifier", mod: o.mod as ModifierName, label };
  }
  if (o.kind === "action") {
    if (typeof o.action !== "string" || !VALID_ACTION.has(o.action)) return null;
    const item: KeyBarItem = { id, kind: "action", action: o.action as "paste" | "upload" | "camera" | "pasteImage" | "find" | "select" | "secret" | "edit" };
    if (typeof o.label === "string" && o.label.trim()) item.label = o.label.trim().slice(0, MAX_KEY_LABEL);
    if (o.wide === true) item.wide = true;
    return item;
  }
  if (o.kind === "named") {
    if (typeof o.key !== "string" || !VALID_NAMED.has(o.key as NamedKey)) return null;
    const label = typeof o.label === "string" && o.label.trim() ? o.label.trim().slice(0, MAX_KEY_LABEL) : o.key;
    return {
      id,
      kind: "named",
      key: o.key as NamedKey,
      label,
      ...(o.ctrl === true ? { ctrl: true } : {}),
      ...(o.alt === true ? { alt: true } : {}),
      ...(o.shift === true ? { shift: true } : {}),
      ...(o.repeat === true ? { repeat: true } : {}),
      ...(o.wide === true ? { wide: true } : {}),
      ...(o.custom === true ? { custom: true } : {}),
    };
  }
  if (o.kind === "text") {
    if (typeof o.text !== "string" || o.text.length === 0) return null;
    const text = o.text.slice(0, MAX_KEY_SNIPPET);
    const label = typeof o.label === "string" && o.label.trim() ? o.label.trim().slice(0, MAX_KEY_LABEL) : text.slice(0, MAX_KEY_LABEL);
    return {
      id,
      kind: "text",
      text,
      label,
      ...(o.ctrl === true ? { ctrl: true } : {}),
      ...(o.alt === true ? { alt: true } : {}),
      ...(o.shift === true ? { shift: true } : {}),
      ...(o.wide === true ? { wide: true } : {}),
      ...(o.custom === true ? { custom: true } : {}),
    };
  }
  return null;
}

export function parseKeyBarConfig(raw: unknown): KeyBarConfig {
  if (!raw) return defaultKeyBarConfig();
  try {
    const parsed = (typeof raw === "string" ? JSON.parse(raw) : raw) as { v?: unknown; items?: unknown };
    if (!parsed || parsed.v !== 1 || !Array.isArray(parsed.items)) return defaultKeyBarConfig();
    const seen = new Set<string>();
    const items: KeyBarItem[] = [];
    let customCount = 0;
    for (const entry of parsed.items) {
      const clean = sanitizeItem(entry);
      if (!clean || seen.has(clean.id)) continue;
      if ("custom" in clean && clean.custom) {
        if (customCount >= MAX_CUSTOM_KEYS) continue;
        customCount++;
      }
      seen.add(clean.id);
      items.push(clean);
    }
    return items.length > 0 ? { v: 1, items } : defaultKeyBarConfig();
  } catch {
    return defaultKeyBarConfig();
  }
}

export function countCustomKeys(items: readonly KeyBarItem[]): number {
  let n = 0;
  for (const item of items) {
    if ("custom" in item && item.custom) n++;
  }
  return n;
}

export function addCustomKey(
  cfg: KeyBarConfig,
  spec: { label: string; text: string; ctrl?: boolean; alt?: boolean; shift?: boolean },
): KeyBarConfig | null {
  const label = spec.label.trim().slice(0, MAX_KEY_LABEL);
  const text = spec.text.slice(0, MAX_KEY_SNIPPET);
  if (!label || !text) return null;
  if (countCustomKeys(cfg.items) >= MAX_CUSTOM_KEYS) return null;
  let seq = 1;
  const taken = new Set(cfg.items.map((x) => x.id));
  while (taken.has(`custom-${seq}`)) seq++;
  const nextItem: KeyBarItem = {
    id: `custom-${seq}`,
    kind: "text",
    label,
    text,
    ...(spec.ctrl ? { ctrl: true } : {}),
    ...(spec.alt ? { alt: true } : {}),
    ...(spec.shift ? { shift: true } : {}),
    wide: label.length > 3,
    custom: true,
  };
  return { v: 1, items: [...cfg.items, nextItem] };
}

export function addPresetKey(cfg: KeyBarConfig, preset: KeyBarItem): KeyBarConfig {
  if (cfg.items.some((x) => x.id === preset.id)) return cfg;
  return { v: 1, items: [...cfg.items, { ...preset }] };
}

export function removeKeyItem(cfg: KeyBarConfig, id: string): KeyBarConfig {
  const next = cfg.items.filter((x) => x.id !== id);
  return next.length > 0 ? { v: 1, items: next } : cfg;
}

export function moveKeyItem(cfg: KeyBarConfig, index: number, delta: -1 | 1): KeyBarConfig {
  const target = index + delta;
  if (index < 0 || index >= cfg.items.length || target < 0 || target >= cfg.items.length) return cfg;
  const items = [...cfg.items];
  const [picked] = items.splice(index, 1);
  items.splice(target, 0, picked);
  return { v: 1, items };
}

// Sticky modifier latch state machine: off -> armed (one-shot, auto-clears after 1 key) -> locked (double-tap).
export type LatchState = "off" | "armed" | "locked";

export interface ModifierLatches {
  ctrl: LatchState;
  alt: LatchState;
  shift: LatchState;
}

export function emptyLatches(): ModifierLatches {
  return { ctrl: "off", alt: "off", shift: "off" };
}

export function toggleLatch(cur: LatchState, lock = false): LatchState {
  if (lock) return cur === "locked" ? "off" : "locked";
  if (cur === "off") return "armed";
  if (cur === "armed") return "locked";
  return "off";
}

export function consumeArmedLatches(latches: ModifierLatches): ModifierLatches {
  return {
    ctrl: latches.ctrl === "armed" ? "off" : latches.ctrl,
    alt: latches.alt === "armed" ? "off" : latches.alt,
    shift: latches.shift === "armed" ? "off" : latches.shift,
  };
}

export function latchActive(s: LatchState): boolean {
  return s !== "off";
}

// Reactive store persisted via settings.ts (`omher.term` single record) with bounded undo stack.
const listeners = new Set<() => void>();
let cached: KeyBarConfig | null = null;
const undoStack: KeyBarConfig[] = [];
const MAX_UNDO = 20;

function notify() {
  for (const fn of [...listeners]) fn();
}

onTermSettings((s) => {
  cached = parseKeyBarConfig(s.keyBar);
  notify();
});

export function readKeyBarConfig(): KeyBarConfig {
  if (cached) return cached;
  cached = parseKeyBarConfig(readTermSettings().keyBar);
  return cached;
}

export function writeKeyBarConfig(next: KeyBarConfig, recordUndo = true): KeyBarConfig {
  const prev = readKeyBarConfig();
  if (recordUndo) {
    undoStack.push(prev);
    if (undoStack.length > MAX_UNDO) undoStack.shift();
  }
  cached = next;
  writeTermSettings({ keyBar: next });
  notify();
  return next;
}

export function canUndoKeyBar(): boolean {
  return undoStack.length > 0;
}

export function undoKeyBarConfig(): KeyBarConfig | null {
  const prev = undoStack.pop();
  if (!prev) return null;
  return writeKeyBarConfig(prev, false);
}

export function resetKeyBarConfig(): KeyBarConfig {
  return writeKeyBarConfig(defaultKeyBarConfig(), true);
}

export function subscribeKeyBarConfig(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
