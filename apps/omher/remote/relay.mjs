// The relay between the server's real omher webview (the host) and phone browsers.
// The host runs the few Tauri invokes a phone may send (phone-allow.json) and streams its channel messages
// back; every other command is refused here and never reaches the host. Host and phones hold different
// tokens; the page served to phones carries only the phone token.
import crypto from "node:crypto";
import fs from "node:fs";
import { isPlainObject } from "./access.mjs";

// The one list of what a phone may do on this computer. Everything not on it is refused, a new command too.
const ALLOW = JSON.parse(fs.readFileSync(new URL("./phone-allow.json", import.meta.url), "utf8"));
const names = (groups) => Object.freeze(groups.flatMap((g) => g.names));
export const PHONE_COMMANDS = names(ALLOW.commands);
export const PHONE_OPS = names(ALLOW.ops);
const COMMAND_SET = new Set(PHONE_COMMANDS);
const OP_SET = new Set(PHONE_OPS);
export const phoneMayRun = (cmd) => typeof cmd === "string" && COMMAND_SET.has(cmd);
export const phoneMayAsk = (op) => typeof op === "string" && OP_SET.has(op);
export const notFromPhone = (cmd) => `${typeof cmd === "string" ? cmd : "that command"} is not available from a phone`;

// A phone's single message cap. The host is trusted (it holds the host token) and has none, so one
// large binary reply cannot drop every phone.
export const MAX_PHONE_MESSAGE = 32 * 1024 * 1024;
// What a phone may leave unread in its socket's write buffer (outside the heap) before the relay drops
// it. Skipping a message instead would stop a Channel for good (it delivers in index order only); a
// dropped phone connects again a second later.
export const MAX_PHONE_BACKLOG = 8 * 1024 * 1024;
// Failed-secret lockout, shared by every place a phone, host, preview or action secret is checked: AUTH_FAIL_MAX
// failures from one client within AUTH_FAIL_WINDOW_MS refuse that client (429) for AUTH_COOLDOWN_MS.
export const AUTH_FAIL_MAX = 20;
export const AUTH_FAIL_WINDOW_MS = 60_000;
export const AUTH_COOLDOWN_MS = 60_000;
// The WebSocket subprotocol a phone offers, and the one carrying its token (`omher.auth.<base64url token>`), so
// the token never rides in a URL the tunnel's edge logs.
export const WS_PROTOCOL = "omher";
const WS_AUTH_PREFIX = "omher.auth.";

// Who a request is from, for the lockout: only trust Cloudflare's Cf-Connecting-IP header when the server
// is actually running behind Cloudflare Access (`trustCfHeader === true`); otherwise bind strictly to the
// socket peer address so clients cannot spoof CF-Connecting-IP to bypass the lockout.
export function clientKey(req, trustCfHeader = false) {
  if (trustCfHeader) {
    const cf = req?.headers?.["cf-connecting-ip"];
    if (typeof cf === "string" && cf && cf.length <= 64) return "cf:" + cf;
  }
  return "ip:" + String(req?.socket?.remoteAddress ?? "?");
}

/** Counts failed secrets per client key; `retryAfter(key)` is the seconds a locked-out client must wait, else 0. */
export function createAuthLimiter({ max = AUTH_FAIL_MAX, windowMs = AUTH_FAIL_WINDOW_MS, cooldownMs = AUTH_COOLDOWN_MS, now = Date.now } = {}) {
  const MAX_KEYS = 4096;
  const state = new Map(); // key -> { fails: number[], until }
  const retryAfter = (key) => {
    const s = state.get(key);
    if (!s || !s.until) return 0;
    const left = s.until - now();
    if (left > 0) return Math.ceil(left / 1000);
    state.delete(key);
    return 0;
  };
  const fail = (key) => {
    const t = now();
    let s = state.get(key);
    if (!s) {
      if (state.size >= MAX_KEYS) state.delete(state.keys().next().value);
      s = { fails: [], until: 0 };
      state.set(key, s);
    }
    s.fails = s.fails.filter((x) => t - x < windowMs);
    s.fails.push(t);
    if (s.fails.length >= max) { s.until = t + cooldownMs; s.fails = []; }
  };
  return { retryAfter, fail };
}

// The secret a WebSocket upgrade carries: the `omher.auth.` subprotocol a phone page offers, else `?token=` (the
// server's own webview on loopback, and older pages). `offered` says the client offered WS_PROTOCOL, which the
// 101 must then name.
export function upgradeToken(req, u) {
  const raw = req?.headers?.["sec-websocket-protocol"];
  const offers = typeof raw === "string" ? raw.split(",").map((s) => s.trim()) : [];
  const auth = offers.find((s) => s.startsWith(WS_AUTH_PREFIX));
  const token = auth ? Buffer.from(auth.slice(WS_AUTH_PREFIX.length), "base64url").toString("utf8") : null;
  return { token: token ?? u.searchParams.get("token"), offered: offers.includes(WS_PROTOCOL) };
}
export const tooMany = (retryAfter) => `HTTP/1.1 429 Too Many Requests\r\nRetry-After: ${retryAfter}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`;

const WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

// Compares in constant time, also when the lengths differ.
const digest = (s) => crypto.createHash("sha256").update(String(s ?? "")).digest();
export const sameToken = (given, expected) => crypto.timingSafeEqual(digest(given), digest(expected));
export const socketLive = (s) => Boolean(s) && !s.destroyed && !s.readableEnded && !s.writableEnded;
const validReqId = (id) => (typeof id === "number" && Number.isFinite(id)) || (typeof id === "string" && id.length > 0 && id.length <= 128);
export function parseReqUrl(raw) {
  if (typeof raw !== "string" || !raw.startsWith("/") || raw.startsWith("//")) return null;
  try { return new URL(raw, "http://omher"); } catch { return null; }
}

function head(op, n) {
  if (n < 126) return Buffer.from([0x80 | op, n]);
  if (n < 65536) return Buffer.from([0x80 | op, 126, n >> 8, n & 255]);
  const b = Buffer.alloc(10);
  b[0] = 0x80 | op;
  b[1] = 127;
  b.writeBigUInt64BE(BigInt(n), 2);
  return b;
}
// A complete unmasked frame, as a server sends it.
export const wsFrame = (op, body) => Buffer.concat([head(op, body.length), body]);
const textFrame = (text) => wsFrame(1, Buffer.from(text));

// Received bytes kept as a list of chunks; only the front a frame needs is joined, so a large frame
// arriving in many chunks is copied once, not once per chunk.
export function byteQueue() {
  const chunks = [];
  let size = 0;
  return {
    get size() { return size; },
    push(d) { chunks.push(d); size += d.length; },
    peek(n) {
      if (chunks[0].length >= n) return chunks[0].subarray(0, n);
      const merged = Buffer.concat(chunks, size);
      chunks.length = 0;
      chunks.push(merged);
      return merged.subarray(0, n);
    },
    take(n) {
      const out = Buffer.from(this.peek(n));
      chunks[0] = chunks[0].subarray(n);
      if (!chunks[0].length) chunks.shift();
      size -= n;
      return out;
    },
  };
}

// The close codes an endpoint may send (RFC 6455 section 7.4): 1004 is reserved, 1005, 1006 and 1015 are never
// sent, the rest of 1000-2999 is kept for the protocol, and nothing lies above 4999.
const sendableCloseCode = (c) => (c >= 1000 && c <= 1003) || (c >= 1007 && c <= 1014) || (c >= 3000 && c <= 4999);

// Reads client frames off `sock` and calls `onMessage` with each JSON object. A message over `limit`
// bytes closes the socket as soon as its header says so; malformed JSON is dropped. A frame RFC 6455
// does not allow from a client (unmasked, RSV bits set with no extension agreed, an unknown opcode, a
// control frame that is fragmented or over 125 bytes, a continuation with no message begun or a new
// message inside one) closes the socket with 1002; a close frame is answered with one carrying its code (1002
// for a code that may not be sent), then the socket ends.
function readFrames(sock, onMessage, limit, onPong = (frame) => { if (!sock.destroyed && !sock.writableEnded) sock.write(frame); }, onAlive = () => {}) {
  const q = byteQueue();
  let parts = [];
  let partLen = 0;
  let inMessage = false;
  let closed = false;
  const closeWith = (body) => {
    closed = true;
    sock.end(wsFrame(8, body));
    // the client closes the connection on its side once it reads the close; one that does not is dropped
    setTimeout(() => sock.destroy(), 5000).unref();
  };
  const protocolError = () => closeWith(Buffer.from([0x03, 0xea])); // 1002
  sock.on("data", (d) => {
    if (closed) return;
    q.push(d);
    for (;;) {
      if (q.size < 2) return;
      const h = q.peek(2);
      const fin = h[0] & 0x80, rsv = h[0] & 0x70, op = h[0] & 15, masked = h[1] & 0x80;
      const control = op >= 8;
      if (rsv || !masked || ![0, 1, 2, 8, 9, 10].includes(op) || (control && (!fin || (h[1] & 127) > 125))
        || (op === 0 && !inMessage) || ((op === 1 || op === 2) && inMessage)) { protocolError(); return; }
      let len = h[1] & 127, off = 2;
      if (len === 126) {
        if (q.size < 4) return;
        len = q.peek(4).readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (q.size < 10) return;
        const big = q.peek(10).readBigUInt64BE(2);
        if (big > BigInt(Math.min(limit, Number.MAX_SAFE_INTEGER))) { sock.destroy(); return; }
        len = Number(big);
        off = 10;
      }
      if (!control && partLen + len > limit) { sock.destroy(); return; }
      const need = off + 4 + len;
      if (q.size < need) return;
      const whole = q.take(need);
      const data = whole.subarray(off + 4);
      const m = whole.subarray(off, off + 4);
      for (let i = 0; i < data.length; i++) data[i] ^= m[i & 3];
      if (op === 8) {
        // Its status code back, then the end. A body of one byte has no code and is itself an error, and so is a
        // code that may not be sent (RFC 6455 section 7.4): both are answered with 1002.
        if (data.length === 1 || (data.length >= 2 && !sendableCloseCode(data.readUInt16BE(0)))) protocolError();
        else closeWith(data.subarray(0, Math.min(2, data.length)));
        return;
      }
      if (op === 9) { onPong(wsFrame(10, data)); if (sock.destroyed || sock.writableEnded) return; continue; }
      if (op === 10) { onAlive(data); continue; }
      parts.push(data);
      partLen += data.length;
      inMessage = !fin;
      if (!fin) continue;
      const text = Buffer.concat(parts).toString();
      parts = [];
      partLen = 0;
      let msg;
      try { msg = JSON.parse(text); } catch { continue; }
      if (!isPlainObject(msg)) continue;
      try { onMessage(msg); } catch (e) { console.error("omher relay: message handler failed", e); }
    }
  });
}

/**
 * The relay. `handleUpgrade(req, sock)` takes an HTTP upgrade whose query carries `role` (`host` or
 * `phone`) and `token`. `origins`, when not empty, is the list of Origin values a phone may come from.
 *
 * Messages: a phone sends `{t:"inv", id, gen, cmd, args}`, `{t:"unreg", cb}`. The relay adds
 * the phone's number `p` and forwards it to the host, but answers an `inv` itself with an error when
 * there is no host or `gen` is not the current host's generation (it was meant for a host that left).
 * The host sends `{t:"res"|"cb", p, ...}`, which goes to phone `p`. Phones hear `{t:"host", up, gen}`
 * whenever the host comes or goes; a replaced host is announced gone before the new one is up. A
 * phone whose socket holds more than `maxPhoneBacklog` unsent bytes is dropped.
 */
export function createRelay({
  phoneToken,
  hostToken,
  origins = [],
  buildId = null,
  trustCfHeader = false,
  log = () => {},
  maxPhoneBacklog = MAX_PHONE_BACKLOG,
  heartbeatMs = 20_000,
  limiter = createAuthLimiter(),
}) {
  if (!phoneToken || !hostToken || phoneToken === hostToken) throw new Error("omher relay: phone and host tokens must be set and differ");
  const buildTag = buildId ? { build: buildId } : {};
  let host = null;
  let generation = 0;
  const phones = new Map();
  let nextPhone = 1;
  const tellPhones = (o) => { for (const ph of phones.values()) ph.send(o); };
  // Requests the server itself makes (phone number 0): request id -> { resolve, reject }.
  const own = new Map();
  let nextOwn = 1;
  const failOwn = (why) => { for (const q of own.values()) q.reject(new Error(why)); own.clear(); };
  function handleUpgrade(req, sock) {
    sock.on("error", () => {});
    if (!socketLive(sock)) { sock.destroy(); return; }
    const u = parseReqUrl(req?.url);
    if (!u) {
      sock.end("HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
      return;
    }
    const who = clientKey(req, trustCfHeader);
    const wait = limiter.retryAfter(who);
    if (wait) { sock.end(tooMany(wait)); return; }
    const role = u.searchParams.get("role");
    const { token, offered } = upgradeToken(req, u);
    const authed = role === "host" ? sameToken(token, hostToken) : role === "phone" ? sameToken(token, phoneToken) : false;
    if (!authed) limiter.fail(who);
    const origin = req.headers.origin;
    const originOk = role === "host" || origins.length === 0 || (origin !== undefined && origins.includes(origin));
    const upgradeOk = typeof req.headers.upgrade === "string" && req.headers.upgrade.toLowerCase() === "websocket";
    const key = typeof req.headers["sec-websocket-key"] === "string" ? req.headers["sec-websocket-key"].trim() : "";
    if (!authed || !originOk || !upgradeOk || !key) {
      sock.end("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
      return;
    }
    const accept = crypto.createHash("sha1").update(key + WS_GUID).digest("base64");
    sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n${offered ? `Sec-WebSocket-Protocol: ${WS_PROTOCOL}\r\n` : ""}\r\n`);
    // The host's socket is read as it arrives, never paused, so only a phone's can back up.
    const phoneBackedUp = () => role === "phone" && sock.writableLength > maxPhoneBacklog;
    const sendFrame = (frame) => {
      if (sock.destroyed || sock.writableEnded) return;
      if (phoneBackedUp()) {
        log("phone too slow, dropped", sock.writableLength);
        sock.destroy();
        return;
      }
      sock.write(frame);
    };
    const send = (o) => sendFrame(textFrame(JSON.stringify(o)));

    // A TCP connection can be half open after a radio change. WebSocket pongs do not depend
    // on foreground JavaScript, and each connection has its own deadline.
    // A backed-up phone gets no ping; its deadline keeps running.
    let probe = null;
    let misses = 0;
    const alive = (data) => {
      if (probe && data.equals(probe)) {
        probe = null;
        misses = 0;
      }
    };
    const heartbeat = setInterval(() => {
      if (probe && ++misses >= 2) return sock.destroy();
      probe ??= crypto.randomBytes(8);
      if (phoneBackedUp()) return;
      sendFrame(wsFrame(9, probe));
    }, heartbeatMs);
    heartbeat.unref();
    sock.once("close", () => clearInterval(heartbeat));

    if (role === "host") {
      if (host) { host.sock.destroy(); failOwn("host changed"); tellPhones({ t: "host", up: false, ...buildTag }); }
      const me = { send, sock, gen: ++generation };
      host = me;
      log("host up", me.gen);
      tellPhones({ t: "host", up: true, gen: me.gen, ...buildTag });
      readFrames(sock, (m) => {
        if (host !== me) return;
        if (m.p === 0) {
          if (!validReqId(m.id)) return;
          const q = own.get(m.id);
          own.delete(m.id);
          if (q && m.t === "res") "err" in m ? q.reject(new Error(String(m.err))) : q.resolve(m.ok);
          return;
        }
        if (!Number.isSafeInteger(m.p) || m.p <= 0) return;
        phones.get(m.p)?.send(m);
      }, Infinity, sendFrame, alive);
      sock.on("close", () => {
        if (host !== me) return;
        host = null;
        log("host gone", me.gen);
        failOwn("no host");
        tellPhones({ t: "host", up: false, ...buildTag });
      });
      return;
    }

    const p = nextPhone++;
    phones.set(p, { send, sock });
    log("phone up", p);
    send(host ? { t: "host", up: true, gen: host.gen, ...buildTag } : { t: "host", up: false, ...buildTag });
    readFrames(sock, (m) => {
      if (m.t !== "inv" && m.t !== "unreg") return;
      if (m.t === "inv" && !validReqId(m.id)) return;
      if (m.t === "unreg" && !validReqId(m.cb)) return;
      if (m.t === "inv" && !phoneMayRun(m.cmd)) {
        send({ t: "res", id: m.id, err: notFromPhone(m.cmd) });
        return;
      }
      if (m.t === "inv" && (!host || m.gen !== host.gen)) {
        send({ t: "res", id: m.id, err: host ? "host changed" : "no host" });
        return;
      }
      if (!host) return;
      // Only the fields the host reads: nothing else a phone adds goes on.
      host.send(m.t === "inv" ? { t: "inv", p, id: m.id, cmd: m.cmd, args: m.args } : { t: "unreg", p, cb: m.cb });
    }, MAX_PHONE_MESSAGE, sendFrame, alive);
    sock.on("close", () => {
      phones.delete(p);
      host?.send({ t: "gone", p });
    });
  }

  // Runs one invoke on the host for the server itself, as phone 0 (no channels: callbacks made for
  // phone 0 are never released). Rejects when there is no host or it goes before answering.
  function invokeAsServer(cmd, args = {}, timeoutMs = 10000) {
    if (!host) return Promise.reject(new Error("no host"));
    const id = nextOwn++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { own.delete(id); reject(new Error("host did not answer")); }, timeoutMs);
      own.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      host.send({ t: "inv", p: 0, id, cmd, args });
    });
  }

  function close() {
    failOwn("relay closed");
    host?.sock.destroy();
    for (const ph of phones.values()) ph.sock.destroy();
  }

  return { handleUpgrade, invokeAsServer, limiter, close };
}
