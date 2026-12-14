// Cell-anchored in-terminal inline media overlays (animated GIFs via iTerm2 OSC 1337 and
// verified local images/GIFs/videos via `OSC 1337;OmherMedia=...`).
//
// Synced to xterm buffer markers (`term.registerMarker`) so media scrolls naturally with
// terminal text, pauses automatically when scrolled out of view, hidden, or on the alternate
// screen, caps in-flight reads and total retained bytes, deduplicates same-row placements,
// and cleans up all blob URLs when evicted or when Settings > Terminal > Show images turns off.
import type { IDisposable, IMarker, Terminal } from "@xterm/xterm";
import { t } from "../../i18n";
import {
  isTermMediaPath,
  openDirectTermMediaViewer,
  openTermMediaViewer,
  readTermMedia,
  type TermMediaKind,
  type TermMediaPlace,
} from "../../lib/termMedia";
import { getTermPlace } from "./engine-file-links";

export const MEDIA_LAYER_CLASS = "xterm-media-layer";
const MAX_INLINE_ITEMS = 16;
const MAX_INLINE_BYTES = 64 * 1024 * 1024; // 64 MiB per terminal across active inline overlays
const MAX_INFLIGHT = 2; // prevent burst PTY output from flooding disk/IPC reads
const MAX_GIF_B64_CHARS = 11 * 1024 * 1024; // ~8 MiB decoded
const DEFAULT_COLS = 52;
const DEFAULT_ROWS = 14;
const MIN_COLS = 8;
const MIN_ROWS = 4;
const MAX_ROWS = 28;

export interface MediaOverlayHandle {
  readonly count: number;
  dispose(): void;
}

interface PlacedItem {
  id: number;
  marker: IMarker;
  path?: string;
  col: number;
  cols: number;
  rows: number;
  bytes: number;
  el: HTMLDivElement;
  video: HTMLVideoElement | null;
  revoke: () => void;
  disposed: boolean;
}

function disposeMarker(marker: IMarker): void {
  try {
    marker.dispose();
  } catch {
    /* terminal may already be disposed */
  }
}

/** Check whether a base64 payload begins with GIF87a or GIF89a magic bytes without decoding the whole image. */
export function isGifBase64(b64: string): boolean {
  const clean = b64.trimStart();
  return clean.startsWith("R0lGODlh") || clean.startsWith("R0lGODdh");
}

function decodeBase64Bytes(b64: string): Uint8Array<ArrayBuffer> | null {
  try {
    const clean = b64.replace(/\s+/g, "");
    const raw = atob(clean);
    const out = new Uint8Array(new ArrayBuffer(raw.length));
    for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

function decodeBase64Utf8(b64: string): string | null {
  const bytes = decodeBase64Bytes(b64);
  if (!bytes) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

export interface ParsedOmherMedia {
  path: string;
  cols?: number;
  rows?: number;
  col?: number;
}

/** Parse `OmherMedia=path=<b64>[;cols=<n>][;rows=<n>][;col=<n>]` from OSC 1337 payload. */
export function parseOmherMedia(data: string): ParsedOmherMedia | null {
  if (!data.startsWith("OmherMedia=")) return null;
  const params = new Map<string, string>();
  for (const part of data.slice("OmherMedia=".length).split(";")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    params.set(part.slice(0, eq).trim(), part.slice(eq + 1).trim());
  }
  const rawPath = params.get("path");
  if (!rawPath) return null;
  const path = decodeBase64Utf8(rawPath);
  if (!path || path.length > 1024 || /[\x00-\x1f\x7f]/.test(path) || !isTermMediaPath(path)) return null;
  const num = (k: string) => {
    const v = params.get(k);
    if (!v || !/^\d+$/.test(v)) return undefined;
    return Number(v);
  };
  return { path, cols: num("cols"), rows: num("rows"), col: num("col") };
}

/** Parse an iTerm2 `File=...;inline=1:<b64>` payload when it carries an animated GIF. */
export function parseInlineGif(data: string): { bytes: Uint8Array<ArrayBuffer>; name: string; cols?: number; rows?: number } | null {
  if (!data.startsWith("File=")) return null;
  const colon = data.indexOf(":");
  if (colon < 0) return null;
  const meta = data.slice("File=".length, colon);
  const b64 = data.slice(colon + 1);
  if (!b64 || b64.length > MAX_GIF_B64_CHARS || !isGifBase64(b64)) return null;
  const params = new Map<string, string>();
  for (const part of meta.split(";")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    params.set(part.slice(0, eq).trim(), part.slice(eq + 1).trim());
  }
  if (params.get("inline") !== "1") return null;
  const bytes = decodeBase64Bytes(b64);
  if (!bytes || bytes.length < 6) return null;
  const rawName = params.get("name");
  const name = (rawName && decodeBase64Utf8(rawName)) || "animation.gif";
  const parseCells = (v: string | undefined) => {
    if (!v) return undefined;
    const m = /^(\d+)$/.exec(v);
    return m ? Number(m[1]) : undefined;
  };
  return { bytes, name, cols: parseCells(params.get("width")), rows: parseCells(params.get("height")) };
}

/** Attach inline GIF & verified local media overlay support to `term`. Must be registered AFTER `@xterm/addon-image`. */
export function attachMediaOverlay(term: Terminal, host: HTMLElement | null): MediaOverlayHandle {
  let seq = 0;
  let gone = false;
  let frame = 0;
  let inflight = 0;
  let totalBytes = 0;
  let screenVisible = true;
  let layer: HTMLDivElement | null = null;
  let io: IntersectionObserver | null = null;
  const items: PlacedItem[] = [];
  const subs: IDisposable[] = [];

  const screen = (): HTMLElement | null => (term.element?.querySelector(".xterm-screen") as HTMLElement | null) ?? null;

  function pauseAllVideos(): void {
    for (const it of items) {
      try {
        it.video?.pause();
      } catch {
        /* ignore */
      }
    }
  }

  function ensureLayer(): HTMLDivElement | null {
    const sc = screen();
    if (!sc) return null;
    if (!layer) {
      layer = document.createElement("div");
      layer.className = MEDIA_LAYER_CLASS;
      layer.setAttribute("data-testid", "term-media-layer");
      if (typeof IntersectionObserver !== "undefined") {
        io = new IntersectionObserver((entries) => {
          const vis = entries.some((e) => e.isIntersecting);
          screenVisible = vis;
          if (!vis) pauseAllVideos();
          else schedule();
        });
        io.observe(sc);
      }
    }
    if (layer.parentElement !== sc) sc.appendChild(layer);
    return layer;
  }

  function removeItem(item: PlacedItem): void {
    if (item.disposed) return;
    item.disposed = true;
    const idx = items.indexOf(item);
    if (idx >= 0) items.splice(idx, 1);
    if (!items.length) stopLayout();
    totalBytes = Math.max(0, totalBytes - item.bytes);
    try {
      item.video?.pause();
    } catch {
      /* ignore */
    }
    item.el.remove();
    disposeMarker(item.marker);
    item.revoke();
  }

  function evictOverflow(): void {
    while (items.length > MAX_INLINE_ITEMS || (items.length > 1 && totalBytes > MAX_INLINE_BYTES)) {
      const oldest = items[0];
      if (!oldest) break;
      removeItem(oldest);
    }
  }

  function layout(): void {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    if (gone || !items.length) return;
    const dims = term.dimensions;
    const lv = ensureLayer();
    if (!dims || !lv) return;
    const onNormal = term.buffer.active === term.buffer.normal;
    if (!onNormal || !screenVisible || (typeof document !== "undefined" && document.hidden)) {
      lv.style.display = onNormal ? "" : "none";
      pauseAllVideos();
      if (!onNormal) return;
    } else {
      lv.style.display = "";
    }
    const cw = dims.css.cell.width;
    const ch = dims.css.cell.height;
    const viewY = term.buffer.active.viewportY;
    const viewEnd = viewY + term.rows;
    for (const it of [...items]) {
      if (it.marker.isDisposed || it.marker.line < 0) {
        removeItem(it);
        continue;
      }
      const line = it.marker.line;
      const visible = line + it.rows > viewY && line < viewEnd;
      if (!visible) {
        it.el.style.display = "none";
        it.video?.pause();
        continue;
      }
      it.el.style.display = "";
      it.el.style.left = `${Math.round(it.col * cw)}px`;
      it.el.style.top = `${Math.round((line - viewY) * ch)}px`;
      it.el.style.width = `${Math.round(Math.min(it.cols, Math.max(MIN_COLS, term.cols - it.col)) * cw)}px`;
      it.el.style.height = `${Math.round(it.rows * ch)}px`;
    }
  }

  const schedule = () => {
    if (items.length && !frame && !gone) frame = requestAnimationFrame(layout);
  };

  function stopLayout(): void {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onVisChange);
    for (const s of subs) {
      try {
        s.dispose();
      } catch {
        /* terminal may already be disposed */
      }
    }
    subs.length = 0;
  }

  function mountItem(opts: {
    marker: IMarker;
    col: number;
    cols: number;
    rows: number;
    url: string;
    name: string;
    kind: TermMediaKind;
    size: number;
    blob?: Blob;
    place?: TermMediaPlace;
    path?: string;
    revoke: () => void;
  }): void {
    if (gone || opts.marker.isDisposed) {
      disposeMarker(opts.marker);
      opts.revoke();
      return;
    }
    const lv = ensureLayer();
    if (!lv) {
      disposeMarker(opts.marker);
      opts.revoke();
      return;
    }
    // Deduplicate same-row/same-path overlay if a TUI redraw ever re-emits one
    if (opts.path) {
      const dup = items.find((it) => !it.disposed && !it.marker.isDisposed && it.marker.line === opts.marker.line && it.path === opts.path);
      if (dup) {
        disposeMarker(opts.marker);
        opts.revoke();
        return;
      }
    }
    const el = document.createElement("div");
    el.className = "xterm-media-item";
    el.dataset.testid = "term-inline-media";
    el.dataset.kind = opts.kind;

    let video: HTMLVideoElement | null = null;
    if (opts.kind === "video") {
      video = document.createElement("video");
      video.src = opts.url;
      video.controls = true;
      video.muted = true;
      video.loop = true;
      video.playsInline = true;
      video.preload = "metadata";
      el.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = opts.url;
      img.alt = opts.name;
      img.draggable = false;
      el.appendChild(img);
    }

    const expand = document.createElement("button");
    expand.type = "button";
    expand.className = "xterm-media-expand";
    expand.dataset.testid = "term-inline-media-expand";
    expand.textContent = t("tmedia.expand");
    expand.addEventListener("click", (e) => {
      e.stopPropagation();
      if (opts.place && opts.path) {
        openTermMediaViewer(opts.place, opts.path);
      } else if (opts.blob) {
        openDirectTermMediaViewer(opts.blob, opts.name, opts.kind, opts.size);
      }
    });
    el.appendChild(expand);
    lv.appendChild(el);

    const item: PlacedItem = {
      id: ++seq,
      marker: opts.marker,
      path: opts.path,
      col: opts.col,
      cols: opts.cols,
      rows: opts.rows,
      bytes: opts.size,
      el,
      video,
      revoke: opts.revoke,
      disposed: false,
    };
    totalBytes += opts.size;
    opts.marker.onDispose(() => removeItem(item));
    items.push(item);
    // xterm fires onScroll for every scrolled line. Keep text-only terminals off this path.
    if (items.length === 1) {
      subs.push(term.onRender(schedule), term.onScroll(schedule), term.onResize(schedule), term.buffer.onBufferChange(schedule));
      if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVisChange);
    }
    evictOverflow();
    schedule();
  }

  const onVisChange = () => {
    if (typeof document !== "undefined" && document.hidden) pauseAllVideos();
    else schedule();
  };

  const osc = term.parser.registerOscHandler(1337, (data: string) => {
    if (gone) return false;
    const onNormal = term.buffer.active === term.buffer.normal;

    // 1. Verified local image/GIF/video by path (`OmherMedia=path=<b64>;cols=..;rows=..`)
    const omher = parseOmherMedia(data);
    if (omher) {
      if (!onNormal || inflight >= MAX_INFLIGHT) return true;
      const place = host ? getTermPlace(host) : null;
      if (!place) return true;
      const marker = term.registerMarker(0);
      if (!marker) return true;
      const existing = items.find((it) => !it.disposed && !it.marker.isDisposed && it.marker.line === marker.line && it.path === omher.path);
      if (existing) {
        disposeMarker(marker);
        return true;
      }
      const col = Math.max(0, Math.min(term.cols - MIN_COLS, omher.col ?? term.buffer.active.cursorX));
      const cols = Math.max(MIN_COLS, Math.min(term.cols - col, omher.cols ?? DEFAULT_COLS));
      const rows = Math.max(MIN_ROWS, Math.min(MAX_ROWS, omher.rows ?? DEFAULT_ROWS));
      inflight++;
      void readTermMedia(place.pty, omher.path, place.cwd)
        .then((loaded) => {
          if (!loaded || gone || marker.isDisposed) {
            loaded?.revoke();
            disposeMarker(marker);
            return;
          }
          mountItem({
            marker,
            col,
            cols,
            rows,
            url: loaded.url,
            name: loaded.name,
            kind: loaded.kind,
            size: loaded.size,
            place,
            path: omher.path,
            revoke: loaded.revoke,
          });
        })
        .catch(() => disposeMarker(marker))
        .finally(() => {
          inflight = Math.max(0, inflight - 1);
        });
      return true;
    }

    // 2. Animated GIF via standard iTerm2 OSC 1337 (`File=...;inline=1:<b64>`)
    const gif = parseInlineGif(data);
    if (gif) {
      if (!onNormal) return true;
      const marker = term.registerMarker(0);
      if (!marker) return true;
      const col = Math.max(0, Math.min(term.cols - MIN_COLS, term.buffer.active.cursorX));
      const cols = Math.max(MIN_COLS, Math.min(term.cols - col, gif.cols ?? Math.min(DEFAULT_COLS, 40)));
      const rows = Math.max(MIN_ROWS, Math.min(MAX_ROWS, gif.rows ?? 10));
      const blob = new Blob([gif.bytes], { type: "image/gif" });
      const url = URL.createObjectURL(blob);
      mountItem({
        marker,
        col,
        cols,
        rows,
        url,
        name: gif.name,
        kind: "gif",
        size: gif.bytes.byteLength,
        blob,
        revoke: () => URL.revokeObjectURL(url),
      });
      return true;
    }

    // Everything else (PNG/JPEG OSC 1337, iTerm2 SetUserVar, etc.) passes through to @xterm/addon-image
    return false;
  });

  return {
    get count() {
      return items.length;
    },
    dispose() {
      gone = true;
      try {
        io?.disconnect();
      } catch {
        /* ignore */
      }
      io = null;
      try {
        osc.dispose();
      } catch {
        /* terminal may already be disposed */
      }
      for (const it of [...items]) removeItem(it);
      layer?.remove();
      layer = null;
    },
  };
}
