// Local media preview & in-app viewer bridge for terminal paths and inline GIF/video overlays.
// Keeps all Tauri `invoke` calls outside `src/sessions/term/` (boundary rule) and supports a
// browser/e2e mock via `window.__omherMockMedia`.
import { openFileLink } from "./fileLinks";

export type TermMediaKind = "image" | "gif" | "video";

export interface TermMediaPlace {
  pty: number;
  cwd: string | null;
}

export interface LoadedTermMedia {
  url: string;
  name: string;
  kind: TermMediaKind;
  mime: string;
  size: number;
  mtimeMs: number;
  revoke: () => void;
}

export interface HoverMediaState {
  place: TermMediaPlace;
  path: string;
  x: number;
  y: number;
  hint: string;
}

export interface ViewerMediaState {
  place?: TermMediaPlace;
  path?: string;
  directBlob?: Blob;
  directName?: string;
  directKind?: TermMediaKind;
  directSize?: number;
}

export interface MockTermMediaEntry {
  kind: TermMediaKind;
  mime: string;
  dataUrl?: string;
  base64?: string;
  size?: number;
}

export interface MockTermMediaCall {
  op: "read";
  id: number;
  path: string;
  cwd: string | null;
  ok: boolean;
}

type MockGlobals = {
  __omherMockMedia?: Record<string, MockTermMediaEntry>;
  __omherMockElsewhere?: boolean;
  __omherMockHome?: string;
  __omherTermMediaCalls?: MockTermMediaCall[];
};

const MEDIA_EXTS: Record<string, TermMediaKind> = {
  png: "image",
  jpg: "image",
  jpeg: "image",
  webp: "image",
  bmp: "image",
  avif: "image",
  gif: "gif",
  mp4: "video",
  m4v: "video",
  webm: "video",
  mov: "video",
};

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/** Media kind for an allow-listed image/GIF/video path, or null for any other file. Matches `term_media::media_spec`. */
export function termMediaKind(path: string, windows = typeof navigator !== "undefined" && /Win/i.test(navigator.platform)): TermMediaKind | null {
  const clean = path.trim();
  const rawName = clean.split(/[/\\]/).pop() ?? "";
  const name = windows ? rawName.replace(/[. ]+$/, "") : rawName;
  const dot = name.lastIndexOf(".");
  if (dot <= 0) return null;
  const ext = name.slice(dot + 1).toLowerCase();
  return MEDIA_EXTS[ext] ?? null;
}

export const isTermMediaPath = (path: string): boolean => termMediaKind(path) !== null;

/** Whether a confirmed file-link `act` permits in-app media preview/viewing for `path`.
 *  Folders are never treated as media; images require `act === "open"` (trusted, non-executable),
 *  while videos (which are outside `file_links::OPENS` so `probe` returns `"reveal"`) allow `"open"` or `"reveal"`. */
export function mediaAllowedForAct(path: string, act: "open" | "folder" | "reveal" | null | undefined): boolean {
  if (!act || act === "folder") return false;
  const kind = termMediaKind(path);
  if (!kind) return false;
  return kind === "video" ? act === "open" || act === "reveal" : act === "open";
}

function resolveMockPath(path: string, cwd: string | null): string | null {
  const g = globalThis as MockGlobals;
  const home = g.__omherMockHome ?? "/home/you";
  const full = path.startsWith("/") ? path : path.startsWith("~/") ? `${home}/${path.slice(2)}` : cwd?.startsWith("/") ? `${cwd.replace(/\/$/, "")}/${path}` : null;
  if (!full) return null;
  const parts: string[] = [];
  for (const p of full.split("/")) {
    if (p === "..") parts.pop();
    else if (p && p !== ".") parts.push(p);
  }
  return `/${parts.join("/")}`;
}

function base64ToBytes(b64: string): Uint8Array<ArrayBuffer> {
  const raw = atob(b64);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** Decode `[4-byte big-endian header len][UTF-8 JSON header][raw bytes]` from `term_media_read`. */
export function unpackTermMedia(buf: ArrayBuffer): LoadedTermMedia | null {
  if (buf.byteLength < 8) return null;
  const view = new DataView(buf);
  const headerLen = view.getUint32(0, false);
  if (headerLen === 0 || 4 + headerLen >= buf.byteLength) return null;
  let meta: { name?: string; kind?: TermMediaKind; mime?: string; size?: number; mtime_ms?: number };
  try {
    meta = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, headerLen)));
  } catch {
    return null;
  }
  if (!meta.mime || !meta.kind || !meta.name) return null;
  const body = new Uint8Array(buf, 4 + headerLen);
  const blob = new Blob([body], { type: meta.mime });
  const url = URL.createObjectURL(blob);
  return {
    url,
    name: meta.name,
    kind: meta.kind,
    mime: meta.mime,
    size: typeof meta.size === "number" ? meta.size : body.byteLength,
    mtimeMs: typeof meta.mtime_ms === "number" ? meta.mtime_ms : 0,
    revoke: () => URL.revokeObjectURL(url),
  };
}

/** Read a local media file for terminal session `pty` (verifies local-only, allow-listed type, magic header). */
export async function readTermMedia(pty: number, path: string, cwd: string | null): Promise<LoadedTermMedia | null> {
  if (!isTermMediaPath(path)) return null;
  if (!inTauri()) {
    const g = globalThis as MockGlobals;
    if (g.__omherMockElsewhere) {
      (g.__omherTermMediaCalls ??= []).push({ op: "read", id: pty, path, cwd, ok: false });
      return null;
    }
    const full = resolveMockPath(path, cwd);
    const entry = full ? g.__omherMockMedia?.[full] : undefined;
    (g.__omherTermMediaCalls ??= []).push({ op: "read", id: pty, path, cwd, ok: !!entry });
    if (!entry) return null;
    const name = full!.split("/").pop() ?? path;
    if (entry.dataUrl) {
      return { url: entry.dataUrl, name, kind: entry.kind, mime: entry.mime, size: entry.size ?? entry.dataUrl.length, mtimeMs: Date.now(), revoke: () => undefined };
    }
    if (entry.base64) {
      const bytes = base64ToBytes(entry.base64);
      const url = URL.createObjectURL(new Blob([bytes], { type: entry.mime }));
      return { url, name, kind: entry.kind, mime: entry.mime, size: entry.size ?? bytes.byteLength, mtimeMs: Date.now(), revoke: () => URL.revokeObjectURL(url) };
    }
    return null;
  }
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const buf = await invoke<ArrayBuffer>("term_media_read", { id: pty, path, cwd });
    return unpackTermMedia(buf);
  } catch {
    return null;
  }
}

/** Fallback to open the path in the OS default app (used from inside the in-app viewer). */
export const openTermMediaExternally = (place: TermMediaPlace, path: string) => openFileLink(place.pty, path, place.cwd);

// ---- Reactive hover & in-app viewer state ------------------------------------------------------

export interface TermMediaUIState {
  hover: HoverMediaState | null;
  viewer: ViewerMediaState | null;
}

let uiState: TermMediaUIState = { hover: null, viewer: null };
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}

export function subscribeTermMedia(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export const getTermMediaState = (): TermMediaUIState => uiState;

export function showTermMediaHover(place: TermMediaPlace, path: string, x: number, y: number, hint: string): void {
  uiState = { ...uiState, hover: { place, path, x, y, hint } };
  emit();
}

export function hideTermMediaHover(): void {
  if (!uiState.hover) return;
  uiState = { ...uiState, hover: null };
  emit();
}

export function openTermMediaViewer(place: TermMediaPlace, path: string): void {
  uiState = { hover: null, viewer: { place, path } };
  emit();
}

export function openDirectTermMediaViewer(blob: Blob, name: string, kind: TermMediaKind, size?: number): void {
  uiState = { hover: null, viewer: { directBlob: blob, directName: name, directKind: kind, directSize: size } };
  emit();
}

export function closeTermMediaViewer(): void {
  if (!uiState.viewer) return;
  uiState = { ...uiState, viewer: null };
  emit();
}
