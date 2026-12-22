// Pure helpers for the Built-in Preview & Design Mode element picker:
// - Strict localhost-only URL parsing and validation
// - Untrusted postMessage payload sanitization (`parseDesignPick`)
// - Compact, readable context formatting for the agent/chat composer

export interface DesignPickRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface DesignPickPayload {
  tag: string;
  id?: string;
  classes?: string[];
  selector: string;
  text?: string;
  styles?: Record<string, string>;
  rect?: DesignPickRect;
  sourceHint?: string;
  url?: string;
}

const MAX_TAG = 32;
const MAX_ID = 128;
const MAX_CLASS = 64;
const MAX_CLASSES = 24;
const MAX_SELECTOR = 256;
const MAX_TEXT = 200;
const MAX_SOURCE = 260;
const MAX_STYLE_KEY = 40;
const MAX_STYLE_VAL = 120;
const MAX_STYLES = 20;

const STYLE_ORDER = [
  "display",
  "position",
  "flexDirection",
  "gap",
  "color",
  "backgroundColor",
  "fontSize",
  "fontWeight",
  "fontFamily",
  "padding",
  "margin",
  "borderRadius",
  "width",
  "height",
] as const;

const NOISE_STYLE_VALUES = new Set(["none", "normal", "auto", "static", "rgba(0, 0, 0, 0)", "transparent", "0px"]);

/** Strip ASCII control characters and collapse whitespace. */
function cleanInline(raw: string, max: number): string {
  // eslint-disable-next-line no-control-regex
  return raw.replace(/[\u0000-\u001f\u007f-\u009f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, max);
}

/** Sanitize a CSS selector string: strip control chars, collapse spaces, cap length. */
export function sanitizeSelector(raw: string): string {
  return cleanInline(raw, MAX_SELECTOR);
}

/** Convert camelCase style property names to kebab-case for readable CSS output. */
function toKebab(prop: string): string {
  return prop.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
}

/** Sanitize computed style key/value pairs, keeping clean CSS entries and filtering empty or noise values. */
export function sanitizeStyles(raw: unknown): Record<string, string> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const src = raw as Record<string, unknown>;
  const out: Record<string, string> = {};
  let count = 0;
  const keys = [
    ...STYLE_ORDER.filter((k) => k in src),
    ...Object.keys(src).filter((k) => !(STYLE_ORDER as readonly string[]).includes(k)),
  ];
  for (const key of keys) {
    if (count >= MAX_STYLES) break;
    const v = src[key];
    if (typeof v !== "string") continue;
    const cleanKey = key.replace(/[^a-zA-Z0-9-]/g, "").slice(0, MAX_STYLE_KEY);
    const cleanVal = cleanInline(v, MAX_STYLE_VAL);
    if (!cleanKey || !cleanVal) continue;
    if (NOISE_STYLE_VALUES.has(cleanVal.toLowerCase())) continue;
    out[toKebab(cleanKey)] = cleanVal;
    count += 1;
  }
  return out;
}

/** Validate and sanitize an untrusted `omher-design-pick` payload from the preview iframe. */
export function parseDesignPick(raw: unknown): DesignPickPayload | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const o = raw as Record<string, unknown>;
  if (typeof o.tag !== "string") return null;
  const tag = o.tag.toLowerCase().replace(/[^a-z0-9:-]/g, "").slice(0, MAX_TAG);
  if (!tag) return null;

  const id = typeof o.id === "string" ? cleanInline(o.id, MAX_ID) : "";
  const classes = Array.isArray(o.classes)
    ? o.classes
        .filter((c): c is string => typeof c === "string")
        .map((c) => cleanInline(c, MAX_CLASS))
        .filter(Boolean)
        .slice(0, MAX_CLASSES)
    : [];

  const selectorRaw = typeof o.selector === "string" ? sanitizeSelector(o.selector) : "";
  const selector = selectorRaw || (id ? `#${id}` : classes.length ? `${tag}.${classes.slice(0, 2).join(".")}` : tag);

  const text = typeof o.text === "string" ? cleanInline(o.text, MAX_TEXT) : "";
  const sourceHint = typeof o.sourceHint === "string" ? cleanInline(o.sourceHint, MAX_SOURCE) : "";
  const url = typeof o.url === "string" ? cleanInline(o.url, 400) : "";
  const styles = sanitizeStyles(o.styles);

  let rect: DesignPickRect | undefined;
  if (o.rect && typeof o.rect === "object" && !Array.isArray(o.rect)) {
    const r = o.rect as Record<string, unknown>;
    if (
      typeof r.x === "number" &&
      Number.isFinite(r.x) &&
      typeof r.y === "number" &&
      Number.isFinite(r.y) &&
      typeof r.width === "number" &&
      Number.isFinite(r.width) &&
      typeof r.height === "number" &&
      Number.isFinite(r.height)
    ) {
      rect = {
        x: Math.round(r.x),
        y: Math.round(r.y),
        width: Math.max(0, Math.round(r.width)),
        height: Math.max(0, Math.round(r.height)),
      };
    }
  }

  return {
    tag,
    ...(id ? { id } : {}),
    ...(classes.length ? { classes } : {}),
    selector,
    ...(text ? { text } : {}),
    ...(Object.keys(styles).length ? { styles } : {}),
    ...(rect ? { rect } : {}),
    ...(sourceHint ? { sourceHint } : {}),
    ...(url ? { url } : {}),
  };
}

/** Short one-line element summary such as `button#save.btn.primary`. */
export function summarizeElement(pick: DesignPickPayload): string {
  let out = pick.tag;
  if (pick.id) out += `#${pick.id}`;
  if (pick.classes?.length) out += `.${pick.classes.slice(0, 3).join(".")}`;
  return out;
}

/** What a preview iframe's Design Mode bridge said: it loaded (handing over the port Design Mode on/off goes
 *  through), or the person picked an element. */
export type DesignFrameMessage = { kind: "ready"; port: MessagePort | null } | { kind: "pick"; pick: DesignPickPayload };

/** The origin a preview iframe's messages carry. A sandboxed frame (no `allow-same-origin`) has an opaque origin,
 *  which `MessageEvent.origin` serializes as `"null"`. */
export function previewFrameOrigin(proxyOrigin: string | null, sandboxed: boolean): string | null {
  if (!proxyOrigin) return null;
  return sandboxed ? "null" : proxyOrigin;
}

/** Read a `message` event as a Design Mode bridge message, or null for anything else: an event from any window but
 *  the preview iframe's own, from any origin but `frameOrigin`, or with a malformed payload. */
export function readDesignFrameMessage(
  e: Pick<MessageEvent, "source" | "origin" | "data" | "ports">,
  frame: Window | null | undefined,
  frameOrigin: string | null,
): DesignFrameMessage | null {
  if (!frame || e.source !== frame) return null;
  if (!frameOrigin || e.origin !== frameOrigin) return null;
  const data = e.data as { type?: unknown; payload?: unknown } | null;
  if (!data || typeof data !== "object") return null;
  if (data.type === "omher-design-ready") return { kind: "ready", port: e.ports?.[0] ?? null };
  if (data.type === "omher-design-pick") {
    const pick = parseDesignPick(data.payload);
    return pick ? { kind: "pick", pick } : null;
  }
  return null;
}

/** Format a picked DOM element as a compact, readable context block for the chat/agent composer. */
export function formatDesignPickContext(pick: DesignPickPayload): string {
  const lines: string[] = ["[UI Element from Preview]"];
  lines.push(`- Element: \`<${summarizeElement(pick)}>\``);
  if (pick.selector) lines.push(`- Selector: \`${sanitizeSelector(pick.selector)}\``);
  if (pick.sourceHint) lines.push(`- Source: \`${cleanInline(pick.sourceHint, MAX_SOURCE)}\``);
  if (pick.text) lines.push(`- Text: "${cleanInline(pick.text, MAX_TEXT).replace(/"/g, '\\"')}"`);
  if (pick.rect) lines.push(`- Bounds: \`${pick.rect.width}×${pick.rect.height} @ (${pick.rect.x}, ${pick.rect.y})\``);
  if (pick.styles && Object.keys(pick.styles).length > 0) {
    const clean = sanitizeStyles(pick.styles);
    const pairs = Object.entries(clean).map(([k, v]) => `${k}: ${v}`);
    if (pairs.length) lines.push(`- Styles: \`${pairs.join("; ")}\``);
  }
  return lines.join("\n");
}

/** Append formatted element context to an existing composer draft without duplicating it. */
export function appendContextToDraft(existing: string, context: string): string {
  const ctx = context.trim();
  if (!ctx) return existing;
  const trimmed = existing.trim();
  if (!trimmed) return `${ctx}\n`;
  if (trimmed.includes(ctx)) return existing;
  return `${existing.trimEnd()}\n\n${ctx}\n`;
}

const DESIGN_BLOCK_HEADER = "[UI Element from Preview]";

export interface ParsedDesignContext {
  /** Short element summary without surrounding angle brackets, e.g. `button#hero-cta`. */
  element: string;
  selector?: string;
  source?: string;
  text?: string;
  bounds?: string;
  styles?: string;
  /** Exact raw `[UI Element from Preview]` block text as present in the message. */
  raw: string;
}

export interface ExtractedDesignContexts {
  elements: ParsedDesignContext[];
  body: string;
}

function stripBackticks(raw: string): string {
  const t = raw.trim();
  return t.length >= 2 && t.startsWith("`") && t.endsWith("`") ? t.slice(1, -1).trim() : t;
}

function unquoteField(raw: string): string {
  const t = raw.trim();
  if (t.length >= 2 && t.startsWith('"') && t.endsWith('"')) {
    return t.slice(1, -1).replace(/\\"/g, '"');
  }
  return t;
}

function trimBlankEdgeLines(lines: string[]): string {
  let start = 0;
  let end = lines.length;
  while (start < end && lines[start].trim() === "") start += 1;
  while (end > start && lines[end - 1].trim() === "") end -= 1;
  return lines.slice(start, end).join("\n");
}

/** Compose an outgoing chat message from the user's prompt and attached Design Mode element picks so the agent
 *  receives full selector/source/bounds/styles while the chat bubble can render compact chips. */
export function composeMessageWithDesignElements(userText: string, picks: readonly DesignPickPayload[]): string {
  if (!picks.length) return userText;
  const blocks = picks.map((p) => formatDesignPickContext(p)).join("\n\n");
  const trimmed = userText.trim();
  if (!trimmed) return blocks;
  return `${trimmed}\n\n${blocks}`;
}

/** Parse `[UI Element from Preview]` context blocks out of a chat message, returning the structured element metadata
 *  and the clean remaining user prompt body. Leaves normal messages untouched with zero false positives. */
export function extractDesignContexts(text: string): ExtractedDesignContexts {
  if (!text.includes(DESIGN_BLOCK_HEADER)) return { elements: [], body: text };

  const lines = text.split(/\r?\n/);
  const elements: ParsedDesignContext[] = [];
  const chunks: string[][] = [];
  let curChunk: string[] = [];

  let i = 0;
  while (i < lines.length) {
    if (
      lines[i].trimEnd() === DESIGN_BLOCK_HEADER &&
      i + 1 < lines.length &&
      /^- Element:\s+\S/.test(lines[i + 1])
    ) {
      const elRaw = stripBackticks(lines[i + 1].replace(/^- Element:\s+/, ""));
      const element = elRaw.replace(/^<(.*)>$/, "$1").trim();
      if (element) {
        let selector: string | undefined;
        let source: string | undefined;
        let textVal: string | undefined;
        let bounds: string | undefined;
        let styles: string | undefined;
        let j = i + 2;
        while (j < lines.length) {
          const line = lines[j];
          let m: RegExpExecArray | null;
          if ((m = /^- Selector:\s+(.+)$/.exec(line))) {
            selector = stripBackticks(m[1]);
          } else if ((m = /^- Source:\s+(.+)$/.exec(line))) {
            source = stripBackticks(m[1]);
          } else if ((m = /^- Text:\s+(.+)$/.exec(line))) {
            textVal = unquoteField(m[1]);
          } else if ((m = /^- Bounds:\s+(.+)$/.exec(line))) {
            bounds = stripBackticks(m[1]);
          } else if ((m = /^- Styles:\s+(.+)$/.exec(line))) {
            styles = stripBackticks(m[1]);
          } else {
            break;
          }
          j += 1;
        }
        elements.push({
          element,
          ...(selector ? { selector } : {}),
          ...(source ? { source } : {}),
          ...(textVal ? { text: textVal } : {}),
          ...(bounds ? { bounds } : {}),
          ...(styles ? { styles } : {}),
          raw: lines.slice(i, j).join("\n"),
        });
        chunks.push(curChunk);
        curChunk = [];
        i = j;
        continue;
      }
    }
    curChunk.push(lines[i]);
    i += 1;
  }
  chunks.push(curChunk);

  if (!elements.length) return { elements: [], body: text };
  const body = chunks.map(trimBlankEdgeLines).filter(Boolean).join("\n\n");
  return { elements, body };
}

export interface LocalPreviewTarget {
  port: number;
  path: string;
  displayUrl: string;
}

/** Strictly parse and validate a preview URL or relative path against loopback only.
 *  Returns null for any non-localhost host, non-http scheme, or invalid port. */
export function validatePreviewUrl(input: string, fallbackPort: number): LocalPreviewTarget | null {
  const raw = input.trim();
  if (!raw) {
    if (!Number.isInteger(fallbackPort) || fallbackPort < 1 || fallbackPort > 65_535) return null;
    return { port: fallbackPort, path: "/", displayUrl: `http://localhost:${fallbackPort}/` };
  }

  // Relative path such as `/dashboard?tab=1`
  if (raw.startsWith("/") && !raw.startsWith("//")) {
    if (!Number.isInteger(fallbackPort) || fallbackPort < 1 || fallbackPort > 65_535) return null;
    return { port: fallbackPort, path: raw, displayUrl: `http://localhost:${fallbackPort}${raw}` };
  }

  const withScheme = /^https?:\/\//i.test(raw) ? raw : /^[a-z0-9.:\[\]-]+(?::\d+)?(?:[/?#].*)?$/i.test(raw) ? `http://${raw}` : "";
  if (!withScheme) return null;

  let parsed: URL;
  try {
    parsed = new URL(withScheme);
  } catch {
    return null;
  }

  if (parsed.protocol !== "http:") return null;
  if (parsed.username || parsed.password) return null;
  const host = parsed.hostname.toLowerCase();
  if (host !== "localhost" && host !== "127.0.0.1" && host !== "[::1]" && host !== "::1") return null;

  const port = parsed.port ? Number(parsed.port) : fallbackPort;
  if (!Number.isInteger(port) || port < 1 || port > 65_535) return null;

  const path = `${parsed.pathname || "/"}${parsed.search}${parsed.hash}`;
  return {
    port,
    path,
    displayUrl: `http://localhost:${port}${path}`,
  };
}
