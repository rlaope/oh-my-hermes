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
import { createAccessVerifier, isPlainObject } from "./access.mjs";
import { createPushService, startPushWatcher } from "./push.mjs";
import { byteQueue, clientKey, createAuthLimiter, createRelay, notFromPhone, parseReqUrl, phoneMayAsk, sameToken, socketLive, tooMany, upgradeToken, WS_PROTOCOL, wsFrame } from "./relay.mjs";

// A path, not a URL: a folder with a space in its name stays itself (not `%20`).
const HERE = path.dirname(fileURLToPath(import.meta.url));
// The bridge's own limit (UI_FRAME_MAX in omher_bridge.py): one 100 MB file in base64 and its envelope.
const MAX_BRIDGE_FRAME_BYTES = Math.ceil((100 * 1024 * 1024) / 3) * 4 + 64 * 1024;
// Filters what a phone's page sends on `/bridge`: only the ops phone-allow.json names go on to the bridge, so a page
// somebody changed cannot ask for more, whatever the bridge at the other end is (the bridge refuses them too).
// 1. Waits for upstream's HTTP 101 response header terminator (`\r\n\r\n`) before inspecting client frames or writing
//    synthetic error frames to `sock`.
// 2. Frames upstream -> client bytes at RFC 6455 frame boundaries so synthetic error replies are queued strictly
//    between complete server frames and can never interleave mid-frame.
// 3. Fail-closed on client -> upstream messages: rejects binary frames (opcode 2), non-JSON or non-object payloads
//    (eliminating Python `json.loads` `NaN`/`Infinity`/UTF-16 parser mismatches), and any `op`
//    that is not allowed, replying directly with a standard bridge error without forwarding a byte upstream.
// 4. A client Close is forwarded and ends the reading of client frames, but upstream frames keep flowing until
//    upstream's own Close reply, which is forwarded before both ends close (a clean 1000, not 1006).
// 5. For a phone that offered the omher subprotocol (`offered`), the 101 is passed on naming it. `scope`, when
//    set, is one frame sent right after the 101.
function pipePhoneBridge(sock, upstream, initialHead, { offered = false, scope = null } = {}) {
  const MAX_BRIDGE_FRAGMENTS = 1024;
  let clientClosed = false;
  const cq = byteQueue();
  let rawParts = [];
  let textParts = [];
  let msgLen = 0;
  let inMessage = false;
  let msgOpcode = 0;
  let closed = false;
  let upgraded = false;
  const uq = byteQueue();
  let uInMessage = false;
  const pendingReplies = [];

  const flushReplies = () => {
    while (upgraded && !closed && !uInMessage && uq.size === 0 && pendingReplies.length && socketLive(sock)) {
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
    if (upgraded && !closed && !uInMessage && uq.size === 0 && pendingReplies.length === 0) {
      if (socketLive(sock)) sock.write(frame);
    } else {
      pendingReplies.push(frame);
    }
  };

  const drainClient = () => {
    if (closed || clientClosed || !upgraded) return;
    for (;;) {
      if (cq.size < 2) return;
      const [b0, b1] = cq.peek(2);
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
        if (cq.size < 4) return;
        len = cq.peek(4).readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (cq.size < 10) return;
        const big = cq.peek(10).readBigUInt64BE(2);
        if (big > BigInt(MAX_BRIDGE_FRAME_BYTES)) { failProtocol(); return; }
        len = Number(big);
        off = 10;
      }
      if (!control && msgLen + len > MAX_BRIDGE_FRAME_BYTES) { failProtocol(); return; }
      const total = off + 4 + len;
      if (cq.size < total) return;
      const wireFrame = cq.take(total);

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
      if (!phoneMayAsk(parsed.op)) {
        sendErrorReply(parsed.id, "forbidden", notFromPhone(parsed.op));
        continue;
      }
      if (socketLive(upstream)) {
        for (const f of framesToSend) upstream.write(f);
      }
    }
  };

  upstream.on("data", (chunk) => {
    if (closed || !chunk?.length) return;
    uq.push(chunk);
    if (!upgraded) {
      const seen = uq.peek(uq.size);
      const idx = seen.indexOf("\r\n\r\n");
      if (idx < 0) {
        if (seen.length > 16 * 1024) { closed = true; sock.destroy(); upstream.destroy(); }
        return;
      }
      const headerBuf = uq.take(idx + 4);
      const statusLine = headerBuf.toString("latin1").split("\r\n", 1)[0];
      const switched = /^HTTP\/1\.[01] 101\b/.test(statusLine);
      if (socketLive(sock)) sock.write(offered && switched ? withProtocolHeader(headerBuf) : headerBuf);
      if (!switched) {
        if (uq.size && socketLive(sock)) sock.write(uq.take(uq.size));
        closed = true;
        sock.end();
        upstream.destroy();
        return;
      }
      if (scope && socketLive(sock)) sock.write(scope);
      upgraded = true;
      drainClient();
      if (closed) return;
    }
    for (;;) {
      if (closed || uq.size < 2) break;
      const [b0, b1] = uq.peek(2);
      const uFin = (b0 & 0x80) !== 0;
      const uOp = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let len = b1 & 0x7f;
      let off = 2;
      if (len === 126) {
        if (uq.size < 4) break;
        len = uq.peek(4).readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (uq.size < 10) break;
        const big = uq.peek(10).readBigUInt64BE(2);
        if (big > BigInt(MAX_BRIDGE_FRAME_BYTES)) { failProtocol(); return; }
        len = Number(big);
        off = 10;
      }
      const total = off + (masked ? 4 : 0) + len;
      if (uq.size < total) break;
      const frame = uq.take(total);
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
    if (sock.writableNeedDrain) {
      upstream.pause();
      sock.once("drain", () => upstream.resume());
    }
  });

  sock.on("data", (chunk) => {
    if (closed || clientClosed || !chunk?.length) return;
    cq.push(chunk);
    if (!upgraded && cq.size > MAX_BRIDGE_FRAME_BYTES + 1024) { failProtocol(); return; }
    drainClient();
    if (upstream.writableNeedDrain) {
      sock.pause();
      upstream.once("drain", () => sock.resume());
    }
  });
  if (initialHead?.length) cq.push(initialHead);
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
// any of omher's own modules run, then the install tags in place of the page's own viewport.
// `scripts` holds wire.js and phone.js as read once at start: the bytes the build id was made from. The relay
// and bridge URLs carry no token: phone.js offers it as a WebSocket subprotocol, so it stays out of edge logs.
function phonePage(indexHtml, scripts, relayUrl, bridgeUrl, phoneToken, buildId = "", scriptNonce = "") {
  const config = `window.__OMHER_RELAY__=${literal(relayUrl)};window.__OMHER_REMOTE_BRIDGE__=${literal(bridgeUrl)};window.__OMHER_PHONE_TOKEN__=${literal(phoneToken)};window.__OMHER_BUILD__=${literal(buildId)};`;
  const nonceAttr = scriptNonce ? ` nonce="${scriptNonce}"` : "";
  const script = `<script${nonceAttr}>${config}\n${scripts.wire}\n${scripts.phone}\n${REGISTER_SW}</script>`;
  if (!indexHtml.includes("<head>")) throw new Error("omher remote: phone.html has no <head>");
  const withNoncedInline = nonceAttr ? indexHtml.replace(/<script>/g, `<script${nonceAttr}>`) : indexHtml;
  return withNoncedInline
    .replace(/<meta name="viewport"[^>]*>\s*/i, "")
    .replace(/<meta name="color-scheme"[^>]*>\s*/i, "")
    .replace("<head>", () => "<head>" + script + INSTALL_TAGS);
}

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

/**
 * The way a phone came in. The bridge decides by it what may be typed there (rule 121). `tailscale` and `local` end the
 * encryption on this computer. Behind Cloudflare it ends at Cloudflare, which can read what passes. `unknown`: any other address or proxy.
 * It goes by the server's own settings first; a phone can only make its own way look worse.
 */
export function wayIn(req, origin, access) {
  if (Object.keys(req.headers).some((k) => k.startsWith("cf-") || k === "cdn-loop")) return "cloudflare";
  const way = setUpWay(origin, access);
  return way === "local" && !directLoopback(req) ? "unknown" : way;
}

/** The way by the server's settings alone: the best a phone that opens this address can have. The push watcher tells it
 *  to the bridge, which passes on no login or code where no phone could answer. */
export function setUpWay(origin, access) {
  if (access) return "cloudflare";
  const at = new URL(origin);
  if (at.protocol === "https:" && at.hostname.endsWith(".ts.net")) return "tailscale";
  return ["127.0.0.1", "localhost", "[::1]"].includes(at.hostname) ? "local" : "unknown";
}

const SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "Content-Security-Policy": "base-uri 'none'; object-src 'none'; frame-ancestors 'none'",
};

/**
 * Starts the server. `origin` is the public address phones open (https://…); the page's relay and
 * bridge URLs are built from it. `bridgeOf()` returns the real bridge URL (ws://127.0.0.1:…/?token=…);
 * by default it asks the server's app for `bridge_url` through the relay.
 * `access`, when given, is a Cloudflare Access verifier (access.mjs): every request but the host's own
 * relay socket must then carry a valid `Cf-Access-Jwt-Assertion`, so the phone token cannot be fetched
 * from this port by anything that did not come through Access.
 */
export async function startServer({ port = 0, dist, origin, phoneToken, hostToken, bridgeOf, access = null, stateDir = null, pushOpts = null, watchPush = false, authLimit = {}, log = () => {} }) {
  // Only the phone's own build is served (vite.phone.config.ts): the desktop page beside it in `dist` holds the
  // terminals and the coding agents.
  const root = path.join(path.resolve(dist), "phone");
  const realRoot = fs.realpathSync(root);
  const indexHtml = fs.readFileSync(path.join(root, "phone.html"), "utf8");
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
  const trustCf = Boolean(access);
  const limiter = createAuthLimiter(authLimit);
  const relay = createRelay({ phoneToken, hostToken, origins: [origin], buildId, trustCfHeader: trustCf, log, limiter });
  const findBridge = bridgeOf ?? (() => relay.invokeAsServer("bridge_url"));
  const effectiveStateDir = stateDir || process.env.OMHER_STATE_DIR || path.join(os.homedir(), ".omher", "remote");
  const push = createPushService({
    stateDir: effectiveStateDir, log, phoneHere: () => phonePages.size > 0, ...(pushOpts || {}),
  });
  const pushWatcher = watchPush ? startPushWatcher({ push, findBridge, log, way: setUpWay(origin, access) }) : null;
  const sockets = new Set();
  const phonePages = new Set(); // the sockets that carry a phone page to the bridge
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
        // Domain-separated opaque noncredential scope for browser draft continuity on this
        // server and verified user only.
        connection.draftScope = crypto.createHmac("sha256", hostToken)
          .update("omher/draft-scope/v1\0").update(JSON.stringify([origin, claims.iss, ...identity])).digest("hex");
      }
      return true;
    }
    catch {
      // Verifier errors may include request material, so log only the channel.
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
    if (urlPath.startsWith("/api/")) {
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
    // /api/push/ is the only one: no route lists folders, reads files or carries a local port to a phone.
    if (urlPath.startsWith("/api/") || urlPath.startsWith("/preview/")) { json(404, { error: "not_found" }); return; }
    if (req.method !== "GET" && req.method !== "HEAD") { res.writeHead(405, SECURITY_HEADERS); res.end(); return; }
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
    // Every other path is the page: omher routes on the client.
    if (res.destroyed || res.writableEnded) return;
    const scriptNonce = crypto.randomBytes(16).toString("base64");
    const pageHeaders = {
      ...SECURITY_HEADERS,
      "Content-Security-Policy": `base-uri 'none'; object-src 'none'; frame-ancestors 'none'; script-src 'self' 'nonce-${scriptNonce}'`,
      "Content-Type": TYPES[".html"],
      "Cache-Control": "private, no-store, no-cache, max-age=0, must-revalidate",
    };
    res.writeHead(200, pageHeaders);
    res.end(req.method === "HEAD" ? undefined : phonePage(indexHtml, scripts, relayUrl, bridgeUrl, phoneToken, buildId, scriptNonce));
  });
  server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });

  // The page's bridge socket: checked like a phone, then joined to the real bridge, with the
  // request line changed to the bridge's path and token and each request held to the allow list.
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
    if (u.pathname === "/relay") { relay.handleUpgrade(req, sock); return; }
    if (u.pathname === "/bridge") { carryBridge(req, sock, head, u, connection); return; }
    refuse(sock, "404 Not Found");
  });

  async function carryBridge(req, sock, head, u, connection = null) {
    const { token, offered } = upgradeToken(req, u);
    const tokenOk = sameToken(token, phoneToken);
    if (!tokenOk) limiter.fail(clientKey(req, trustCf));
    if (!tokenOk || req.headers.origin !== origin) { refuse(sock, "401 Unauthorized"); return; }
    const upgradeOk = typeof req.headers.upgrade === "string" && req.headers.upgrade.toLowerCase() === "websocket";
    const wsKey = typeof req.headers["sec-websocket-key"] === "string" ? req.headers["sec-websocket-key"].trim() : "";
    if (!upgradeOk || !wsKey) { refuse(sock, "400 Bad Request"); return; }
    let target;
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
      phonePages.add(sock);
      // a page that was killed ends its connection with no goodbye; Node keeps such a socket half open, and the bridge
      // would count the phone as here until its next ping. `end`, not `destroy`: what the page sent last still arrives
      const gone = () => { phonePages.delete(sock); upstream.end(); };
      sock.on("end", gone);
      sock.on("close", gone);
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
      lines.push(`X-Omher-Way: ${wayIn(req, origin, access)}`);
      upstream.write(lines.join("\r\n") + "\r\n\r\n");
      // One-time local phone owner-scope metadata, when the page asks for it.
      const ownerScope = typeof connection?.draftScope === "string" ? connection.draftScope : null;
      const scope = u.searchParams.get("scope") === "1" ? wsFrame(1, Buffer.from(JSON.stringify({ __omher_phone_scope__: ownerScope }), "utf8")) : null;
      pipePhoneBridge(sock, upstream, head, { offered, scope });
    });
  }

  await new Promise((r) => server.listen(port, "127.0.0.1", r));
  return {
    port: server.address().port,
    relay,
    push,
    close: () => new Promise((r) => { pushWatcher?.close(); push.close(); relay.close(); for (const s of sockets) s.destroy(); server.close(r); }),
  };
}

// Run as a program: settings from the environment. Compared as real paths, so a folder with a space (which a
// file URL spells `%20`) or a link to this file still starts it.
const isMain = (() => {
  try { return !!process.argv[1] && fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)); } catch { return false; }
})();
if (isMain) {
  const need = (k) => { const v = process.env[k]; if (!v) throw new Error(`omher remote: ${k} is not set`); return v; };
  // Access is required unless explicitly turned off (a local test): this server hands out the bots.
  const access = process.env.OMHER_ACCESS === "off" ? null : createAccessVerifier({ team: need("OMHER_ACCESS_TEAM"), aud: need("OMHER_ACCESS_AUD") });
  if (!access) console.log("omher remote: Cloudflare Access check is OFF (OMHER_ACCESS=off): everyone who can open this address can use the bots");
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
    // Comma-separated push-service hosts a subscription may name (`.suffix` for a domain and its subdomains), or
    // `*` for any public https host; unset keeps push.mjs's list of the browsers' own push services.
    ...(process.env.OMHER_PUSH_HOSTS ? { pushOpts: { pushHosts: process.env.OMHER_PUSH_HOSTS === "*" ? null : process.env.OMHER_PUSH_HOSTS.split(",").map((h) => h.trim()).filter(Boolean) } } : {}),
    watchPush: true,
    log: (...a) => console.log("omher remote:", ...a),
  });
  console.log(`omher remote: listening on 127.0.0.1:${s.port}`);
}
