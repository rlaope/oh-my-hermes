// Tauri / remote-web bridge for the authenticated preview proxy (src-tauri/src/preview.rs & remote/server.mjs).
// In a plain browser / test environment without Tauri internals, falls back directly to `http://127.0.0.1:<port>`.

export interface PreviewProxySession {
  url: string;
  sandbox: boolean;
}

function hasTauri(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

export function isPhoneWeb(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean((window as unknown as { __OMHER_RELAY__?: unknown }).__OMHER_RELAY__);
}

function defaultParentOrigin(): string | undefined {
  if (typeof window === "undefined") return undefined;
  const origin = window.location?.origin;
  if (!origin || origin === "null") return undefined;
  return origin;
}

const PREVIEW_PREFIX_RE = /^(\/preview\/\d{4,5}\/[A-Za-z0-9_-]{16,128})(?:\/.*)?$/;

/** Whether a proxy URL resolves to a same-origin `/preview/...` route that MUST run in a sandboxed iframe. */
export function isSameOriginPreviewUrl(proxyUrl: string): boolean {
  const trimmed = proxyUrl.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("/preview/") && !trimmed.startsWith("//")) return true;
  try {
    const u = new URL(trimmed);
    const sameOrigin = typeof window !== "undefined" && window.location?.origin === u.origin;
    return sameOrigin && (PREVIEW_PREFIX_RE.test(u.pathname) || u.pathname.startsWith("/preview/"));
  } catch {
    return false;
  }
}

/** Build the iframe URL and strict expected origin from a proxy URL (http:, https:, or same-origin /preview/... path). */
export function buildPreviewFrameUrl(proxyUrl: string, path: string): { src: string; origin: string } | null {
  try {
    const trimmed = proxyUrl.trim();
    if (!trimmed) return null;
    const isRelPreview = trimmed.startsWith("/preview/") && !trimmed.startsWith("//");
    const baseOrigin = defaultParentOrigin() ?? "http://localhost";
    const base = isRelPreview ? new URL(trimmed, baseOrigin) : new URL(trimmed);
    if (base.protocol !== "http:" && base.protocol !== "https:") return null;
    const safePath = path.startsWith("/") && !path.startsWith("//") ? path : "/";
    const prefixMatch = PREVIEW_PREFIX_RE.exec(base.pathname);
    let targetUrl: URL;
    if (prefixMatch) {
      const prefix = prefixMatch[1];
      targetUrl = new URL(`${prefix}${safePath}`, base.origin);
    } else {
      targetUrl = new URL(safePath, base.origin);
    }
    if (targetUrl.origin !== base.origin || (prefixMatch && !targetUrl.pathname.startsWith(prefixMatch[1] + "/"))) return null;
    const token = base.searchParams.get("__omher_token");
    if (token) {
      targetUrl.searchParams.set("__omher_token", token);
    }
    const src = isRelPreview ? `${targetUrl.pathname}${targetUrl.search}${targetUrl.hash}` : targetUrl.toString();
    return { src, origin: base.origin };
  } catch {
    return null;
  }
}

// The host stops by target port. A later mount must wait for that port's previous
// start and cleanup, including starts that finish after the old pane disappeared.
const transitions = new Map<number, Promise<unknown>>();

async function inOrder<T>(port: number, run: () => Promise<T>): Promise<T> {
  const prior = transitions.get(port);
  const next = prior ? prior.then(run, run) : run();
  transitions.set(port, next);
  try {
    return await next;
  } finally {
    if (transitions.get(port) === next) transitions.delete(port);
  }
}

/** Start (or reuse) the preview proxy for `port`, returning `{ url, sandbox }`. */
export async function startPreviewProxySession(port: number, parentOrigin?: string): Promise<PreviewProxySession> {
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error("Invalid port");
  }
  return inOrder(port, () => startSession(port, parentOrigin ?? defaultParentOrigin()));
}

async function startSession(port: number, resolvedOrigin?: string): Promise<PreviewProxySession> {
  if (hasTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    const res = await invoke<string | { url?: string; sandbox?: boolean }>("preview_proxy_start", { port, parentOrigin: resolvedOrigin });
    if (typeof res === "string") {
      return { url: res, sandbox: false };
    }
    if (res && typeof res.url === "string" && res.url) {
      return { url: res.url, sandbox: Boolean(res.sandbox) };
    }
    throw new Error("Invalid preview proxy response");
  }
  return { url: `http://127.0.0.1:${port}`, sandbox: false };
}

/** Start (or reuse) the local preview proxy for `port`, returning its URL. */
export async function startPreviewProxy(port: number, parentOrigin?: string): Promise<string> {
  const session = await startPreviewProxySession(port, parentOrigin);
  return session.url;
}

/** Stop the local preview proxy for `port` if running. */
export async function stopPreviewProxy(port: number): Promise<void> {
  if (!Number.isInteger(port) || port < 1 || port > 65_535) return;
  if (!hasTauri()) return;
  await inOrder(port, async () => {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("preview_proxy_stop", { port });
  });
}
