// The remote web server: one origin on 127.0.0.1 that a tunnel publishes. It serves the omher page
// with the phone script at its top, relays Tauri calls at /relay (relay.mjs), and carries the page's
// bridge WebSocket at /bridge to the bridge the server's app started, adding the bridge's own token
// on this side so it never reaches a phone.
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { pipeline } from "node:stream";
import { fileURLToPath } from "node:url";
import { createGzip } from "node:zlib";
import { createAccessVerifier, isPlainObject, readBoundedJson } from "./access.mjs";
import { createPushService, startPushWatcher } from "./push.mjs";
import { clientKey, createAuthLimiter, createRelay, parseReqUrl, sameToken, socketLive, tooMany, upgradeToken, WS_PROTOCOL, wsFrame } from "./relay.mjs";

// A path, not a URL: a folder with a space in its name stays itself (not `%20`).
const HERE = path.dirname(fileURLToPath(import.meta.url));
const MAX_FEED_BYTES = 64 * 1024;
const MAX_BRIDGE_FRAME_BYTES = 32 * 1024 * 1024;
export const PHONE_REFUSED_BRIDGE_OPS = Object.freeze([
  "bots.routes_set",
  "bots.delete",
  "computer.toggle",
  "computer.install",
  "computer.grant",
  "machines.set",
  "device.authorize",
  "device.exec",
  "connections.status",
  // rule 123: saved logins and password managers are managed on the computer
  "logins.list", "logins.add", "logins.update", "logins.remove",
  "managers.set", "managers.unlock", "managers.lock",
]);
const PHONE_REFUSED_BRIDGE_SET = new Set(PHONE_REFUSED_BRIDGE_OPS);

// Filters client <-> upstream WebSocket traffic on `/bridge?link=<port>` connections (older remote bridges that do
// not inspect `X-Omher-Client: phone`).
// 1. Waits for upstream's HTTP 101 response header terminator (`\r\n\r\n`) before inspecting client frames or writing
//    synthetic error frames to `sock`.
// 2. Frames upstream -> client bytes at RFC 6455 frame boundaries so synthetic error replies are queued strictly
//    between complete server frames and can never interleave mid-frame.
// 3. Fail-closed on client -> upstream messages: rejects binary frames (opcode 2), non-JSON or non-object payloads
//    (eliminating Python `json.loads` `NaN`/`Infinity`/UTF-16 parser mismatches), and any `op` in
//    `PHONE_REFUSED_BRIDGE_OPS`, replying directly with a standard bridge error without forwarding a byte upstream.
// 4. A client Close is forwarded and ends the reading of client frames, but upstream frames keep flowing until
//    upstream's own Close reply, which is forwarded before both ends close (a clean 1000, not 1006).
// 5. For a phone that offered the omher subprotocol (`answersProtocol`), the 101 is passed on naming it.
const answersProtocol = new WeakSet();

function pipeFilteredPhoneBridge(sock, upstream, initialHead) {
  const MAX_BRIDGE_FRAGMENTS = 1024;
  const addProtocol = answersProtocol.has(sock);
  let clientClosed = false;
  let cBuf = Buffer.alloc(0);
  let rawParts = [];
  let textParts = [];
  let msgLen = 0;
  let inMessage = false;
  let msgOpcode = 0;
  let closed = false;
  let upgraded = false;
  let uBuf = Buffer.alloc(0);
  let uInMessage = false;
  const pendingReplies = [];

  const flushReplies = () => {
    while (upgraded && !closed && !uInMessage && uBuf.length === 0 && pendingReplies.length && socketLive(sock)) {
      sock.write(pendingReplies.shift());
    }
  };

  const failProtocol = () => {
    closed = true;
    if (upgraded && socketLive(sock)) sock.end(wsFrame(8, Buffer.from([0x03, 0xea])));
    else sock.destroy();
    upstream.destroy();
  };

  const sendErrorReply = (id, code, message) => {
    const body = JSON.stringify({ id: typeof id === "string" ? id : null, ok: false, error: { code, message } });
    const frame = wsFrame(1, Buffer.from(body, "utf8"));
    if (upgraded && !closed && !uInMessage && uBuf.length === 0 && pendingReplies.length === 0) {
      if (socketLive(sock)) sock.write(frame);
    } else {
      pendingReplies.push(frame);
    }
  };

  const drainClient = () => {
    if (closed || clientClosed || !upgraded) return;
    for (;;) {
      if (cBuf.length < 2) return;
      const b0 = cBuf[0];
      const b1 = cBuf[1];
      const fin = (b0 & 0x80) !== 0;
      const rsv = b0 & 0x70;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      const control = opcode >= 8;
      if (
        rsv !== 0 ||
        !masked ||
        ![0, 1, 2, 8, 9, 10].includes(opcode) ||
        (control && (!fin || (b1 & 0x7f) > 125)) ||
        (opcode === 0 && !inMessage) ||
        ((opcode === 1 || opcode === 2) && inMessage)
      ) {
        failProtocol();
        return;
      }
      let len = b1 & 0x7f;
      let off = 2;
      if (len === 126) {
        if (cBuf.length < 4) return;
        len = cBuf.readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (cBuf.length < 10) return;
        const big = cBuf.readBigUInt64BE(2);
        if (big > BigInt(MAX_BRIDGE_FRAME_BYTES)) { failProtocol(); return; }
        len = Number(big);
        off = 10;
      }
      if (!control && msgLen + len > MAX_BRIDGE_FRAME_BYTES) { failProtocol(); return; }
      const total = off + 4 + len;
      if (cBuf.length < total) return;
      const wireFrame = cBuf.subarray(0, total);
      cBuf = cBuf.subarray(total);

      if (control) {
        if (socketLive(upstream)) upstream.write(wireFrame);
        if (opcode === 8) { clientClosed = true; return; }
        continue;
      }
      const mask = wireFrame.subarray(off, off + 4);
      const payload = Buffer.from(wireFrame.subarray(off + 4));
      for (let i = 0; i < payload.length; i += 1) payload[i] ^= mask[i & 3];
      if (!inMessage) msgOpcode = opcode;
      if (rawParts.length >= MAX_BRIDGE_FRAGMENTS) { failProtocol(); return; }
      rawParts.push(wireFrame);
      textParts.push(payload);
      msgLen += payload.length;
      inMessage = !fin;
      if (!fin) continue;

      const fullPayload = Buffer.concat(textParts, msgLen);
      const framesToSend = rawParts;
      rawParts = [];
      textParts = [];
      msgLen = 0;

      if (msgOpcode !== 1) {
        sendErrorReply(null, "bad_request", "binary frames are not allowed on remote bridge links");
        continue;
      }
      let parsed;
      try {
        parsed = JSON.parse(fullPayload.toString("utf8"));
      } catch {
        sendErrorReply(null, "bad_request", "frame is not valid JSON");
        continue;
      }
      if (!isPlainObject(parsed) || typeof parsed.op !== "string") {
        sendErrorReply(parsed?.id, "bad_request", "need JSON object with string op");
        continue;
      }
      if (PHONE_REFUSED_BRIDGE_SET.has(parsed.op)) {
        sendErrorReply(parsed.id, "forbidden", `${parsed.op} is not available from a phone`);
        continue;
      }
      if (socketLive(upstream)) {
        for (const f of framesToSend) upstream.write(f);
      }
    }
  };

  upstream.on("data", (chunk) => {
    if (closed || !chunk?.length) return;
    uBuf = uBuf.length ? Buffer.concat([uBuf, chunk]) : Buffer.from(chunk);
    if (upgraded && uBuf.length > MAX_BRIDGE_FRAME_BYTES + 1024) { failProtocol(); return; }
    if (!upgraded) {
      const idx = uBuf.indexOf("\r\n\r\n");
      if (idx < 0) {
        if (uBuf.length > 16 * 1024) { closed = true; sock.destroy(); upstream.destroy(); }
        return;
      }
      const headerBuf = uBuf.subarray(0, idx + 4);
      uBuf = uBuf.subarray(idx + 4);
      const statusLine = headerBuf.toString("latin1").split("\r\n", 1)[0];
      const switched = /^HTTP\/1\.[01] 101\b/.test(statusLine);
      if (socketLive(sock)) sock.write(addProtocol && switched ? withProtocolHeader(headerBuf) : headerBuf);
      if (!switched) {
        if (uBuf.length && socketLive(sock)) sock.write(uBuf);
        uBuf = Buffer.alloc(0);
        closed = true;
        sock.end();
        upstream.destroy();
        return;
      }
      upgraded = true;
      drainClient();
      if (closed) return;
    }
    for (;;) {
      if (closed || uBuf.length < 2) break;
      const b0 = uBuf[0];
      const b1 = uBuf[1];
      const uFin = (b0 & 0x80) !== 0;
      const uOp = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let len = b1 & 0x7f;
      let off = 2;
      if (len === 126) {
        if (uBuf.length < 4) break;
        len = uBuf.readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (uBuf.length < 10) break;
        const big = uBuf.readBigUInt64BE(2);
        if (big > BigInt(MAX_BRIDGE_FRAME_BYTES)) { failProtocol(); return; }
        len = Number(big);
        off = 10;
      }
      const total = off + (masked ? 4 : 0) + len;
      if (uBuf.length < total) break;
      const frame = uBuf.subarray(0, total);
      uBuf = uBuf.subarray(total);
      if (uOp < 8) uInMessage = !uFin;
      if (socketLive(sock)) sock.write(frame);
      if (uOp === 8 && clientClosed) {
        closed = true;
        sock.end();
        upstream.end();
        return;
      }
      flushReplies();
    }
    flushReplies();
  });

  sock.on("data", (chunk) => {
    if (closed || clientClosed || !chunk?.length) return;
    cBuf = cBuf.length ? Buffer.concat([cBuf, chunk]) : Buffer.from(chunk);
    if (cBuf.length > MAX_BRIDGE_FRAME_BYTES + 1024) { failProtocol(); return; }
    drainClient();
  });
  if (initialHead?.length) {
    if (initialHead.length > MAX_BRIDGE_FRAME_BYTES + 1024) { failProtocol(); return; }
    cBuf = Buffer.from(initialHead);
  }
}
// A 101 response head (ending in the blank line) that also names the subprotocol the phone offered: the bridge
// itself never sees the phone's offer, and a browser fails a socket whose offer the 101 does not answer.
function withProtocolHeader(headerBuf) {
  const text = headerBuf.toString("latin1");
  if (/\r\nsec-websocket-protocol\s*:/i.test(text)) return headerBuf;
  return Buffer.from(text.slice(0, -2) + `Sec-WebSocket-Protocol: ${WS_PROTOCOL}\r\n\r\n`, "latin1");
}

const redactSecrets = (s) => String(s ?? "")
  .replace(/((?:token|key|secret|password|authorization)=)[^\s&"']+/gi, "$1[REDACTED]")
  .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [REDACTED]")
  .replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, "[REDACTED_EMAIL]");

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".webp": "image/webp",
  ".pdf": "application/pdf",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".wasm": "application/wasm",
  ".webmanifest": "application/manifest+json",
};

// A value as a script literal: JSON with every `<` escaped, so a folder named `</script>` stays text.
const literal = (v) => JSON.stringify(v).replace(/</g, "\\u003c");

// What makes the page installable on a phone: the manifest (fetched with the Access cookie, which a
// manifest request otherwise leaves out), the iOS home-screen tags, and a viewport that runs under the
// status bar and home indicator so the app's env(safe-area-inset-*) paddings take effect. Only phones get
// these; the desktop app shows dist/index.html as it is.
const INSTALL_TAGS = [
  '<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">',
  '<meta name="color-scheme" content="dark light">',
  '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">',
  '<meta name="theme-color" content="#0c0c0e" media="(prefers-color-scheme: dark)">',
  '<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">',
  '<meta name="mobile-web-app-capable" content="yes">',
  '<meta name="apple-mobile-web-app-capable" content="yes">',
  '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
  '<meta name="apple-mobile-web-app-title" content="omher">',
  '<link rel="apple-touch-icon" href="/pwa/apple-touch-icon.png">',
].join("");
// The worker's bytes change with each deploy (the build comment `/sw.js` is served with), so a page checks
// for a new one at load and each time it is shown again.
const REGISTER_SW =
  `if("serviceWorker" in navigator)addEventListener("load",()=>{navigator.serviceWorker.register("/sw.js",{updateViaCache:"none"}).then((r)=>{r.update().catch(()=>{});document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible")r.update().catch(()=>{});});}).catch(()=>{});});`;

// The install files in pwa/, by the path the page asks for. The worker sits at the root so its scope is
// the whole app.
const PWA = path.join(HERE, "pwa");
const INSTALL_FILES = new Map([
  ["/manifest.webmanifest", "manifest.webmanifest"],
  ["/sw.js", "sw.js"],
  ...["icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"].map((f) => [`/pwa/${f}`, f]),
]);

// The page, with wire.js and phone.js inlined first in <head> so __TAURI_INTERNALS__ exists before
// any of omher's own modules run, then the install tags in place of the page's own viewport. `sessions`
// is the server's terminals as host.js lists them (`remote_sessions`), which phone.js turns into the
// page's TERMINALS rows.
// `scripts` holds wire.js and phone.js as read once at start: the bytes the build id was made from. The relay
// and bridge URLs carry no token: phone.js offers it as a WebSocket subprotocol, so it stays out of edge logs.
function phonePage(indexHtml, scripts, relayUrl, bridgeUrl, phoneToken, sessions = [], updateChannel = false, buildId = "", scriptNonce = "") {
  const config = `window.__OMHER_RELAY__=${literal(relayUrl)};window.__OMHER_REMOTE_BRIDGE__=${literal(bridgeUrl)};window.__OMHER_PHONE_TOKEN__=${literal(phoneToken)};window.__OMHER_UPDATE_CHANNEL__=${literal(Boolean(updateChannel))};window.__OMHER_BUILD__=${literal(buildId)};window.__OMHER_REMOTE_SESSIONS__=${literal(sessions)};`;
  const nonceAttr = scriptNonce ? ` nonce="${scriptNonce}"` : "";
  const script = `<script${nonceAttr}>${config}\n${scripts.wire}\n${scripts.phone}\n${REGISTER_SW}</script>`;
  if (!indexHtml.includes("<head>")) throw new Error("omher remote: index.html has no <head>");
  const withNoncedInline = nonceAttr ? indexHtml.replace(/<script>/g, `<script${nonceAttr}>`) : indexHtml;
  return withNoncedInline
    .replace(/<meta name="viewport"[^>]*>\s*/i, "")
    .replace(/<meta name="color-scheme"[^>]*>\s*/i, "")
    .replace("<head>", () => "<head>" + script + INSTALL_TAGS);
}

const SEMVER = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$/;
function semverNewer(latest, current) {
  const a = SEMVER.exec(String(latest ?? "").trim());
  const b = SEMVER.exec(String(current ?? "").trim());
  if (!a || !b) return false;
  for (let i = 1; i <= 3; i++) {
    const diff = Number(a[i]) - Number(b[i]);
    if (diff !== 0) return diff > 0;
  }
  // A release is newer than its own prereleases.
  if (!a[4] || !b[4]) return !a[4] && Boolean(b[4]);
  const ap = a[4].split(".");
  const bp = b[4].split(".");
  for (let i = 0; i < Math.max(ap.length, bp.length); i++) {
    if (i >= ap.length) return false;
    if (i >= bp.length) return true;
    const x = ap[i];
    const y = bp[i];
    if (x === y) continue;
    const xNum = /^\d+$/.test(x);
    const yNum = /^\d+$/.test(y);
    if (xNum && yNum) return Number(x) > Number(y);
    if (xNum !== yNum) return !xNum;
    return x > y;
  }
  return false;
}

function allowedFeedUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  let u;
  try { u = new URL(raw.trim()); } catch { return null; }
  return u.protocol === "https:" || (u.protocol === "http:" && u.hostname === "127.0.0.1") ? u.href : null;
}

async function checkUpdateFeed(feedUrl, currentVersion) {
  const target = allowedFeedUrl(feedUrl);
  if (!target) return null;
  try {
    const res = await fetch(target, { signal: AbortSignal.timeout(10_000), redirect: "error", headers: { Accept: "application/json" } });
    if (!res.ok) return undefined;
    const data = await readBoundedJson(res, MAX_FEED_BYTES, "feed");
    const version = typeof data?.version === "string" ? data.version.trim() : "";
    if (!SEMVER.test(version) || !SEMVER.test(currentVersion)) return undefined;
    return semverNewer(version, currentVersion) ? { version } : null;
  } catch {
    return undefined;
  }
}

function defaultAppVersion() {
  try {
    return JSON.parse(fs.readFileSync(path.join(HERE, "..", "package.json"), "utf8")).version || "0.0.0";
  } catch {
    return "0.0.0";
  }
}

// How long a page waits for the host's list of terminals before it is served with none.
export const SESSIONS_WAIT_MS = 1000;

// An explicit coding wins over "*", including a refusal. Prefer gzip on a tie.
function assetEncoding(accept = "") {
  const weights = new Map();
  for (const entry of accept.toLowerCase().split(",")) {
    const [coding, ...params] = entry.split(";").map((part) => part.trim());
    if (coding !== "gzip" && coding !== "identity" && coding !== "*") continue;
    const q = /^q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)$/.exec(params.join(";"));
    const weight = params.length === 0 ? 1 : Number(q?.[1] ?? 0);
    weights.set(coding, Math.min(weights.get(coding) ?? 1, weight));
  }
  const gzip = weights.get("gzip") ?? weights.get("*") ?? 0;
  const identity = weights.get("identity");
  if (gzip > 0 && gzip >= (identity ?? 0)) return "gzip";
  return identity === 0 || (identity === undefined && weights.get("*") === 0) ? null : "identity";
}

// The file under `root` that `urlPath` names, or null when it leaves `root` or is not a file.
function fileUnder(root, urlPath, realRoot = fs.realpathSync(root)) {
  let rel;
  try { rel = decodeURIComponent(urlPath.split("?")[0]); } catch { return null; }
  if (rel.includes("\0")) return null;
  const full = path.resolve(root, "." + path.posix.normalize("/" + rel));
  if (full !== root && !full.startsWith(root + path.sep)) return null;
  try {
    const st = fs.lstatSync(full);
    if (st.isSymbolicLink() || !st.isFile()) return null;
    const real = fs.realpathSync(full);
    if (real !== realRoot && !real.startsWith(realRoot + path.sep)) return null;
    return real;
  } catch { return null; }
}

// Sensitive system and credential directories that `/api/dirs` never enters or enumerates (aligned with
// `file_links.rs` and `files.tree`).
const FORBIDDEN_DIR_ROOTS = ["/etc", "/private/etc", "/proc", "/sys"];
const FORBIDDEN_DIR_SEGMENTS = new Set([".ssh", ".gnupg", ".aws", ".kube", ".hermes", ".omher", ".claude", ".codex", ".gemini"]);
function isForbiddenDir(absPath) {
  let check = absPath;
  try { check = fs.realpathSync(absPath); } catch { /* fall back to normalized path */ }
  for (const root of FORBIDDEN_DIR_ROOTS) {
    if (check === root || check.startsWith(root + "/")) return true;
  }
  const segs = check.split(/[\\/]/).filter(Boolean);
  for (const seg of segs) {
    if (FORBIDDEN_DIR_SEGMENTS.has(seg.toLowerCase())) return true;
  }
  return false;
}

// The folders in `dir` for the phone's folder picker: names only, sorted, no files and no contents.
// `dir` must be absolute; empty means the home folder. Hidden folders are left out unless asked for.
function listDirs(dir, { hidden = false, home = os.homedir() } = {}) {
  const at = path.resolve(dir || home);
  if (dir && !path.isAbsolute(dir)) throw new Error("not an absolute path");
  if (isForbiddenDir(at)) {
    const err = new Error("not allowed");
    err.code = "EACCES";
    throw err;
  }
  const dirs = fs.readdirSync(at, { withFileTypes: true })
    .filter((e) => (e.isDirectory() || (e.isSymbolicLink() && isDir(path.join(at, e.name)))) && (hidden || !e.name.startsWith(".")))
    .filter((e) => !isForbiddenDir(path.join(at, e.name)))
    .map((e) => e.name)
    .sort((a, b) => a.localeCompare(b));
  const parent = path.dirname(at);
  return { path: at, parent: parent === at || isForbiddenDir(parent) ? null : parent, home, dirs };
}
function isDir(p) {
  try { return fs.statSync(p).isDirectory(); } catch { return false; }
}

// A JSON answer. A 413 also closes the connection (the rest of the body is drained, never read); a 429 says
// when to try again.
function sendJson(res, status, body) {
  const headers = { ...SECURITY_HEADERS, "Content-Type": TYPES[".json"], "Cache-Control": "no-store" };
  if (status === 413) headers.Connection = "close";
  if (status === 429 && body?.retryAfter) headers["Retry-After"] = String(body.retryAfter);
  res.writeHead(status, headers);
  res.end(JSON.stringify(body));
}

// Whether an upgrade came straight from this machine (the server's own webview), not through the tunnel:
// cloudflared connects from loopback too, but it always adds Cf-* headers and keeps the public Host.
const LOOPBACK_ADDRS = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);
function directLoopback(req) {
  if (!LOOPBACK_ADDRS.has(req.socket?.remoteAddress)) return false;
  for (const k of Object.keys(req.headers)) if (k.startsWith("cf-") || k === "x-forwarded-for" || k === "forwarded") return false;
  const host = String(req.headers.host ?? "").replace(/:\d+$/, "").toLowerCase();
  return host === "127.0.0.1" || host === "localhost" || host === "[::1]";
}

const DIR_ERRORS = new Map([["ENOENT", "no such folder"], ["EACCES", "not allowed"], ["ENOTDIR", "not a folder"]]);

const SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "Content-Security-Policy": "base-uri 'none'; object-src 'none'; frame-ancestors 'none'",
};

const PREVIEW_TTL_MS = 30 * 60 * 1000;
const PREVIEW_MAX_SESSIONS = 32;
const PREVIEW_MAX_PER_PORT = 8;
// How long a preview subresource (a Sec-Fetch-Dest other than a document) may reuse the last port check.
// Navigations always check again.
export const PREVIEW_PORT_CACHE_MS = 3000;
export const UPDATE_CACHE_MS = 10 * 60 * 1000;
// The upstream response headers a preview passes on; any other (Clear-Site-Data, Access-Control-*, Refresh,
// Link, Strict-Transport-Security, Alt-Svc, Set-Cookie, ...) would act on omher's own origin.
const PREVIEW_PASS_RES_HEADERS = new Set([
  "content-type",
  "content-length",
  "content-language",
  "content-disposition",
  "content-encoding",
  "content-range",
  "accept-ranges",
  "etag",
  "last-modified",
  "expires",
  "date",
  "vary",
  "location",
  "content-security-policy",
]);
const PREVIEW_MAX_HTML_BYTES = 8 * 1024 * 1024;
const PREVIEW_METHODS = new Set(["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]);
const PREVIEW_PATH_RE = /^\/preview\/(\d{4,5})\/([A-Za-z0-9_-]{16,128})(\/.*)?$/;
const PREVIEW_STRIP_REQ_HEADERS = new Set([
  "cookie",
  "cf-access-jwt-assertion",
  "cf-access-authenticated-user-email",
  "authorization",
  "x-omher-token",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "host",
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
]);

function samePreviewToken(given, expected) {
  if (typeof given !== "string" || typeof expected !== "string" || !given || !expected) return false;
  const a = Buffer.from(given, "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

// Previews run sandboxed without allow-same-origin, so a preview document has an opaque origin and every
// subresource it loads is a cross-site request. Browsers send no SameSite=Lax or SameSite=Strict cookie on
// those, so the Cloudflare Access cookie (CF_Authorization) must be set with SameSite=None (Access application,
// Settings > Cookies > SameSite attribute: None), or the edge answers each preview asset with 403.
const PREVIEW_CSP_SANDBOX = "sandbox allow-scripts allow-forms allow-popups";

function rewritePreviewCsp(raw) {
  if (typeof raw !== "string" || !raw.trim()) return `frame-ancestors 'self'; ${PREVIEW_CSP_SANDBOX}`;
  const kept = raw
    .split(";")
    .map((d) => d.trim())
    .filter((d) => d && !/^(frame-ancestors|sandbox)\b/i.test(d));
  kept.push("frame-ancestors 'self'", PREVIEW_CSP_SANDBOX);
  return kept.join("; ");
}

function rewritePreviewLocation(raw, port, prefix) {
  if (typeof raw !== "string" || !raw) return raw;
  if (raw.startsWith("/") && !raw.startsWith("//")) return `${prefix}${raw}`;
  try {
    const u = new URL(raw);
    if ((u.hostname === "127.0.0.1" || u.hostname === "localhost" || u.hostname === "[::1]") && Number(u.port || (u.protocol === "https:" ? 443 : 80)) === port) {
      return `${prefix}${u.pathname}${u.search}${u.hash}`;
    }
  } catch { /* keep non-local redirect untouched */ }
  return raw;
}

function injectPreviewBase(html, prefix) {
  if (/<base\b/i.test(html)) return html;
  const baseTag = `<base href="${prefix}/">`;
  if (/<head\b[^>]*>/i.test(html)) return html.replace(/<head\b[^>]*>/i, (m) => `${m}${baseTag}`);
  return `${baseTag}${html}`;
}

// Root-relative URLs (`/@vite/client`, `/_next/...`) ignore <base> and would reach omher's own root, so they are
// moved under the preview's prefix: in HTML attributes, and in module import specifiers (inline scripts and
// JavaScript responses). Protocol-relative `//host` URLs and ones already under the prefix stay.
const underPrefix = (prefix) => (q, rest) => (`/${rest}`.startsWith(prefix + "/") ? `${q}/${rest}` : `${q}${prefix}/${rest}`);
function rewritePreviewImports(text, prefix) {
  const fix = underPrefix(prefix);
  return text.replace(/(\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)(["'])\/(?!\/)([^"'\n]*)/g, (_m, kw, q, rest) => kw + fix(q, rest));
}
function rewritePreviewHtml(html, prefix, nonce = "") {
  const fix = underPrefix(prefix);
  const attrs = html.replace(/(\s(?:src|href|action|formaction|poster|data)\s*=\s*)(["'])\/(?!\/)([^"']*)/gi, (_m, attr, q, rest) => attr + fix(q, rest));
  return rewritePreviewImports(injectPreviewBase(injectDesignBridge(attrs, prefix, nonce), prefix), prefix);
}

// Design Mode on a phone: the desktop shell's picker script (`src-tauri/src/preview.rs` DESIGN_MODE_BRIDGE_BODY)
// adapted to a sandboxed preview, served under the preview's own token prefix. The sandboxed preview has an opaque
// origin, so the script posts picks to this server's public origin and takes Design Mode on/off only over the
// MessageChannel port it hands the parent with `omher-design-ready`. While Design Mode is on, a tap or click is
// swallowed (pointer, mouse, touch and click events) before the page's own handlers see it.
export const DESIGN_BRIDGE_PATH = "/__omher_design_bridge.js";
const DESIGN_BRIDGE_MARKER = "data-omher-design-bridge";
export const DESIGN_MODE_BRIDGE_BODY = String.raw`(function(){if(window.__omherDesignBridge)return;window.__omherDesignBridge=true;var TARGET_ORIGIN=PARENT_ORIGIN||window.location.origin;var enabled=false,box=null,badge=null,hovered=null,touchStart=null;function cleanUrl(){try{var u=new URL(window.location.href);u.searchParams.delete("__omher_token");return u.toString();}catch(_){return "";}}function ensureOverlay(){if(!box){box=document.createElement("div");box.setAttribute("data-omher-design-overlay","1");box.style.cssText="position:fixed;pointer-events:none;z-index:2147483646;border:2px dashed #ec4899;background:rgba(236,72,153,0.08);border-radius:3px;box-sizing:border-box;display:none;transition:top 40ms ease,left 40ms ease,width 40ms ease,height 40ms ease;";document.documentElement.appendChild(box);}if(!badge){badge=document.createElement("div");badge.setAttribute("data-omher-design-overlay","1");badge.style.cssText="position:fixed;pointer-events:none;z-index:2147483647;background:#ec4899;color:#fff;font:600 11px/1.3 -apple-system,BlinkMacSystemFont,ui-monospace,monospace;padding:2px 6px;border-radius:4px;white-space:nowrap;max-width:320px;overflow:hidden;text-overflow:ellipsis;display:none;box-shadow:0 2px 8px rgba(0,0,0,0.28);";document.documentElement.appendChild(badge);}}function hideOverlay(){if(box)box.style.display="none";if(badge)badge.style.display="none";hovered=null;}function isOverlay(el){return !!(el&&el.closest&&el.closest("[data-omher-design-overlay]"));}function shortLabel(el){var s=el.tagName.toLowerCase();if(el.id)s+="#"+el.id;else if(el.classList&&el.classList.length){var cls=Array.prototype.slice.call(el.classList,0,2).join(".");if(cls)s+="."+cls;}return s;}function cssEsc(v){try{return CSS&&CSS.escape?CSS.escape(v):v.replace(/[^a-zA-Z0-9_-]/g,"\\$&");}catch(_){return v;}}function buildSelector(el){try{if(el.id)return "#"+cssEsc(el.id);var parts=[],cur=el,depth=0;while(cur&&cur.nodeType===1&&depth<4){var tag=cur.tagName.toLowerCase();if(cur.id){parts.unshift("#"+cssEsc(cur.id));break;}var part=tag;if(cur.classList&&cur.classList.length){var c=Array.prototype.slice.call(cur.classList,0,2).filter(function(x){return x&&x.length<40;}).map(cssEsc);if(c.length)part+="."+c.join(".");}var p=cur.parentElement;if(p){var sibs=Array.prototype.filter.call(p.children,function(ch){return ch.tagName===cur.tagName;});if(sibs.length>1)part+=":nth-of-type("+(sibs.indexOf(cur)+1)+")";}parts.unshift(part);if(tag==="body"||tag==="html")break;cur=p;depth++;}return parts.join(" > ");}catch(_){return el.tagName?el.tagName.toLowerCase():"";}}function extractSourceHint(el){try{var cur=el,steps=0;while(cur&&cur.nodeType===1&&steps<8){var attr=cur.getAttribute&&(cur.getAttribute("data-source")||cur.getAttribute("data-omher-source")||cur.getAttribute("data-component")||cur.getAttribute("data-testid"));if(attr)return attr;var keys=Object.keys(cur);for(var i=0;i<keys.length;i++){var k=keys[i];if(k.indexOf("__reactFiber$")===0||k.indexOf("__reactInternalInstance$")===0){var f=cur[k],hop=0;while(f&&hop<10){if(f._debugSource&&f._debugSource.fileName){var s=f._debugSource;return s.fileName+(s.lineNumber?":"+s.lineNumber:"")+(s.columnNumber?":"+s.columnNumber:"");}if(f.type&&typeof f.type==="function"){var n=f.type.displayName||f.type.name;if(n&&n.length>1)return "<"+n+">";}f=f.return;hop++;}}if(k==="__vueParentComponent"&&cur[k]&&cur[k].type){var vt=cur[k].type;if(vt.__file)return vt.__file;if(vt.name)return "<"+vt.name+">";}}cur=cur.parentElement;steps++;}}catch(_){}return "";}function collectStyles(el){var out={};try{var cs=window.getComputedStyle(el);var props=["display","position","color","backgroundColor","fontSize","fontWeight","fontFamily","padding","margin","borderRadius","gap","flexDirection","width","height"];for(var i=0;i<props.length;i++){var p=props[i],v=cs[p];if(v)out[p]=v;}}catch(_){}return out;}function updateOverlay(el){if(!enabled||!el||el.nodeType!==1||isOverlay(el)){hideOverlay();return;}ensureOverlay();hovered=el;var r=el.getBoundingClientRect();box.style.display="block";box.style.left=r.left+"px";box.style.top=r.top+"px";box.style.width=r.width+"px";box.style.height=r.height+"px";badge.textContent=shortLabel(el);badge.style.display="block";var bt=r.top-24;if(bt<4)bt=r.bottom+4;var bl=Math.max(4,Math.min(r.left,window.innerWidth-180));badge.style.left=bl+"px";badge.style.top=bt+"px";}function pickEl(el){if(!el||el.nodeType!==1||isOverlay(el))return;updateOverlay(el);var r=el.getBoundingClientRect();var text="";try{text=(el.innerText||el.textContent||"").trim().replace(/\s+/g," ").slice(0,200);}catch(_){}var classes=[];try{classes=Array.prototype.slice.call(el.classList||[],0,20);}catch(_){}var payload={tag:el.tagName.toLowerCase(),id:el.id||"",classes:classes,selector:buildSelector(el),text:text,styles:collectStyles(el),rect:{x:Math.round(r.left),y:Math.round(r.top),width:Math.round(r.width),height:Math.round(r.height)},sourceHint:extractSourceHint(el),url:cleanUrl()};try{window.parent.postMessage({type:"omher-design-pick",payload:payload},TARGET_ORIGIN);}catch(_){}}function onMove(e){if(!enabled)return;updateOverlay(e.target);}function onLeave(){if(!enabled)return;hideOverlay();}function onClick(e){if(!enabled)return;var el=e.target;if(!el||el.nodeType!==1||isOverlay(el))return;e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();pickEl(el);}function onTouchStart(e){if(!enabled||!e.touches||e.touches.length!==1)return;var t=e.touches[0];touchStart={x:t.clientX,y:t.clientY,el:e.target};e.stopPropagation();e.stopImmediatePropagation();updateOverlay(e.target);}function onTouchMove(e){if(!enabled||!touchStart||!e.touches||e.touches.length!==1)return;var t=e.touches[0];if(Math.hypot(t.clientX-touchStart.x,t.clientY-touchStart.y)>10)touchStart=null;}function onTouchEnd(e){if(!enabled||!touchStart)return;var ts=touchStart;touchStart=null;var t=e.changedTouches&&e.changedTouches[0];if(t&&Math.hypot(t.clientX-ts.x,t.clientY-ts.y)>10)return;var el=t&&document.elementFromPoint?document.elementFromPoint(t.clientX,t.clientY):ts.el;if(!el||el.nodeType!==1||isOverlay(el))return;e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();pickEl(el);}var SWALLOW=["pointerdown","pointerup","mousedown","mouseup","dblclick"];function swallow(e){if(!enabled||isOverlay(e.target))return;e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();}function setEnabled(next){enabled=!!next;touchStart=null;var on=enabled?"addEventListener":"removeEventListener";window[on]("mousemove",onMove,true);window[on]("mouseleave",onLeave,true);window[on]("click",onClick,true);window[on]("touchstart",onTouchStart,true);window[on]("touchmove",onTouchMove,true);window[on]("touchend",onTouchEnd,true);for(var i=0;i<SWALLOW.length;i++)window[on](SWALLOW[i],swallow,true);document.documentElement.style.cursor=enabled?"crosshair":"";if(!enabled)hideOverlay();}window.addEventListener("message",function(e){if(!e||e.source!==window.parent)return;if(PARENT_ORIGIN&&e.origin!==PARENT_ORIGIN)return;if(e.data&&e.data.type==="omher-design-mode"){setEnabled(!!e.data.enabled);}});try{var ch=typeof MessageChannel==="function"?new MessageChannel():null;if(ch)ch.port1.onmessage=function(e){if(e.data&&e.data.type==="omher-design-mode")setEnabled(!!e.data.enabled);};window.parent.postMessage({type:"omher-design-ready",url:cleanUrl()},TARGET_ORIGIN,ch?[ch.port2]:[]);}catch(_){}})();`;

export function designBridgeScript(parentOrigin) {
  return `var PARENT_ORIGIN=${JSON.stringify(parentOrigin || "")};${DESIGN_MODE_BRIDGE_BODY}`;
}

// The nonce of the upstream script-src (or script-src-elem), so a nonce-only policy still runs the picker.
function previewScriptNonce(csp) {
  const directive = String(csp || "").split(";").map((d) => d.trim()).find((d) => /^script-src(?:-elem)?\s/i.test(d)) || "";
  return /'nonce-([A-Za-z0-9+/_=-]+)'/.exec(directive)?.[1] || "";
}

// First in <head>, so its capture listeners run before the page's own while Design Mode is on.
function injectDesignBridge(html, prefix, nonce) {
  if (html.includes(DESIGN_BRIDGE_MARKER)) return html;
  const tag = `<script ${DESIGN_BRIDGE_MARKER}="1"${nonce ? ` nonce="${nonce}"` : ""} src="${prefix}${DESIGN_BRIDGE_PATH}"></script>`;
  if (/<head\b[^>]*>/i.test(html)) return html.replace(/<head\b[^>]*>/i, (m) => `${m}${tag}`);
  return `${tag}${html}`;
}

/**
 * Starts the server. `origin` is the public address phones open (https://…); the page's relay and
 * bridge URLs are built from it. `bridgeOf()` returns the real bridge URL (ws://127.0.0.1:…/?token=…);
 * by default it asks the server's app for `bridge_url` through the relay.
 * `access`, when given, is a Cloudflare Access verifier (access.mjs): every request but the host's own
 * relay socket must then carry a valid `Cf-Access-Jwt-Assertion`, so the phone token cannot be fetched
 * from this port by anything that did not come through Access.
 */
export async function startServer({ port = 0, dist, origin, phoneToken, hostToken, bridgeOf, allowedPortsOf = null, access = null, updateFeed = null, appVersion = defaultAppVersion(), stateDir = null, pushOpts = null, watchPush = false, authLimit = {}, log = () => {} }) {
  const root = path.resolve(dist);
  const realRoot = fs.realpathSync(root);
  const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
  // A deploy is any change to what a phone runs: the page, the scripts put at its top, or the worker. The
  // relay names this build to open pages and /sw.js carries it, so both see every such deploy as one. The
  // scripts are read once, here, and served from these bytes, so what a page runs is what its build id names.
  const scripts = {
    wire: fs.readFileSync(path.join(HERE, "wire.js"), "utf8"),
    phone: fs.readFileSync(path.join(HERE, "phone.js"), "utf8"),
    sw: fs.readFileSync(path.join(PWA, "sw.js"), "utf8"),
  };
  const built = crypto.createHash("sha256").update(indexHtml);
  for (const text of [scripts.wire, scripts.phone, scripts.sw]) built.update("\0" + text);
  const buildId = built.digest("hex").slice(0, 12);
  const wsOrigin = origin.replace(/^http/, "ws");
  const relayUrl = `${wsOrigin}/relay`;
  const bridgeUrl = `${wsOrigin}/bridge`;
  const validFeed = allowedFeedUrl(updateFeed);
  let updateCache = null; // { at, promise }
  const cachedUpdate = () => {
    if (updateCache && Date.now() - updateCache.at < UPDATE_CACHE_MS) return updateCache.promise;
    updateCache = { at: Date.now(), promise: checkUpdateFeed(validFeed, appVersion) };
    return updateCache.promise;
  };
  const trustCf = Boolean(access);
  const limiter = createAuthLimiter(authLimit);
  const relay = createRelay({ phoneToken, hostToken, origins: [origin], buildId, trustCfHeader: trustCf, log, limiter });
  const findBridge = bridgeOf ?? (() => relay.invokeAsServer("bridge_url"));
  const effectiveStateDir = stateDir || process.env.OMHER_STATE_DIR || path.join(os.homedir(), ".omher", "remote");
  const push = createPushService({ stateDir: effectiveStateDir, log, ...(pushOpts || {}) });
  const pushWatcher = watchPush ? startPushWatcher({ push, findBridge, relay, log }) : null;
  const sockets = new Set();
  // A phone or tab owns its session and its streams independently of other viewers of the same port.
  const previewSessions = new Map();
  const revokePreview = (port, token) => {
    const tokens = previewSessions.get(port);
    const session = tokens?.get(token);
    if (!session) return;
    tokens.delete(token);
    if (!tokens.size) previewSessions.delete(port);
    clearTimeout(session.timer);
    for (const stream of session.streams) stream.destroy();
    session.streams.clear();
  };
  const stopPortPreviews = (port) => {
    for (const token of previewSessions.get(port)?.keys() ?? []) revokePreview(port, token);
  };
  const prunePreviewSessions = () => {
    const now = Date.now();
    for (const [port, tokens] of previewSessions) {
      for (const [token, session] of tokens) if (session.expires <= now) revokePreview(port, token);
    }
  };
  const previewCount = () => { let n = 0; for (const tokens of previewSessions.values()) n += tokens.size; return n; };
  const addPreviewSession = (p) => {
    prunePreviewSessions();
    const held = previewSessions.get(p);
    if (held && held.size >= PREVIEW_MAX_PER_PORT) revokePreview(p, held.keys().next().value);
    while (previewCount() >= PREVIEW_MAX_SESSIONS) {
      const [oldPort, oldTokens] = previewSessions.entries().next().value;
      revokePreview(oldPort, oldTokens.keys().next().value);
    }
    if (!previewSessions.has(p)) previewSessions.set(p, new Map());
    const token = crypto.randomBytes(24).toString("base64url");
    const timer = setTimeout(() => revokePreview(p, token), PREVIEW_TTL_MS).unref();
    previewSessions.get(p).set(token, { expires: Date.now() + PREVIEW_TTL_MS, timer, streams: new Set() });
    return token;
  };
  const trackPreview = ({ port, token }, stream) => {
    const session = previewSessions.get(port)?.get(token);
    if (!session || stream.destroyed) return false;
    session.streams.add(stream);
    stream.once("close", () => session.streams.delete(stream));
    return true;
  };
  const findPreviewToken = (p, given) => {
    let found = null;
    for (const t of previewSessions.get(p)?.keys() ?? []) if (samePreviewToken(given, t)) found = t;
    return found;
  };
  const validPreviewPort = (p) => Number.isInteger(p) && p >= 1024 && p <= 65535;
  const getForbiddenPreviewPorts = async () => {
    const forbidden = new Set();
    const ownPort = server.address()?.port;
    if (Number.isInteger(ownPort) && ownPort > 0) forbidden.add(ownPort);
    try {
      const raw = await findBridge();
      if (typeof raw === "string" && raw) {
        const bp = Number(new URL(raw).port);
        if (Number.isInteger(bp) && bp > 0) forbidden.add(bp);
      }
    } catch { /* bridge unavailable: own server port still protected */ }
    return forbidden;
  };
  const getAllowedPreviewPorts = async () => {
    const out = new Set();
    if (typeof allowedPortsOf === "function") {
      const got = await allowedPortsOf();
      if (got && typeof got[Symbol.iterator] === "function") {
        for (const item of got) {
          const p = typeof item === "number" ? item : Number(item?.port);
          if (validPreviewPort(p)) out.add(p);
        }
      }
      return out;
    }
    try {
      const listed = await relay.invokeAsServer("remote_sessions", {}, SESSIONS_WAIT_MS);
      const ptys = Array.isArray(listed) ? listed.map((s) => s?.id).filter((id) => Number.isInteger(id)) : [];
      if (!ptys.length) return out;
      const rows = await relay.invokeAsServer("term_ports", { ptys }, SESSIONS_WAIT_MS);
      if (Array.isArray(rows)) {
        for (const row of rows) {
          for (const entry of Array.isArray(row?.ports) ? row.ports : []) {
            const p = Number(entry?.port);
            if (validPreviewPort(p)) out.add(p);
          }
        }
      }
    } catch { /* no host or term_ports failed -> fail closed */ }
    return out;
  };
  // The two port sets cost relay round-trips, so a preview's subresources reuse the last answer for
  // PREVIEW_PORT_CACHE_MS; a navigation or a new session always asks again.
  let portSets = null; // { at, promise }
  const previewPortSets = (fresh) => {
    if (!fresh && portSets && Date.now() - portSets.at < PREVIEW_PORT_CACHE_MS) return portSets.promise;
    const promise = Promise.all([getForbiddenPreviewPorts(), getAllowedPreviewPorts()])
      .then(([forbidden, allowed]) => ({ forbidden, allowed }), () => ({ forbidden: new Set(), allowed: new Set() }));
    portSets = { at: Date.now(), promise };
    return promise;
  };
  const isPreviewPortAllowed = async (p, { fresh = true } = {}) => {
    if (!validPreviewPort(p)) return false;
    // A relay link (another server's bridge at the end of an ssh forward) is never a preview.
    if (relay.linkPorts().includes(p)) return false;
    const { forbidden, allowed } = await previewPortSets(fresh);
    if (forbidden.has(p)) return false;
    return allowed.has(p);
  };
  // A document load checks the port again; a subresource or the HMR socket may use the cached answer.
  const previewFresh = (req) => {
    const dest = req.headers["sec-fetch-dest"];
    return typeof dest !== "string" || ["document", "iframe", "frame", "embed", "object"].includes(dest);
  };
  const verifyPreviewRoute = async (pathname, { fresh = true } = {}) => {
    const m = PREVIEW_PATH_RE.exec(pathname);
    if (!m) return null;
    const p = Number(m[1]);
    const rest = m[3] || "";
    prunePreviewSessions();
    const token = findPreviewToken(p, m[2]);
    if (!token) return { ok: false, status: 403, reason: "invalid_token" };
    if (!(await isPreviewPortAllowed(p, { fresh }))) return { ok: false, status: 403, reason: "port_not_allowed" };
    // Port discovery can finish after close, expiry or eviction. A stale check cannot recreate a session.
    const session = previewSessions.get(p)?.get(token);
    if (!session || session.expires <= Date.now()) return { ok: false, status: 403, reason: "expired" };
    session.expires = Date.now() + PREVIEW_TTL_MS;
    session.timer.refresh();
    return { ok: true, port: p, token, rest, prefix: `/preview/${p}/${token}` };
  };
  const MAX_PUSH_BODY_BYTES = 64 * 1024;
  const readJsonBody = (req) => new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    let over = false;
    req.on("data", (chunk) => {
      size += chunk.length;
      if (over) {
        // Drained, not kept, so the 413 reaches a client still sending; one sending far more is cut off.
        if (size > MAX_PUSH_BODY_BYTES * 64) req.destroy();
        return;
      }
      if (size > MAX_PUSH_BODY_BYTES) {
        over = true;
        chunks.length = 0;
        reject(Object.assign(new Error("body too large"), { status: 413 }));
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (over) return;
      if (!chunks.length) { resolve({}); return; }
      try {
        const parsed = JSON.parse(Buffer.concat(chunks, size).toString("utf8"));
        if (!isPlainObject(parsed)) { reject(Object.assign(new Error("need JSON object"), { status: 400 })); return; }
        resolve(parsed);
      } catch {
        reject(Object.assign(new Error("invalid JSON"), { status: 400 }));
      }
    });
    req.on("error", () => reject(Object.assign(new Error("read failed"), { status: 400 })));
  });
  // Whether the request came through Access; true when no verifier is set.
  const admitted = async (req, connection) => {
    if (!access) return true;
    try {
      const claims = await access.verify(req.headers["cf-access-jwt-assertion"]);
      if (connection) {
        connection.expires = claims.exp * 1000;
        if (!Number.isFinite(connection.expires) || connection.expires <= Date.now()) return false;
        // Never forward the assertion or an account identifier to the webview. Service
        // tokens have an empty subject. With neither identifier require the same token.
        const identity = typeof claims.sub === "string" && claims.sub ? ["user", claims.sub] :
          typeof claims.common_name === "string" && claims.common_name ? ["service", claims.common_name] :
            ["assertion", req.headers["cf-access-jwt-assertion"]];
        connection.chatOwner = crypto.createHmac("sha256", hostToken)
          .update("omher/private-chat/v1\0").update(JSON.stringify([claims.iss, ...identity])).digest("hex");
        // Domain-separated opaque noncredential scope for browser draft continuity on this
        // server and verified user only. Never derived from or equal to private chatOwner.
        connection.draftScope = crypto.createHmac("sha256", hostToken)
          .update("omher/draft-scope/v1\0").update(JSON.stringify([origin, claims.iss, ...identity])).digest("hex");
      }
      return true;
    }
    catch {
      // Preview URLs contain a session identifier in the path. Verifier
      // errors may also include request material, so log only the channel.
      log("refused", connection ? "Access upgrade" : "Access HTTP");
      return false;
    }
  };

  const server = http.createServer(async (req, res) => {
    const reqUrl = parseReqUrl(req.url);
    if (!reqUrl) { res.writeHead(400, { ...SECURITY_HEADERS, "Content-Type": "text/plain" }); res.end("bad request\n"); return; }
    if (!(await admitted(req))) { res.writeHead(403, { ...SECURITY_HEADERS, "Content-Type": "text/plain" }); res.end("forbidden\n"); return; }
    const urlPath = reqUrl.pathname;
    const json = (status, body) => sendJson(res, status, body);
    // Every route that checks a secret: a client that failed too often waits, whatever it sends now.
    const who = clientKey(req, trustCf);
    if (urlPath.startsWith("/api/") || urlPath.startsWith("/preview/")) {
      const wait = limiter.retryAfter(who);
      if (wait) { json(429, { error: "too_many_failures", retryAfter: wait }); return; }
    }
    if (urlPath.startsWith("/api/push/")) {
      const originOk = req.headers.origin === undefined || req.headers.origin === origin;
      if (!originOk) { json(401, { error: "unauthorized" }); return; }
      if (urlPath === "/api/push/answer") {
        if (req.method !== "POST") { res.writeHead(405, SECURITY_HEADERS); res.end(); return; }
        let body;
        try { body = await readJsonBody(req); } catch (e) { json(e.status || 400, { error: e.message }); return; }
        const r = await push.answerPrompt({
          promptKey: body.promptKey,
          action: body.action,
          actionToken: body.actionToken,
        });
        if (r.status === 401) limiter.fail(who);
        json(r.status, r);
        return;
      }
      if (!sameToken(req.headers["x-omher-token"], phoneToken)) { limiter.fail(who); json(401, { error: "unauthorized" }); return; }
      if (req.method === "GET" && urlPath === "/api/push/vapid") {
        const h = push.getHealth();
        if (!h.vapidOk) { json(503, { error: "vapid_corrupt", message: h.vapidError }); return; }
        json(200, { publicKey: h.publicKey });
        return;
      }
      if (req.method === "GET" && urlPath === "/api/push/health") {
        json(200, { health: push.getHealth(), prefs: push.getPrefs() });
        return;
      }
      if (req.method === "GET" && urlPath === "/api/push/prefs") {
        json(200, push.getPrefs());
        return;
      }
      if (req.method === "POST") {
        let body;
        try { body = await readJsonBody(req); } catch (e) { json(e.status || 400, { error: e.message }); return; }
        if (urlPath === "/api/push/registered") {
          json(200, { ok: true, ...push.deviceStatus(body) });
          return;
        }
        if (urlPath === "/api/push/subscribe" || urlPath === "/api/push/details") {
          try {
            const r = urlPath === "/api/push/details" ? push.setDeviceDetails(body) : push.subscribe(body);
            json(r.status, r);
          } catch {
            json(500, { error: "storage_error" });
          }
          return;
        }
        if (urlPath === "/api/push/unsubscribe") {
          try {
            const r = push.unsubscribe(body.endpoint, { retire: body.retire !== false });
            json(r.status, r);
          } catch {
            json(500, { error: "storage_error" });
          }
          return;
        }
        if (urlPath === "/api/push/focus") {
          json(200, push.updateFocus(body));
          return;
        }
        if (urlPath === "/api/push/prefs") {
          try { json(200, push.setPrefs(body)); }
          catch (e) {
            if (e?.message === "prefs_changed") json(409, { error: "prefs_changed" });
            else if (e?.code || e?.message === "state_unavailable") json(503, { error: "storage_error" });
            else json(400, { error: "invalid_prefs" });
          }
          return;
        }
        if (urlPath === "/api/push/test") {
          const r = await push.sendTestPush();
          const ok = r.delivered > 0;
          json(ok ? 200 : 502, { ok, delivered: r.delivered, result: r, health: push.getHealth(), ...(ok ? {} : { error: "no_delivery" }) });
          return;
        }
      }
      res.writeHead(405, SECURITY_HEADERS);
      res.end();
      return;
    }
    if (urlPath === "/api/preview/session" || urlPath === "/api/preview/stop") {
      const originOk = req.headers.origin === undefined || req.headers.origin === origin;
      if (!originOk) { json(401, { error: "unauthorized" }); return; }
      if (!sameToken(req.headers["x-omher-token"], phoneToken)) { limiter.fail(who); json(401, { error: "unauthorized" }); return; }
      if (urlPath === "/api/preview/session" && req.method === "POST") {
        let body;
        try { body = await readJsonBody(req); } catch (e) { json(e.status || 400, { error: e.message }); return; }
        const targetPort = Number(body.port);
        if (!validPreviewPort(targetPort)) { json(400, { error: "invalid_port" }); return; }
        if (!(await isPreviewPortAllowed(targetPort))) { json(403, { error: "port_not_allowed" }); return; }
        if (res.destroyed) return;
        const token = addPreviewSession(targetPort);
        json(200, { url: `/preview/${targetPort}/${token}/`, port: targetPort, token, sandbox: true });
        return;
      }
      if ((urlPath === "/api/preview/session" && req.method === "DELETE") || (urlPath === "/api/preview/stop" && req.method === "POST")) {
        let body = {};
        try { body = await readJsonBody(req); } catch (e) { json(e.status || 400, { error: e.message }); return; }
        const targetPort = body.port !== undefined ? Number(body.port) : Number(reqUrl.searchParams.get("port"));
        if (!validPreviewPort(targetPort)) { json(400, { error: "invalid_port" }); return; }
        // A viewer names the tokens it holds and ends only those; with none named, the port's every preview ends.
        const named = typeof body.token === "string" ? [body.token] : Array.isArray(body.tokens) ? body.tokens.slice(0, PREVIEW_MAX_PER_PORT) : null;
        if (named) {
          for (const t of named) {
            const found = findPreviewToken(targetPort, t);
            if (found) revokePreview(targetPort, found);
          }
        } else {
          stopPortPreviews(targetPort);
        }
        json(200, { ok: true });
        return;
      }
      res.writeHead(405, SECURITY_HEADERS);
      res.end();
      return;
    }
    if (urlPath.startsWith("/preview/")) {
      if (!PREVIEW_METHODS.has(req.method)) { res.writeHead(405, SECURITY_HEADERS); res.end(); return; }
      const checked = await verifyPreviewRoute(urlPath, { fresh: previewFresh(req) });
      if (!checked?.ok || !trackPreview(checked, res)) {
        if (checked?.reason === "invalid_token") limiter.fail(who);
        res.writeHead(checked?.status || 403, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
        res.end("forbidden\n");
        return;
      }
      if (!checked.rest) {
        res.writeHead(302, {
          "Location": `${checked.prefix}/${reqUrl.search}`,
          "X-Content-Type-Options": "nosniff",
          "Referrer-Policy": "no-referrer",
          "Content-Security-Policy": `frame-ancestors 'self'; ${PREVIEW_CSP_SANDBOX}`,
          "Cache-Control": "no-store",
        });
        res.end();
        return;
      }
      if (checked.rest === DESIGN_BRIDGE_PATH && (req.method === "GET" || req.method === "HEAD")) {
        const js = designBridgeScript(origin);
        res.writeHead(200, {
          "Content-Type": "text/javascript; charset=utf-8",
          "Content-Length": String(Buffer.byteLength(js)),
          "X-Content-Type-Options": "nosniff",
          "Referrer-Policy": "no-referrer",
          "Cache-Control": "no-store",
        });
        res.end(req.method === "HEAD" ? undefined : js);
        return;
      }
      const cleanHeaders = {};
      for (const [k, v] of Object.entries(req.headers)) {
        if (v === undefined) continue;
        const low = k.toLowerCase();
        if (PREVIEW_STRIP_REQ_HEADERS.has(low) || low.startsWith("cf-") || low.startsWith("x-omher-")) continue;
        cleanHeaders[low] = v;
      }
      cleanHeaders.host = `127.0.0.1:${checked.port}`;
      cleanHeaders["accept-encoding"] = "identity";
      const upPath = `${checked.rest}${reqUrl.search}`;
      const upReq = http.request(
        { hostname: "127.0.0.1", port: checked.port, method: req.method, path: upPath, headers: cleanHeaders },
        (upRes) => {
          const outHeaders = {};
          let rawCsp = "";
          for (const [k, v] of Object.entries(upRes.headers)) {
            if (v === undefined) continue;
            const low = k.toLowerCase();
            if (low === "set-cookie" || !PREVIEW_PASS_RES_HEADERS.has(low)) continue;
            if (low === "content-security-policy") {
              rawCsp = Array.isArray(v) ? v.join("; ") : String(v);
              continue;
            }
            if (low === "location") {
              outHeaders.location = rewritePreviewLocation(Array.isArray(v) ? v[0] : String(v), checked.port, checked.prefix);
              continue;
            }
            outHeaders[low] = v;
          }
          outHeaders["x-content-type-options"] = "nosniff";
          outHeaders["referrer-policy"] = "no-referrer";
          outHeaders["cache-control"] = "no-store";
          outHeaders["content-security-policy"] = rewritePreviewCsp(rawCsp);
          const ct = String(outHeaders["content-type"] || "");
          const isHtml = /^text\/html\b/i.test(ct);
          const isJs = /^(?:text|application)\/(?:javascript|ecmascript)\b/i.test(ct);
          if (!((isHtml || isJs) && !outHeaders["content-encoding"] && req.method !== "HEAD")) {
            res.writeHead(upRes.statusCode || 502, outHeaders);
            if (req.method === "HEAD") { res.end(); upRes.resume(); }
            else upRes.pipe(res);
            return;
          }
          const chunks = [];
          let total = 0;
          let overflow = false;
          let finished = false;
          const failPreview = () => {
            if (finished || overflow) return;
            finished = true;
            if (!res.headersSent) {
              res.writeHead(502, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
              res.end("bad gateway\n");
            } else {
              res.destroy();
            }
          };
          upRes.on("data", (chunk) => {
            total += chunk.length;
            if (total > PREVIEW_MAX_HTML_BYTES) {
              overflow = true;
              upRes.destroy();
              if (!res.headersSent) {
                res.writeHead(502, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
                res.end("preview response too large\n");
              }
              return;
            }
            chunks.push(chunk);
          });
          upRes.on("end", () => {
            if (overflow || finished || res.headersSent) return;
            finished = true;
            const text = Buffer.concat(chunks, total).toString("utf8");
            const buf = Buffer.from(isHtml ? rewritePreviewHtml(text, checked.prefix, previewScriptNonce(rawCsp)) : rewritePreviewImports(text, checked.prefix), "utf8");
            delete outHeaders["content-length"];
            outHeaders["content-length"] = String(buf.length);
            res.writeHead(upRes.statusCode || 200, outHeaders);
            res.end(buf);
          });
          upRes.on("aborted", failPreview);
          upRes.on("close", () => { if (!upRes.complete) failPreview(); });
          upRes.on("error", failPreview);
        },
      );
      upReq.setTimeout(15_000, () => upReq.destroy(new Error("upstream timeout")));
      upReq.on("error", () => {
        if (!res.headersSent) {
          res.writeHead(502, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
          res.end("bad gateway\n");
        } else {
          res.destroy();
        }
      });
      res.on("close", () => { if (!upReq.destroyed) upReq.destroy(); });
      if (req.method === "GET" || req.method === "HEAD") upReq.end();
      else req.pipe(upReq);
      return;
    }
    if (req.method !== "GET" && req.method !== "HEAD") { res.writeHead(405, SECURITY_HEADERS); res.end(); return; }
    if (urlPath === "/api/dirs" || urlPath === "/api/update") {
      // The phone token in a header (so it stays out of access logs). A browser sends no Origin on a
      // same-origin GET; one that sends one must be this origin. A page elsewhere cannot add the header
      // at all: it needs a CORS preflight, which this server never grants.
      const originOk = req.headers.origin === undefined || req.headers.origin === origin;
      if (!originOk) { json(401, { error: "unauthorized" }); return; }
      if (!sameToken(req.headers["x-omher-token"], phoneToken)) { limiter.fail(who); json(401, { error: "unauthorized" }); return; }
      if (urlPath === "/api/update") {
        const update = await cachedUpdate();
        if (update === undefined) json(502, { error: "feed-unavailable" });
        else json(200, { update });
        return;
      }
      try { json(200, listDirs(reqUrl.searchParams.get("path") ?? "", { hidden: reqUrl.searchParams.get("hidden") === "1" })); }
      catch (e) { json(400, { error: DIR_ERRORS.get(e.code) ?? String(e.message) }); }
      return;
    }
    const file = INSTALL_FILES.has(urlPath) ? fileUnder(PWA, "/" + INSTALL_FILES.get(urlPath))
      : urlPath === "/" || urlPath === "/index.html" ? null : fileUnder(root, urlPath, realRoot);
    if (file) {
      const ext = path.extname(file);
      const type = TYPES[ext] ?? "application/octet-stream";
      const asset = urlPath.startsWith("/assets/");
      let cacheControl = "no-cache";
      if (asset) cacheControl = "public, max-age=31536000, immutable";
      else if (urlPath === "/sw.js" || urlPath === "/manifest.webmanifest") cacheControl = "private, no-store, no-cache, max-age=0, must-revalidate";
      const headers = { ...SECURITY_HEADERS, "Content-Type": type, "Cache-Control": cacheControl };
      // Check the resolved file too: encoded separators can change the directory.
      if (asset && (ext === ".js" || ext === ".css") && file.startsWith(path.join(realRoot, "assets") + path.sep)) {
        headers.Vary = "Accept-Encoding";
        const encoding = assetEncoding(req.headers["accept-encoding"]);
        if (!encoding) {
          res.writeHead(406, { ...SECURITY_HEADERS, Vary: headers.Vary, "Cache-Control": "no-store" });
          res.end();
          return;
        }
        if (encoding === "gzip") headers["Content-Encoding"] = encoding;
      }
      if (req.method === "HEAD") {
        res.writeHead(200, headers);
        res.end();
      } else if (urlPath === "/sw.js") {
        res.writeHead(200, headers);
        res.end(`/* build:${buildId} */\n${scripts.sw}`);
      } else {
        const stream = fs.createReadStream(file);
        res.on("close", () => stream.destroy());
        stream.on("open", () => {
          if (res.destroyed) return stream.destroy();
          res.writeHead(200, headers);
          if (headers["Content-Encoding"] === "gzip") {
            pipeline(stream, createGzip({ level: 1 }), res, (error) => {
              if (error) res.destroy();
            });
          } else stream.pipe(res);
        });
        stream.on("error", () => {
          if (!res.headersSent) {
            res.writeHead(404, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
            res.end("not found\n");
          } else {
            res.destroy();
          }
        });
      }
      return;
    }
    // A file the page asks for that this build does not have (an asset of another deploy, a typo): a
    // plain 404, so the browser says what is missing, and no page made for it (nor the host asked).
    // omher's own routes have no extension and are not under /assets/.
    if (urlPath !== "/index.html" && (urlPath.startsWith("/assets/") || path.posix.extname(urlPath) !== "")) {
      res.writeHead(404, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
      res.end(req.method === "HEAD" ? undefined : "not found\n");
      return;
    }
    // Every other path is the page: omher routes on the client. It carries the terminals the server
    // runs now; none when the host is away or slow to say.
    let sessions = [];
    if (req.method !== "HEAD") {
      try {
        const listed = await relay.invokeAsServer("remote_sessions", {}, SESSIONS_WAIT_MS);
        if (Array.isArray(listed)) sessions = listed;
      } catch { /* no host, or no answer in time */ }
    }
    if (res.destroyed || res.writableEnded) return;
    const scriptNonce = crypto.randomBytes(16).toString("base64");
    const pageHeaders = {
      ...SECURITY_HEADERS,
      "Content-Security-Policy": `base-uri 'none'; object-src 'none'; frame-ancestors 'none'; script-src 'self' 'nonce-${scriptNonce}'`,
      "Content-Type": TYPES[".html"],
      "Cache-Control": "private, no-store, no-cache, max-age=0, must-revalidate",
    };
    res.writeHead(200, pageHeaders);
    res.end(req.method === "HEAD" ? undefined : phonePage(indexHtml, scripts, relayUrl, bridgeUrl, phoneToken, sessions, Boolean(validFeed), buildId, scriptNonce));
  });
  server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });

  // The page's bridge socket: checked like a phone, then joined byte for byte to the real bridge with
  // only the request line changed to the bridge's path and token.
  const refuse = (sock, status) => sock.end(`HTTP/1.1 ${status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);

  server.on("upgrade", async (req, sock, head) => {
    sock.on("error", () => {});
    if (!socketLive(sock)) { sock.destroy(); return; }
    const u = parseReqUrl(req.url);
    if (!u) { refuse(sock, "400 Bad Request"); return; }
    const who = clientKey(req, trustCf);
    const wait = limiter.retryAfter(who);
    if (wait) { sock.end(tooMany(wait)); return; }
    // The server's own webview joins as host straight from loopback, not through Access. Anything through the
    // tunnel (cloudflared is on loopback too, but marks each request) must pass Access too, then the host token.
    const connection = {};
    const isHost = u.pathname === "/relay" && u.searchParams.get("role") === "host";
    if (isHost) {
      if (!directLoopback(req) && !(access && (await admitted(req, connection)))) { limiter.fail(who); refuse(sock, "403 Forbidden"); return; }
    } else if (!(await admitted(req, connection))) { refuse(sock, "403 Forbidden"); return; }
    if (!socketLive(sock)) { sock.destroy(); return; }
    if (connection.expires !== undefined) {
      // Upgrades outlive the HTTP exchange. End the tunnel and its upstream at
      // expiration even when the browser is suspended or no traffic is flowing.
      let timer;
      const expire = () => {
        const remaining = connection.expires - Date.now();
        if (remaining <= 0) { sock.destroy(); return; }
        timer = setTimeout(expire, Math.min(remaining, 2_147_483_647));
        timer.unref();
      };
      sock.once("close", () => clearTimeout(timer));
      expire();
      if (!socketLive(sock)) return;
    }
    if (u.pathname === "/relay") { relay.handleUpgrade(req, sock, connection.chatOwner); return; }
    if (u.pathname === "/bridge") { carryBridge(req, sock, head, u, connection); return; }
    if (u.pathname.startsWith("/preview/")) { carryPreview(req, sock, head, u); return; }
    refuse(sock, "404 Not Found");
  });

  async function carryPreview(req, sock, head, u) {
    const reqOrigin = req.headers.origin;
    const originOk = reqOrigin === undefined || reqOrigin === origin || reqOrigin === "null";
    if (!originOk) { refuse(sock, "403 Forbidden"); return; }
    const upgradeOk = typeof req.headers.upgrade === "string" && req.headers.upgrade.toLowerCase() === "websocket";
    const wsKey = typeof req.headers["sec-websocket-key"] === "string" ? req.headers["sec-websocket-key"].trim() : "";
    if (!upgradeOk || !wsKey) { refuse(sock, "400 Bad Request"); return; }
    const checked = await verifyPreviewRoute(u.pathname, { fresh: previewFresh(req) });
    if (!socketLive(sock)) { sock.destroy(); return; }
    if (!checked?.ok || !trackPreview(checked, sock)) {
      if (checked?.reason === "invalid_token") limiter.fail(clientKey(req, trustCf));
      refuse(sock, "403 Forbidden");
      return;
    }
    const upPath = `${checked.rest || "/"}${u.search}`;
    const upstream = net.connect(checked.port, "127.0.0.1");
    let upgraded = false;
    let respBuf = Buffer.alloc(0);
    const WS_HANDSHAKE_MAX = 16 * 1024;
    const handshakeTimer = setTimeout(() => {
      if (!upgraded) {
        upstream.destroy();
        if (socketLive(sock)) refuse(sock, "504 Gateway Timeout");
      }
    }, 5_000);
    const clearHandshakeTimer = () => clearTimeout(handshakeTimer);
    upstream.on("error", () => {
      clearHandshakeTimer();
      if (!upgraded && socketLive(sock)) refuse(sock, "502 Bad Gateway");
      else sock.destroy();
    });
    sock.on("close", () => { clearHandshakeTimer(); upstream.destroy(); });
    upstream.on("close", () => {
      clearHandshakeTimer();
      if (!upgraded && socketLive(sock)) refuse(sock, "502 Bad Gateway");
      else sock.destroy();
    });
    upstream.on("connect", () => {
      if (!socketLive(sock)) { clearHandshakeTimer(); upstream.destroy(); return; }
      const lines = [`GET ${upPath} HTTP/1.1`, `Host: 127.0.0.1:${checked.port}`, `Origin: http://127.0.0.1:${checked.port}`];
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        const name = req.rawHeaders[i];
        const val = req.rawHeaders[i + 1];
        if (!/^(connection|upgrade|sec-websocket-key|sec-websocket-version|sec-websocket-protocol|sec-websocket-extensions)$/i.test(name)) continue;
        if (/[\r\n]/.test(name) || /[\r\n]/.test(val)) continue;
        lines.push(`${name}: ${val}`);
      }
      upstream.write(lines.join("\r\n") + "\r\n\r\n");
      if (head?.length) upstream.write(head);
    });
    const onHandshakeData = (chunk) => {
      if (upgraded) return;
      respBuf = Buffer.concat([respBuf, chunk]);
      const sep = respBuf.indexOf("\r\n\r\n");
      if (sep === -1) {
        if (respBuf.length > WS_HANDSHAKE_MAX) {
          clearHandshakeTimer();
          upstream.destroy();
          if (socketLive(sock)) refuse(sock, "502 Bad Gateway");
        }
        return;
      }
      clearHandshakeTimer();
      upstream.off("data", onHandshakeData);
      const headerText = respBuf.subarray(0, sep).toString("latin1");
      const remainder = respBuf.subarray(sep + 4);
      const rawLines = headerText.split("\r\n");
      const statusLine = rawLines[0] || "";
      if (!/^HTTP\/1\.1 101(?: [^\r\n]*)?$/.test(statusLine)) {
        upstream.destroy();
        if (socketLive(sock)) refuse(sock, "502 Bad Gateway");
        return;
      }
      const safeLines = [statusLine];
      for (let i = 1; i < rawLines.length; i++) {
        const line = rawLines[i];
        if (!line) continue;
        // Reject bare CR/LF header smuggling, obs-fold continuations, or malformed header lines outright
        if (/[\r\n]/.test(line) || !/^[!#$%&'*+\-.^_`|~0-9A-Za-z]+:\s*[^\r\n]*$/.test(line)) {
          upstream.destroy();
          if (socketLive(sock)) refuse(sock, "502 Bad Gateway");
          return;
        }
        // Strip Set-Cookie & security-sensitive headers so sandboxed preview WS never poisons omher's origin cookies
        if (/^(set-cookie|set-cookie2|access-control-|x-frame-options|content-security-policy)\s*:/i.test(line)) continue;
        safeLines.push(line);
      }
      upgraded = true;
      if (!socketLive(sock)) { upstream.destroy(); return; }
      sock.write(safeLines.join("\r\n") + "\r\n\r\n");
      if (remainder.length) sock.write(remainder);
      sock.pipe(upstream);
      upstream.pipe(sock);
    };
    upstream.on("data", onHandshakeData);
  }

  // With `link=<port>` it joins a link the server's app made with remote_check (another server's
  // bridge at the end of an ssh forward) instead, and only such a link.
  async function carryBridge(req, sock, head, u, connection = null) {
    const { token, offered } = upgradeToken(req, u);
    const tokenOk = sameToken(token, phoneToken);
    if (!tokenOk) limiter.fail(clientKey(req, trustCf));
    if (!tokenOk || req.headers.origin !== origin) { refuse(sock, "401 Unauthorized"); return; }
    const upgradeOk = typeof req.headers.upgrade === "string" && req.headers.upgrade.toLowerCase() === "websocket";
    const wsKey = typeof req.headers["sec-websocket-key"] === "string" ? req.headers["sec-websocket-key"].trim() : "";
    if (!upgradeOk || !wsKey) { refuse(sock, "400 Bad Request"); return; }
    let target;
    const link = u.searchParams.get("link");
    if (link !== null) {
      if (!/^[1-9]\d{0,4}$/.test(link) || Number(link) > 65535) { refuse(sock, "403 Forbidden"); return; }
      const url = relay.linkUrl(Number(link));
      if (!url) { refuse(sock, "403 Forbidden"); return; }
      target = new URL(url);
    } else {
      try {
        const rawTarget = await findBridge();
        if (!socketLive(sock)) { sock.destroy(); return; }
        target = new URL(rawTarget);
      } catch (e) {
        log("bridge unknown", redactSecrets(e));
        if (socketLive(sock)) refuse(sock, "503 Service Unavailable");
        else sock.destroy();
        return;
      }
    }
    if (!socketLive(sock)) { sock.destroy(); return; }
    if (target.hostname !== "127.0.0.1") { refuse(sock, "502 Bad Gateway"); return; }
    const portNum = Number(target.port);
    if (target.protocol !== "ws:" || !Number.isInteger(portNum) || portNum < 1 || portNum > 65535) { refuse(sock, "502 Bad Gateway"); return; }
    const upstream = net.connect(portNum, "127.0.0.1");
    upstream.on("error", () => sock.destroy());
    sock.on("close", () => upstream.destroy());
    upstream.on("close", () => sock.destroy());
    upstream.on("connect", () => {
      if (!socketLive(sock)) { upstream.destroy(); return; }
      const lines = [`GET ${target.pathname}${target.search} HTTP/1.1`, `Host: ${target.host}`];
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        const name = req.rawHeaders[i];
        const val = req.rawHeaders[i + 1];
        // The phone's subprotocol offer carries authentication and terminates here.
        if (!/^(connection|upgrade|sec-websocket-key|sec-websocket-version)$/i.test(name)) continue;
        if (/[\r\n]/.test(name) || /[\r\n]/.test(val)) continue;
        lines.push(`${name}: ${val}`);
      }
      // Always tag bridge sockets proxied by the remote web server so the local bridge refuses phone-blocked ops.
      lines.push("X-Omher-Client: phone");
      upstream.write(lines.join("\r\n") + "\r\n\r\n");
      if (link !== null) {
        if (offered) answersProtocol.add(sock);
        pipeFilteredPhoneBridge(sock, upstream, head);
        return;
      }
      // Opt-in one-time local phone owner-scope metadata written immediately after 101,
      // before any upstream remainder, while preserving raw stream pipes and backpressure.
      const wantScope = u.searchParams.get("scope") === "1";
      if (head?.length) upstream.write(head);
      sock.pipe(upstream);
      if (!offered && !wantScope) { upstream.pipe(sock); return; }
      // Hold only the upstream HTTP upgrade response head until it is whole, then hand off to raw pipe().
      let headBuf = Buffer.alloc(0);
      const onHead = (chunk) => {
        headBuf = Buffer.concat([headBuf, chunk]);
        const end = headBuf.indexOf("\r\n\r\n");
        if (end < 0) {
          if (headBuf.length > 16 * 1024) { sock.destroy(); upstream.destroy(); }
          return;
        }
        upstream.off("data", onHead);
        const headPart = headBuf.subarray(0, end + 4);
        const switched = /^HTTP\/1\.[01] 101\b/.test(headPart.toString("latin1"));
        if (socketLive(sock)) {
          sock.write(offered && switched ? withProtocolHeader(headPart) : headPart);
          if (wantScope && switched) {
            const ownerScope = typeof connection?.draftScope === "string" ? connection.draftScope : null;
            sock.write(wsFrame(1, Buffer.from(JSON.stringify({ __omher_phone_scope__: ownerScope }), "utf8")));
          }
          if (headBuf.length > end + 4) sock.write(headBuf.subarray(end + 4));
        }
        upstream.pipe(sock);
      };
      upstream.on("data", onHead);
    });
  }

  await new Promise((r) => server.listen(port, "127.0.0.1", r));
  return {
    port: server.address().port,
    relay,
    push,
    close: () => new Promise((r) => { for (const p of previewSessions.keys()) stopPortPreviews(p); pushWatcher?.close(); push.close(); relay.close(); for (const s of sockets) s.destroy(); server.close(r); }),
  };
}

// Run as a program: settings from the environment. Compared as real paths, so a folder with a space (which a
// file URL spells `%20`) or a link to this file still starts it.
const isMain = (() => {
  try { return !!process.argv[1] && fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)); } catch { return false; }
})();
if (isMain) {
  const need = (k) => { const v = process.env[k]; if (!v) throw new Error(`omher remote: ${k} is not set`); return v; };
  // Access is required unless explicitly turned off (a local test): this server hands out a shell.
  const access = process.env.OMHER_ACCESS === "off" ? null : createAccessVerifier({ team: need("OMHER_ACCESS_TEAM"), aud: need("OMHER_ACCESS_AUD") });
  if (!access) console.log("omher remote: Cloudflare Access check is OFF (OMHER_ACCESS=off)");
  // Compared with the browser's Origin header (scheme, host and port only): anything more refuses every phone.
  const origin = need("OMHER_WEB_ORIGIN");
  if (!URL.canParse(origin) || new URL(origin).origin !== origin) throw new Error(`omher remote: OMHER_WEB_ORIGIN must be scheme://host[:port], not ${origin}`);
  const s = await startServer({
    access,
    port: Number(process.env.OMHER_WEB_PORT || 8797),
    dist: process.env.OMHER_DIST || path.join(HERE, "..", "dist"),
    origin,
    phoneToken: need("OMHER_PHONE_TOKEN"),
    hostToken: need("OMHER_HOST_TOKEN"),
    updateFeed: process.env.OMHER_UPDATE_FEED || null,
    // Comma-separated push-service hosts a subscription may name (`.suffix` for a domain and its subdomains), or
    // `*` for any public https host; unset keeps push.mjs's list of the browsers' own push services.
    ...(process.env.OMHER_PUSH_HOSTS ? { pushOpts: { pushHosts: process.env.OMHER_PUSH_HOSTS === "*" ? null : process.env.OMHER_PUSH_HOSTS.split(",").map((h) => h.trim()).filter(Boolean) } } : {}),
    watchPush: true,
    log: (...a) => console.log("omher remote:", ...a),
  });
  console.log(`omher remote: listening on 127.0.0.1:${s.port}`);
}
