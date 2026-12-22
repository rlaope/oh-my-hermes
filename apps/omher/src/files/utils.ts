import type { FilesReadResult } from "../lib/protocol";
import { hlLang, type HlLang } from "../chat/parts/highlight";
import { getDraft, MAX_LEN, setDraft } from "../app/drafts";

export type ViewerKind = "markdown" | "code" | "image" | "pdf" | "audio" | "video" | "binary";

export interface LineRange {
  start: number;
  end: number;
}

export type CalloutKind = "note" | "tip" | "important" | "warning" | "caution";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "ico", "bmp", "avif"]);
const AUDIO_EXTS = new Set(["mp3", "wav", "ogg", "m4a", "flac"]);
const VIDEO_EXTS = new Set(["mp4", "webm", "mov", "m4v"]);
const MD_EXTS = new Set(["md", "markdown", "mdx"]);

export function extOf(path: string): string {
  const base = path.split("/").pop() ?? "";
  const idx = base.lastIndexOf(".");
  return idx > 0 ? base.slice(idx + 1).toLowerCase() : "";
}

export function detectViewerKind(path: string, mime?: string, resultKind?: "text" | "binary"): ViewerKind {
  const ext = extOf(path);
  const m = (mime ?? "").toLowerCase();
  if (ext === "pdf" || m === "application/pdf") return "pdf";
  if (IMAGE_EXTS.has(ext) || m.startsWith("image/")) return "image";
  if (AUDIO_EXTS.has(ext) || m.startsWith("audio/")) return "audio";
  if (VIDEO_EXTS.has(ext) || m.startsWith("video/")) return "video";
  if (resultKind === "binary") return "binary";
  if (MD_EXTS.has(ext) || m.startsWith("text/markdown")) return "markdown";
  return "code";
}

export function langForFile(path: string): HlLang | null {
  const ext = extOf(path);
  if (!ext) return null;
  if (ext === "htm" || ext === "html" || ext === "xml" || ext === "svg") return "markup";
  return hlLang(ext);
}

/** Parse `:42`, `#L10`, `#L10-L20`, `L10-20`, or `10-20` into a normalized 1-based line range. */
export function parseLineJump(raw: string, maxLines?: number): LineRange | null {
  const clean = raw.trim().replace(/^[:#]+/, "");
  const m = /^L?(\d+)(?:\s*[-–:]\s*L?(\d+))?$/i.exec(clean);
  if (!m) return null;
  let start = Number(m[1]);
  let end = m[2] ? Number(m[2]) : start;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 1 || end < 1) return null;
  if (end < start) [start, end] = [end, start];
  if (maxLines && maxLines > 0) {
    start = Math.min(start, maxLines);
    end = Math.min(end, maxLines);
  }
  return { start, end };
}

/** Build a clean `path:L10-L20` + fenced code excerpt to append into a chat draft (never auto-sent). */
export function formatFileQuote(path: string, text: string, range?: LineRange | null): string {
  const lines = text.split("\n");
  const lang = extOf(path);
  if (!range) {
    const excerpt = lines.slice(0, 60).join("\n");
    return `\`${path}\`\n\`\`\`${lang}\n${excerpt}\n\`\`\``;
  }
  const start = Math.max(1, Math.min(range.start, lines.length));
  const end = Math.max(start, Math.min(range.end, lines.length));
  const label = start === end ? `${path}:L${start}` : `${path}:L${start}-L${end}`;
  const excerpt = lines.slice(start - 1, end).join("\n");
  return `\`${label}\`\n\`\`\`${lang}\n${excerpt}\n\`\`\``;
}

/** Append a quoted file reference/excerpt into the active chat's unsent draft without sending it. */
export function appendQuoteToDraft(draftKey: string, quote: string): string | null {
  const prev = getDraft(draftKey);
  const sep = prev.trim().length > 0 ? (prev.endsWith("\n") ? "\n" : "\n\n") : "";
  const next = `${prev}${sep}${quote}\n`;
  if (!draftKey || next.length > MAX_LEN) return null;
  setDraft(draftKey, next);
  return next;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

/** Detect GitHub alert callout header (`[!NOTE]` .. `[!CAUTION]`) at the start of a blockquote. */
export function parseCallout(text: string): { kind: CalloutKind; rest: string } | null {
  const m = /^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(?:\r?\n|$)([\s\S]*)$/i.exec(text);
  if (!m) return null;
  return { kind: m[1].toLowerCase() as CalloutKind, rest: m[2] };
}

export function tableToCsv(rows: string[][]): string {
  return rows
    .map((row) =>
      row
        .map((cell) => {
          const clean = cell.replace(/\r?\n/g, " ").trim();
          return /[",]/.test(clean) ? `"${clean.replace(/"/g, '""')}"` : clean;
        })
        .join(","),
    )
    .join("\n");
}

export function tableToMarkdown(rows: string[][]): string {
  if (rows.length === 0) return "";
  const cols = Math.max(...rows.map((r) => r.length));
  const norm = rows.map((r) => {
    const out = r.map((c) => c.replace(/\|/g, "\\|").replace(/\r?\n/g, " ").trim());
    while (out.length < cols) out.push("");
    return out;
  });
  const head = `| ${norm[0].join(" | ")} |`;
  const sep = `| ${Array.from({ length: cols }, () => "---").join(" | ")} |`;
  const body = norm.slice(1).map((r) => `| ${r.join(" | ")} |`);
  return [head, sep, ...body].join("\n");
}

/** Cap the backing bitmap independently of the CSS zoom level. */
export function pdfRenderScale(page: { width: number; height: number }, targetWidth: number, maxPixels: number) {
  const { width, height } = page;
  const scale = Math.min(targetWidth / width, 4096 / width, 4096 / height, Math.sqrt(maxPixels / (width * height)));
  if (!(scale > 0 && width * scale >= 1 && height * scale >= 1)) throw new Error("Invalid PDF page size");
  return scale;
}

/** The PDF viewer's previous/next: one page at a time, never before page 1 or past the last */
export function stepPdfPage(page: number, delta: -1 | 1, total: number): number {
  return Math.min(Math.max(1, total), Math.max(1, page + delta));
}

/** Decode base64 ASCII string into a Uint8Array safely in browser and Node tests. */
export function base64ToBytes(b64: string): Uint8Array {
  if (typeof atob === "function") {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  return Uint8Array.from(Buffer.from(b64, "base64"));
}

export const FILES_CHUNK_BYTES = 1024 * 1024;
export const FILES_MAX_BYTES = 25 * 1024 * 1024;

/** Refused as the bridge refuses a file over its cap: FileViewer shows `files.tooBig` for this code */
const tooBig = () => Object.assign(new Error("too_big"), { code: "too_big" });

/** Fetch a binary file up to 25 MiB via `files.read` chunks and report progress. A larger file is refused before any
 *  more of it is read, never cut short at the cap: a cut image or PDF would draw as a broken one. */
export async function readChunkedFile(
  reader: (offset: number, length: number) => Promise<FilesReadResult>,
  first?: Extract<FilesReadResult, { kind: "binary" }>,
  onProgress?: (pct: number) => void,
): Promise<{ bytes: Uint8Array; mime: string }> {
  const start = first ?? await reader(0, FILES_CHUNK_BYTES);
  if (start.kind === "text") return { bytes: new TextEncoder().encode(start.text), mime: start.mime };
  const changed = () => Object.assign(new Error("changed"), { code: "changed" });
  if (start.size > FILES_MAX_BYTES) throw tooBig();
  if (!Number.isInteger(start.size) || start.size < 0) throw changed();
  const bytes = new Uint8Array(start.size);
  let offset = 0;
  let part: FilesReadResult = start;
  while (true) {
    if (part.size > FILES_MAX_BYTES) throw tooBig();
    if (part.kind !== "binary" || part.path !== start.path || part.version !== start.version ||
        part.size !== start.size || part.offset !== offset) throw changed();
    const chunk = base64ToBytes(part.base64);
    const end = offset + chunk.length;
    if (chunk.length !== part.length || end > bytes.length || part.eof !== (end === bytes.length) ||
        (!part.eof && !chunk.length)) throw changed();
    bytes.set(chunk, offset);
    offset = end;
    onProgress?.(part.eof ? 100 : Math.min(99, Math.round((offset / bytes.length) * 100)));
    if (part.eof) return { bytes, mime: start.mime };
    part = await reader(offset, FILES_CHUNK_BYTES);
  }
}

/** Per-session remembered open file & recently closed files (kept in memory per target key). */
interface FileLocation { path: string; root?: string }
const lastOpenByTarget = new Map<string, FileLocation>();
const listeners = new Set<() => void>();

export function onFileSelection(fn: () => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function fileSelection(owner: string) {
  return lastOpenByTarget.get(owner);
}

const recentClosedByTarget = new Map<string, string[]>();
const RECENT_MAX = 8;

export function getRememberedFile(targetKey: string): string | null {
  return fileSelection(targetKey)?.path ?? null;
}

export function setRememberedFile(targetKey: string, path: string | null, root?: string): void {
  if (path) lastOpenByTarget.set(targetKey, { path, root });
  else lastOpenByTarget.delete(targetKey);
  for (const fn of listeners) fn();
}

export function pushRecentClosed(targetKey: string, path: string): string[] {
  const prev = recentClosedByTarget.get(targetKey) ?? [];
  const next = [path, ...prev.filter((p) => p !== path)].slice(0, RECENT_MAX);
  recentClosedByTarget.set(targetKey, next);
  return next;
}

export function getRecentClosed(targetKey: string): string[] {
  return recentClosedByTarget.get(targetKey) ?? [];
}
