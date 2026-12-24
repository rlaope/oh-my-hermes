// Self-hosted Web Push (RFC 8030 / RFC 8291 aes128gcm / RFC 8292 VAPID ES256) for omher
// remote web mode. Node built-ins only (zero npm deps); external third-party alert channels are refused (rule 114).
import crypto from "node:crypto";
import dns from "node:dns";
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import os from "node:os";
import path from "node:path";

/** The marks of a part Hermes or omher hid: the same rule as src/chat/cards/hiddenPart.ts; push.test.mjs compares them.
 *  This file is installed on its own, so it cannot import it. */
export const HIDDEN_PART = /••••|\*{3}|«redacted|\[REDACTED|… \(\d+ chars\)|(?:⟨[^⟩]{1,60}⟩|\\(?:r|x[\da-f]{2}|u[\da-f]{4}|U[\da-f]{8}|u\{[\da-f]+\}))[\s\S]{0,6}\.{3}|(?<!(?:^|[;&|(\n]) *(?:(?:go|golangci-lint) (?=[a-z]{3} \.\/\.)|git (?:diff|log) (?:--(?:stat|oneline|name-only|name-status) )*(?=(?:[a-z]{6}|v\d\.\d\.\d|HEAD~\d)\.{3})))(?:(?<![\w-])|(?<=[_-]|-p)(?=\S{6})|(?=eyJ))[\s\S]{6}\.{3}[\s\S]{4}|^(?=[\s\S]*\blogin\b)[\s\S]*\s-p[\s\S]{6}\.{3}[\s\S]{4}/u;

const DEFAULT_SUBJECT = "mailto:omher@example.com";
const MAX_STATE_BYTES = 1024 * 1024;
// Reserve room for every active device to retire without forgetting a revoked endpoint.
const MAX_RETIRED = 8192;
const MAX_DELIVERIES = 64;
const MAX_SUBSCRIPTIONS = 64;
const MAX_RESPONSE_BYTES = 16 * 1024;
const DEFAULT_HTTP_TIMEOUT_MS = 10_000;
const ACTION_TOKEN_TTL_MS = 15 * 60 * 1000;
const MAX_CONSUMED_TOKENS = 2048;
// The browsers' own push services. A subscription naming any other host would make this server POST wherever a
// phone says; `pushHosts` (OMHER_PUSH_HOSTS) replaces the list, null allows any public https host.
// An entry starting with "." matches that domain's subdomains.
export const DEFAULT_PUSH_HOSTS = Object.freeze([
  "fcm.googleapis.com",
  "updates.push.services.mozilla.com",
  "web.push.apple.com",
  ".push.apple.com",
  ".notify.windows.com",
]);
const pushHostAllowed = (hosts, hostname) => {
  const h = hostname.toLowerCase();
  return hosts.some((e) => (e.startsWith(".") ? h.endsWith(e.toLowerCase()) && h.length > e.length : h === e.toLowerCase()));
};
const DEFAULT_UNANSWERED_FALLBACK_MS = 5 * 60 * 1000;
const DEFAULT_ASK_DELAY_MS = 1500;
const DEFAULT_DONE_MIN_TURN_MS = 15_000;
const DEFAULT_DONE_DELAY_MS = 1200;

export const ALERT_KINDS = Object.freeze(["permission", "question", "done", "error"]);
const VALID_LANGS = new Set(["en", "ko", "ja", "zh"]);

const COPY = {
  en: {
    permissionTitle: (who) => `${who} needs your approval`,
    questionTitle: (who) => `${who} has a question`,
    doneTitle: (who) => `${who} finished`,
    errorTitle: (who) => `${who} stopped with an error`,
    allow: "Allow once",
    deny: "Deny",
    yes: "Yes",
    no: "No",
    waiting: "Waiting for your response.",
    finished: "Task completed.",
    failed: "The turn failed.",
    testTitle: "omher test push",
    testBody: "Closed-app notifications are active on this device.",
  },
  ko: {
    permissionTitle: (who) => `${who} 승인이 필요해요`,
    questionTitle: (who) => `${who} 질문이 있어요`,
    doneTitle: (who) => `${who} 작업이 끝났어요`,
    errorTitle: (who) => `${who} 오류로 멈췄어요`,
    allow: "이번만 허용",
    deny: "거절",
    yes: "예",
    no: "아니오",
    waiting: "응답을 기다리고 있어요.",
    finished: "작업이 완료됐어요.",
    failed: "요청이 실패했어요.",
    testTitle: "omher 테스트 알림",
    testBody: "앱이 닫혀 있어도 이 기기에서 알림을 받을 수 있어요.",
  },
  ja: {
    permissionTitle: (who) => `${who} が承認を待っています`,
    questionTitle: (who) => `${who} から質問があります`,
    doneTitle: (who) => `${who} の作業が完了しました`,
    errorTitle: (who) => `${who} がエラーで停止しました`,
    allow: "1回だけ許可",
    deny: "拒否",
    yes: "はい",
    no: "いいえ",
    waiting: "応答を待っています。",
    finished: "作業が完了しました。",
    failed: "ターンが失敗しました。",
    testTitle: "omher テスト通知",
    testBody: "アプリを閉じていてもこの端末で通知を受け取れます。",
  },
  zh: {
    permissionTitle: (who) => `${who} 需要你的批准`,
    questionTitle: (who) => `${who} 有一个问题`,
    doneTitle: (who) => `${who} 已完成任务`,
    errorTitle: (who) => `${who} 因出错而停止`,
    allow: "仅本次允许",
    deny: "拒绝",
    yes: "是",
    no: "否",
    waiting: "正在等待你的回复。",
    finished: "任务已完成。",
    failed: "本次回复失败了。",
    testTitle: "omher 测试推送",
    testBody: "应用关闭时此设备也能收到通知。",
  },
};

export function b64urlEncode(buf) {
  return Buffer.from(buf).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function b64urlDecode(str) {
  if (typeof str !== "string" || !/^[A-Za-z0-9_-]+={0,2}$/.test(str)) {
    throw new Error("invalid base64url");
  }
  const pad = str.length % 4 === 0 ? "" : "=".repeat(4 - (str.length % 4));
  return Buffer.from(str.replace(/-/g, "+").replace(/_/g, "/") + pad, "base64");
}

export function sha256Hex(text) {
  return crypto.createHash("sha256").update(String(text)).digest("hex");
}

function timingSafeStr(a, b) {
  const ha = crypto.createHash("sha256").update(String(a ?? "")).digest();
  const hb = crypto.createHash("sha256").update(String(b ?? "")).digest();
  return crypto.timingSafeEqual(ha, hb);
}

// ---- Safe state file IO (0700 dir, 0600 files, O_NOFOLLOW reads, atomic temp rename) ----

function ensurePrivateDir(dir) {
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const st = fs.lstatSync(dir);
  if (st.isSymbolicLink() || !st.isDirectory()) {
    throw new Error(`unsafe push state dir: ${dir}`);
  }
  if (process.platform !== "win32" && (st.mode & 0o077)) fs.chmodSync(dir, 0o700);
}

function readJsonNoFollow(filePath) {
  const flags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0) | (fs.constants.O_NONBLOCK ?? 0);
  let fd;
  try {
    fd = fs.openSync(filePath, flags);
  } catch (e) {
    if (e?.code === "ENOENT") return { missing: true, data: null };
    throw e;
  }
  try {
    const st = fs.fstatSync(fd);
    if (!st.isFile()) throw new Error(`not a regular file: ${path.basename(filePath)}`);
    if (st.size > MAX_STATE_BYTES) throw new Error(`state file too large: ${path.basename(filePath)}`);
    const raw = fs.readFileSync(fd, "utf8");
    return { missing: false, data: JSON.parse(raw) };
  } finally {
    fs.closeSync(fd);
  }
}

function writeJsonAtomic(filePath, data) {
  ensurePrivateDir(path.dirname(filePath));
  const tmp = `${filePath}.tmp.${process.pid}.${crypto.randomBytes(6).toString("hex")}`;
  const body = JSON.stringify(data, null, 2) + "\n";
  if (Buffer.byteLength(body) > MAX_STATE_BYTES) throw new Error("push state too large");
  const flags = fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL | (fs.constants.O_NOFOLLOW ?? 0);
  const fd = fs.openSync(tmp, flags, 0o600);
  try {
    try {
      fs.writeFileSync(fd, body, "utf8");
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.renameSync(tmp, filePath);
  } catch (e) {
    try { fs.unlinkSync(tmp); } catch { /* the write error takes precedence */ }
    throw e;
  }
}

// ---- SSRF & DNS-Rebinding Guard ----

function ipv4ToInt(ip) {
  const parts = ip.split(".").map(Number);
  if (parts.length !== 4 || parts.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
  return (((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3]) >>> 0;
}

function parseIpv6Bytes(raw) {
  let ip = raw.toLowerCase();
  // Handle embedded IPv4 tail (e.g. ::ffff:127.0.0.1, ::127.0.0.1, ::ffff:0:127.0.0.1)
  const lastColon = ip.lastIndexOf(":");
  if (lastColon >= 0 && ip.slice(lastColon + 1).includes(".")) {
    const v4 = ipv4ToInt(ip.slice(lastColon + 1));
    if (v4 === null) return null;
    ip = `${ip.slice(0, lastColon)}:${((v4 >>> 16) & 0xffff).toString(16)}:${(v4 & 0xffff).toString(16)}`;
  }
  const halves = ip.split("::");
  if (halves.length > 2) return null;
  const left = halves[0] ? halves[0].split(":") : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const missing = 8 - (left.length + right.length);
  if ((halves.length === 1 && missing !== 0) || (halves.length === 2 && missing < 0)) return null;
  const groups = [...left, ...Array(Math.max(0, missing)).fill("0"), ...right];
  if (groups.length !== 8) return null;
  const bytes = Buffer.alloc(16);
  for (let i = 0; i < 8; i++) {
    if (!/^[0-9a-f]{1,4}$/.test(groups[i])) return null;
    bytes.writeUInt16BE(parseInt(groups[i], 16), i * 2);
  }
  return bytes;
}

export function isBlockedIp(rawIp) {
  if (typeof rawIp !== "string" || !rawIp) return true;
  const ip = rawIp.split("%")[0].replace(/^\[|\]$/g, "").toLowerCase();
  const ver = net.isIP(ip);
  if (ver === 4) {
    const n = ipv4ToInt(ip);
    if (n === null) return true;
    // 0.0.0.0/8, 10/8, 100.64/10, 127/8, 169.254/16, 172.16/12, 192.0.0/24, 192.0.2/24, 192.168/16,
    // 198.18/15, 198.51.100/24, 203.0.113/24, 224/4 (multicast), 240/4 (reserved/broadcast)
    const a = n >>> 24;
    const b = (n >>> 16) & 255;
    const c = (n >>> 8) & 255;
    if (a === 0 || a === 10 || a === 127) return true;
    if (a === 100 && b >= 64 && b <= 127) return true;
    if (a === 169 && b === 254) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    if (a === 192 && b === 0 && (c === 0 || c === 2)) return true;
    if (a === 198 && (b === 18 || b === 19)) return true;
    if (a === 198 && b === 51 && c === 100) return true;
    if (a === 203 && b === 0 && c === 113) return true;
    if (a >= 224) return true;
    return false;
  }
  if (ver === 6) {
    const b = parseIpv6Bytes(ip);
    if (!b) return true;
    const h0 = b.readUInt16BE(0);
    const h1 = b.readUInt16BE(2);
    const allZeroPrefix12 = b.subarray(0, 12).every((x) => x === 0);
    // :: (unspecified), ::1 (loopback), ::a.b.c.d (IPv4-compatible)
    if (allZeroPrefix12) return true;
    // ::ffff:a.b.c.d (IPv4-mapped) & ::ffff:0:a.b.c.d (IPv4-translated RFC 2765)
    const isV4Mapped = b.subarray(0, 10).every((x) => x === 0) && b[10] === 0xff && b[11] === 0xff;
    const isV4Translated = b.subarray(0, 8).every((x) => x === 0) && b[8] === 0xff && b[9] === 0xff && b[10] === 0 && b[11] === 0;
    if (isV4Mapped || isV4Translated) {
      return isBlockedIp(`${b[12]}.${b[13]}.${b[14]}.${b[15]}`);
    }
    // 64:ff9b::/96 & 64:ff9b:1::/48 (NAT64)
    if (h0 === 0x0064 && h1 === 0xff9b) return true;
    // 100::/64 (discard prefix)
    if (h0 === 0x0100 && h1 === 0 && b.readUInt32BE(4) === 0) return true;
    // 2001:db8::/32 (documentation), 2001::/32 (Teredo), 2002::/16 (6to4 embedding IPv4)
    if (h0 === 0x2001 && (h1 === 0x0db8 || h1 === 0x0000)) return true;
    if (h0 === 0x2002) return isBlockedIp(`${b[2]}.${b[3]}.${b[4]}.${b[5]}`);
    // fc00::/7 (ULA), fe80::/10 (link-local), fec0::/10 (deprecated site-local), ff00::/8 (multicast)
    if ((h0 & 0xfe00) === 0xfc00) return true;
    if ((h0 & 0xffc0) === 0xfe80) return true;
    if ((h0 & 0xffc0) === 0xfec0) return true;
    if ((h0 & 0xff00) === 0xff00) return true;
    return false;
  }
  return true;
}

export function validateExternalUrl(raw, { allowLoopback = false } = {}) {
  if (typeof raw !== "string" || !raw.trim() || raw.length > 2048) {
    throw new Error("invalid URL");
  }
  let u;
  try { u = new URL(raw.trim()); } catch { throw new Error("malformed URL"); }
  if (u.username || u.password) throw new Error("credentials in URL are not allowed");
  const isLoop = u.hostname === "127.0.0.1" || u.hostname === "[::1]" || u.hostname === "::1";
  if (u.protocol === "https:") {
    if (!allowLoopback && (u.hostname === "localhost" || u.hostname.endsWith(".localhost") || (net.isIP(u.hostname.replace(/^\[|\]$/g, "")) && isBlockedIp(u.hostname.replace(/^\[|\]$/g, ""))))) {
      throw new Error("blocked private or loopback host");
    }
    return u;
  }
  if (allowLoopback && u.protocol === "http:" && isLoop) return u;
  throw new Error("only https URLs are allowed");
}

/** HTTP(S) POST with connect-time DNS pinning against DNS rebinding / SSRF, no redirects, bounded response. */
export async function safePost(rawUrl, { headers = {}, body = Buffer.alloc(0), timeoutMs = DEFAULT_HTTP_TIMEOUT_MS, allowLoopback = false, retries = 1 } = {}) {
  const u = validateExternalUrl(rawUrl, { allowLoopback });
  const payload = Buffer.isBuffer(body) ? body : Buffer.from(String(body), "utf8");
  const isHttps = u.protocol === "https:";
  const mod = isHttps ? https : http;
  const lookup = (hostname, opts, cb) => {
    const callback = typeof opts === "function" ? opts : cb;
    const all = typeof opts === "object" && opts?.all;
    const bare = hostname.replace(/^\[|\]$/g, "");
    if (allowLoopback && (bare === "127.0.0.1" || bare === "::1")) {
      const fam = bare === "::1" ? 6 : 4;
      if (all) callback(null, [{ address: bare, family: fam }]);
      else callback(null, bare, fam);
      return;
    }
    dns.lookup(bare, { all: true, verbatim: true }, (err, addrs) => {
      if (err) { callback(err); return; }
      if (!Array.isArray(addrs) || !addrs.length) { callback(new Error("DNS returned no addresses")); return; }
      for (const a of addrs) {
        if (isBlockedIp(a.address)) {
          callback(new Error(`blocked resolved address for ${hostname}`));
          return;
        }
      }
      if (all) callback(null, addrs);
      else callback(null, addrs[0].address, addrs[0].family);
    });
  };

  const once = () => new Promise((resolve, reject) => {
    const req = mod.request({
      protocol: u.protocol,
      hostname: u.hostname,
      port: u.port || (isHttps ? 443 : 80),
      path: `${u.pathname}${u.search}`,
      method: "POST",
      headers: {
        Host: u.host,
        "Content-Length": String(payload.length),
        ...headers,
      },
      ...(isHttps ? { servername: net.isIP(u.hostname.replace(/^\[|\]$/g, "")) ? undefined : u.hostname } : {}),
      lookup,
      timeout: timeoutMs,
    }, (res) => {
      const status = res.statusCode ?? 0;
      if (status >= 300 && status < 400) {
        res.resume();
        reject(new Error(`redirects are not allowed (${status})`));
        return;
      }
      const chunks = [];
      let total = 0;
      let truncated = false;
      res.on("data", (chunk) => {
        if (truncated) return;
        if (total + chunk.length > MAX_RESPONSE_BYTES) {
          const take = chunk.subarray(0, MAX_RESPONSE_BYTES - total);
          if (take.length) chunks.push(take);
          total = MAX_RESPONSE_BYTES;
          truncated = true;
          res.destroy();
          return;
        }
        chunks.push(chunk);
        total += chunk.length;
      });
      res.on("close", () => {
        if (truncated) resolve({ status, headers: res.headers, body: Buffer.concat(chunks).toString("utf8") });
      });
      res.on("end", () => {
        if (!truncated) resolve({ status, headers: res.headers, body: Buffer.concat(chunks).toString("utf8") });
      });
      res.on("error", (err) => {
        if (!truncated) reject(err);
      });
    });
    req.on("timeout", () => req.destroy(new Error("request timed out")));
    req.on("error", reject);
    req.end(payload);
  });

  let lastErr = null;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      const r = await once();
      if (r.status >= 500 && attempt < retries) continue;
      return r;
    } catch (e) {
      lastErr = e;
      if (attempt >= retries || /blocked|not allowed|invalid|malformed/i.test(String(e?.message))) throw e;
    }
  }
  throw lastErr ?? new Error("request failed");
}

// ---- RFC 8292 VAPID ES256 & RFC 8291 aes128gcm ----

function uncompressedPubFromJwk(jwk) {
  if (!jwk || jwk.kty !== "EC" || jwk.crv !== "P-256" || typeof jwk.x !== "string" || typeof jwk.y !== "string") {
    throw new Error("invalid P-256 JWK");
  }
  const x = b64urlDecode(jwk.x);
  const y = b64urlDecode(jwk.y);
  if (x.length !== 32 || y.length !== 32) throw new Error("invalid P-256 coordinates");
  return Buffer.concat([Buffer.from([0x04]), x, y]);
}

export function generateVapidKeys(subject = DEFAULT_SUBJECT) {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ec", { namedCurve: "P-256" });
  const pubJwk = publicKey.export({ format: "jwk" });
  const privJwk = privateKey.export({ format: "jwk" });
  const publicKeyRaw = uncompressedPubFromJwk(pubJwk);
  return {
    subject,
    publicKey: b64urlEncode(publicKeyRaw),
    privateJwk: privJwk,
    publicJwk: pubJwk,
    createdAt: Date.now(),
  };
}

export function loadOrCreateVapidKeys(stateDir, subject = DEFAULT_SUBJECT) {
  ensurePrivateDir(stateDir);
  const filePath = path.join(stateDir, "vapid.json");
  const res = readJsonNoFollow(filePath);
  if (!res.missing) {
    const d = res.data;
    if (!d || typeof d !== "object" || typeof d.publicKey !== "string" || !d.privateJwk || !d.publicJwk) {
      throw new Error("vapid.json is corrupt; refusing to rotate keys automatically");
    }
    const raw = b64urlDecode(d.publicKey);
    if (raw.length !== 65 || raw[0] !== 0x04) {
      throw new Error("vapid.json has an invalid public key; refusing to rotate keys automatically");
    }
    // Validate private key can construct a real EC KeyObject matching publicKey
    const privObj = crypto.createPrivateKey({ key: d.privateJwk, format: "jwk" });
    const derivedPub = uncompressedPubFromJwk(crypto.createPublicKey(privObj).export({ format: "jwk" }));
    if (!crypto.timingSafeEqual(derivedPub, raw)) {
      throw new Error("vapid.json keypair mismatch; refusing to rotate keys automatically");
    }
    return {
      subject: typeof d.subject === "string" && d.subject.trim() ? d.subject.trim() : subject,
      publicKey: d.publicKey,
      privateJwk: d.privateJwk,
      publicJwk: d.publicJwk,
      createdAt: typeof d.createdAt === "number" ? d.createdAt : 0,
    };
  }
  const fresh = generateVapidKeys(subject);
  writeJsonAtomic(filePath, fresh);
  return fresh;
}

export function buildVapidHeaders(endpoint, vapid, nowSec = Math.floor(Date.now() / 1000)) {
  const u = new URL(endpoint);
  const header = b64urlEncode(JSON.stringify({ typ: "JWT", alg: "ES256" }));
  const claims = b64urlEncode(JSON.stringify({
    aud: u.origin,
    exp: nowSec + 12 * 3600,
    sub: vapid.subject || DEFAULT_SUBJECT,
  }));
  const signingInput = `${header}.${claims}`;
  const privKey = crypto.createPrivateKey({ key: vapid.privateJwk, format: "jwk" });
  const sig = crypto.sign("sha256", Buffer.from(signingInput, "utf8"), {
    key: privKey,
    dsaEncoding: "ieee-p1363",
  });
  const jwt = `${signingInput}.${b64urlEncode(sig)}`;
  return {
    Authorization: `vapid t=${jwt}, k=${vapid.publicKey}`,
  };
}

function webPushKeys(sharedSecret, authSecret, uaPublic, asPublic, salt) {
  const info = Buffer.concat([Buffer.from("WebPush: info\0"), uaPublic, asPublic]);
  const ikm = crypto.hkdfSync("sha256", sharedSecret, authSecret, info, 32);
  return {
    cek: crypto.hkdfSync("sha256", ikm, salt, "Content-Encoding: aes128gcm\0", 16),
    nonce: crypto.hkdfSync("sha256", ikm, salt, "Content-Encoding: nonce\0", 12),
  };
}

/** RFC 8291 (aes128gcm) content encryption. Optional ephemeral/salt args allow deterministic vector tests. */
export function encryptWebPushPayload(plaintext, subscriptionKeys, opts = {}) {
  const uaPublic = b64urlDecode(subscriptionKeys.p256dh);
  const authSecret = b64urlDecode(subscriptionKeys.auth);
  if (uaPublic.length !== 65 || uaPublic[0] !== 0x04) throw new Error("invalid subscriber p256dh key");
  if (authSecret.length !== 16) throw new Error("invalid subscriber auth secret");

  const salt = opts.salt ? Buffer.from(opts.salt) : crypto.randomBytes(16);
  if (salt.length !== 16) throw new Error("invalid salt length");

  const ecdh = crypto.createECDH("prime256v1");
  if (opts.ephemeralPrivateKey) ecdh.setPrivateKey(Buffer.from(opts.ephemeralPrivateKey));
  else ecdh.generateKeys();
  const asPublic = ecdh.getPublicKey(null, "uncompressed");
  const sharedSecret = ecdh.computeSecret(uaPublic);

  const { cek, nonce } = webPushKeys(sharedSecret, authSecret, uaPublic, asPublic, salt);

  const plainBuf = Buffer.isBuffer(plaintext) ? plaintext : Buffer.from(String(plaintext), "utf8");
  const padded = Buffer.concat([plainBuf, Buffer.from([0x02])]);
  const cipher = crypto.createCipheriv("aes-128-gcm", cek, nonce);
  const encrypted = Buffer.concat([cipher.update(padded), cipher.final(), cipher.getAuthTag()]);

  const rs = Buffer.alloc(4);
  rs.writeUInt32BE(4096, 0);
  const header = Buffer.concat([salt, rs, Buffer.from([asPublic.length]), asPublic]);
  return Buffer.concat([header, encrypted]);
}

/** RFC 8291 decryption helper (used by unit tests to prove interoperability). */
export function decryptWebPushPayload(ciphertext, uaPrivateKey, authSecretRaw) {
  const buf = Buffer.from(ciphertext);
  if (buf.length < 86 + 17) throw new Error("aes128gcm payload too short");
  const salt = buf.subarray(0, 16);
  const idlen = buf[20];
  if (idlen !== 65) throw new Error("unexpected keyid length");
  const asPublic = buf.subarray(21, 21 + 65);
  const body = buf.subarray(21 + 65);
  const enc = body.subarray(0, body.length - 16);
  const tag = body.subarray(body.length - 16);

  const ecdh = crypto.createECDH("prime256v1");
  ecdh.setPrivateKey(Buffer.from(uaPrivateKey));
  const uaPublic = ecdh.getPublicKey(null, "uncompressed");
  const sharedSecret = ecdh.computeSecret(asPublic);
  const authSecret = Buffer.isBuffer(authSecretRaw) ? authSecretRaw : b64urlDecode(authSecretRaw);

  const { cek, nonce } = webPushKeys(sharedSecret, authSecret, uaPublic, asPublic, salt);

  const decipher = crypto.createDecipheriv("aes-128-gcm", cek, nonce);
  decipher.setAuthTag(tag);
  const padded = Buffer.concat([decipher.update(enc), decipher.final()]);
  let end = padded.length - 1;
  while (end >= 0 && padded[end] === 0) end--;
  if (end < 0 || padded[end] !== 0x02) throw new Error("invalid aes128gcm padding delimiter");
  return padded.subarray(0, end);
}

// ---- Push Service & Watcher ----

function defaultConfig() {
  return {
    enabled: true,
    lang: "ko",
    kinds: { permission: true, question: true, done: true, error: false },
    mutedTargets: [],
    webhooks: [],
  };
}

function normalizeConfig(raw, allowLoopback = false) {
  const base = defaultConfig();
  if (!raw || typeof raw !== "object" || Array.isArray(raw)
    || (raw.enabled !== undefined && typeof raw.enabled !== "boolean")
    || (raw.kinds !== undefined && (!raw.kinds || typeof raw.kinds !== "object" || Array.isArray(raw.kinds)))
    || (raw.mutedTargets !== undefined && !Array.isArray(raw.mutedTargets))
    || (raw.webhooks !== undefined && !Array.isArray(raw.webhooks))) {
    throw new Error("invalid_prefs");
  }
  const out = {
    enabled: raw.enabled !== false,
    lang: VALID_LANGS.has(raw.lang) ? raw.lang : base.lang,
    kinds: { ...base.kinds },
    mutedTargets: [],
    webhooks: [],
  };
  if (raw.kinds && typeof raw.kinds === "object") {
    for (const k of ALERT_KINDS) {
      if (raw.kinds[k] !== undefined && typeof raw.kinds[k] !== "boolean") throw new Error("invalid_kind");
      if (typeof raw.kinds[k] === "boolean") out.kinds[k] = raw.kinds[k];
    }
  }
  if (Array.isArray(raw.mutedTargets)) {
    out.mutedTargets = [...new Set(raw.mutedTargets.filter((x) => typeof x === "string" && x.trim()).map((x) => x.trim().slice(0, 128)))].slice(0, 128);
  }
  if (Array.isArray(raw.webhooks) && raw.webhooks.length > 0) {
    throw new Error("webhooks_not_supported");
  }
  return out;
}

export function createPushService({
  stateDir = path.join(os.homedir(), ".omher", "remote"),
  subject = process.env.OMHER_VAPID_SUBJECT || DEFAULT_SUBJECT,
  allowLoopbackEndpoints = false,
  pushHosts = DEFAULT_PUSH_HOSTS,
  askDelayMs = DEFAULT_ASK_DELAY_MS,
  doneDelayMs = DEFAULT_DONE_DELAY_MS,
  doneMinTurnMs = DEFAULT_DONE_MIN_TURN_MS,
  unansweredFallbackMs = DEFAULT_UNANSWERED_FALLBACK_MS,
  transport = null,
  log = () => {},
} = {}) {
  let vapid = null;
  let vapidError = null;
  try {
    vapid = loadOrCreateVapidKeys(stateDir, subject);
  } catch {
    vapidError = "vapid_unavailable";
    log("push VAPID key unavailable");
  }

  const subFile = path.join(stateDir, "push-subscriptions.json");
  const retiredFile = path.join(stateDir, "push-retired.json");
  const recoveryFile = path.join(stateDir, "push-retired-recovery.json");
  const deliveryFile = path.join(stateDir, "push-delivery.json");
  const configFile = path.join(stateDir, "push-config.json");
  const consumedFile = path.join(stateDir, "push-consumed.json");

  let stateError = false;
  function checkedLoad(file, fallback, check, critical = true) {
    if (!vapid) return fallback;
    try {
      const row = readJsonNoFollow(file);
      if (row.missing) return fallback;
      return check(row.data);
    } catch {
      if (critical) stateError = true;
      log("push state unavailable", path.basename(file));
      return fallback;
    }
  }

  function endpointUrl(value) {
    const u = validateExternalUrl(value, { allowLoopback: allowLoopbackEndpoints });
    if (pushHosts && !(allowLoopbackEndpoints && u.protocol === "http:") && !pushHostAllowed(pushHosts, u.hostname)) {
      throw new Error("push_host_not_allowed");
    }
    u.hash = "";
    return u.href;
  }

  function checkedSubscriber(sub) {
    const endpoint = endpointUrl(sub?.endpoint);
    const pub = b64urlDecode(sub?.keys?.p256dh);
    if (pub.length !== 65 || pub[0] !== 4 || b64urlDecode(sub.keys.auth).length !== 16) {
      throw new Error("invalid_keys");
    }
    crypto.ECDH.convertKey(pub, "prime256v1");
    return { endpoint, endpointHash: sha256Hex(endpoint), keys: { p256dh: sub.keys.p256dh, auth: sub.keys.auth } };
  }

  function checkedRetirements(rows) {
    if (!Array.isArray(rows) || !rows.every((h) => typeof h === "string" && /^[0-9a-f]{64}$/.test(h))) {
      throw new Error("invalid retired endpoints");
    }
    if (rows.length > MAX_RETIRED) throw new Error("retirement ledger exceeds capacity");
    return rows;
  }
  let retired = [...new Set([
    ...checkedLoad(retiredFile, [], checkedRetirements),
    ...checkedLoad(recoveryFile, [], checkedRetirements),
  ])];
  if (retired.length > MAX_RETIRED) stateError = true;
  const isRetired = (raw, canonical) => retired.includes(sha256Hex(raw)) || retired.includes(sha256Hex(canonical));
  let subscriptions = checkedLoad(subFile, [], (rows) => {
    if (!Array.isArray(rows) || rows.length > MAX_SUBSCRIPTIONS) throw new Error("invalid subscriptions");
    const unique = new Map();
    for (const row of rows) {
      const sub = checkedSubscriber(row);
      if (!isRetired(row.endpoint, sub.endpoint)) unique.set(sub.endpoint, {
        ...row, ...sub, details: row.details === true, deviceRevision: crypto.randomUUID(),
      });
    }
    if (retired.length + unique.size > MAX_RETIRED) throw new Error("cannot reserve retirement space");
    return [...unique.values()];
  });
  let deliveries = checkedLoad(deliveryFile, [], (rows) => rows.slice(-MAX_DELIVERIES), false);
  let revision = crypto.randomUUID();
  let config = checkedLoad(configFile, defaultConfig(), (raw) => normalizeConfig(raw, allowLoopbackEndpoints));

  const actionSecret = crypto.createHash("sha256")
    .update(vapid?.privateJwk?.d || crypto.randomBytes(32).toString("hex"))
    .update(":omher-push-action-v1")
    .digest();

  // jti -> exp of action tokens already used, kept on disk so a restart inside their TTL cannot replay one.
  const consumedActionIds = (() => {
    const raw = checkedLoad(consumedFile, [], (rows) => rows);
    const now = Date.now();
    const ok = Array.isArray(raw) ? raw.filter((e) => Array.isArray(e) && typeof e[0] === "string" && typeof e[1] === "number" && e[1] >= now) : [];
    return new Map(ok.slice(-MAX_CONSUMED_TOKENS));
  })();
  const pendingTimers = new Map(); // tag -> { timer, note }
  const inflightDispatches = new Map(); // tag -> { cancelled: boolean }
  const sentNotifications = new Map(); // tag -> { note, sentAt, fallbackTimer }
  const livePrompts = new Map();
  const settledPrompts = new Map();
  let stopped = false;
  const focusClients = new Map(); // clientId -> { bot, session, focused, updatedAt }
  const turnStarts = new Map(); // chatKey -> ts
  const MAX_TRACKED_MAPS = 256;

  const pruneBoundedMap = (map, maxSize, onDelete = null) => {
    while (map.size > maxSize) {
      const oldestKey = map.keys().next().value;
      const val = map.get(oldestKey);
      map.delete(oldestKey);
      if (onDelete) onDelete(val);
    }
  };

  let bridgeCall = null; // async (op, params) => result

  const watchListeners = new Set();
  const watchEnabled = () => !stopped && !stateError && !!vapid && config.enabled
    && Object.values(config.kinds).some(Boolean)
    && subscriptions.length > 0;
  let watching = watchEnabled();
  function updateWatch() {
    const next = watchEnabled();
    if (next === watching) return;
    watching = next;
    for (const listener of watchListeners) listener(next);
  }
  function onWatchChange(listener) {
    watchListeners.add(listener);
    return () => watchListeners.delete(listener);
  }

  function saveSubs(next) {
    writeJsonAtomic(subFile, next);
    subscriptions = next;
    updateWatch();
  }
  // A crash between the two replacements must still leave the device retired.
  function persistRetired() {
    let journaled = false;
    try {
      writeJsonAtomic(recoveryFile, retired);
      journaled = true;
    } catch { log("push retirement recovery file unavailable"); }
    try {
      writeJsonAtomic(retiredFile, retired);
    } catch {
      stateError = true;
      return journaled;
    }
    if (journaled) {
      try { fs.unlinkSync(recoveryFile); } catch { /* merged again on restart */ }
    }
    return true;
  }
  const persistDeliveries = () => writeJsonAtomic(deliveryFile, deliveries.slice(-MAX_DELIVERIES));
  const persistConsumed = () => {
    try { writeJsonAtomic(consumedFile, [...consumedActionIds]); } catch { log("push token history unavailable"); }
  };

  const recordDelivery = (entry) => {
    deliveries.push({ ts: Date.now(), channel: entry.channel, ok: entry.ok, status: entry.status });
    if (deliveries.length > MAX_DELIVERIES) deliveries = deliveries.slice(-MAX_DELIVERIES);
    try { persistDeliveries(); } catch { /* best-effort diagnostics */ }
  };

  // Whether a record on disk holds every hash in `retired`.
  let retiredSaved = true;
  function retireEndpoint(endpoint) {
    const h = sha256Hex(endpoint);
    if (!retired.includes(h)) {
      retired = [...retired, h];
      retiredSaved = false;
    }
    if (!retiredSaved) {
      retiredSaved = persistRetired();
      if (!retiredSaved) {
        // Keep the last known subscription on disk when neither record could be saved.
        updateWatch();
        log("push retirement could not be persisted");
        return false;
      }
    }
    const before = subscriptions.length;
    subscriptions = subscriptions.filter((s) => s.endpoint !== endpoint);
    if (subscriptions.length !== before) {
      try { saveSubs(subscriptions); } catch { stateError = true; }
    }
    updateWatch();
    if (stateError) log("push retirement could not be persisted");
    return true;
  }

  const postFn = transport ?? ((url, opts) => safePost(url, { ...opts, allowLoopback: allowLoopbackEndpoints }));

  function mintActionToken({ sub, promptKey, allowedActions }) {
    const jti = crypto.randomBytes(12).toString("hex");
    const prompt = livePrompts.get(promptKey);
    if (!prompt || !sub?.details || !subscriptions.includes(sub)) return null;
    const exp = Math.min(Date.now() + ACTION_TOKEN_TTL_MS, prompt.deadline);
    const payload = b64urlEncode(JSON.stringify({ jti, eh: sub.endpointHash, rev: sub.deviceRevision, pk: promptKey, tag: prompt.tag, acts: allowedActions, exp }));
    const mac = b64urlEncode(crypto.createHmac("sha256", actionSecret).update(payload).digest());
    return `${payload}.${mac}`;
  }

  function verifyActionToken(token, action) {
    if (typeof token !== "string" || !token.includes(".")) return null;
    const parts = token.split(".");
    if (parts.length !== 2) return null;
    const [payloadB64, sigB64] = parts;
    const expected = b64urlEncode(crypto.createHmac("sha256", actionSecret).update(payloadB64).digest());
    if (!timingSafeStr(sigB64, expected)) return null;
    let claims;
    try { claims = JSON.parse(b64urlDecode(payloadB64).toString("utf8")); } catch { return null; }
    if (!claims || typeof claims.jti !== "string" || typeof claims.pk !== "string" || typeof claims.exp !== "number") return null;
    const now = Date.now();
    if (claims.exp <= now || typeof claims.tag !== "string") return null;
    for (const [k, exp] of consumedActionIds) if (exp < now) consumedActionIds.delete(k);
    if (consumedActionIds.has(claims.jti)) return null;
    if (typeof claims.eh !== "string" || retired.includes(claims.eh) ||
      !subscriptions.some(s => s.endpointHash === claims.eh && s.details && s.deviceRevision === claims.rev)) {
      return null;
    }
    if (!Array.isArray(claims.acts) || !claims.acts.includes(action)) return null;
    return claims;
  }

  function consumeActionToken(claims) {
    consumedActionIds.set(claims.jti, claims.exp);
    while (consumedActionIds.size > MAX_CONSUMED_TOKENS) {
      consumedActionIds.delete(consumedActionIds.keys().next().value);
    }
    persistConsumed();
  }

  function releaseActionToken(claims) {
    if (consumedActionIds.delete(claims.jti)) persistConsumed();
  }

  function isTargetMuted(bot, session) {
    if (!config.mutedTargets.length) return false;
    const set = new Set(config.mutedTargets);
    return (bot && set.has(`bot:${bot}`)) || (session && set.has(`session:${session}`)) || (bot && set.has(bot));
  }

  function isTargetFocused(bot, session) {
    const now = Date.now();
    for (const [id, st] of focusClients) {
      if (now - st.updatedAt > 90_000) { focusClients.delete(id); continue; }
      if (!st.focused) continue;
      if (session && st.session === session && st.bot === (bot || "")) return true;
      if (bot && !session && st.bot === bot && !st.session) return true;
    }
    return false;
  }

  function openAskCount() {
    return livePrompts.size;
  }

  function device(sub) {
    if (stateError || !vapid) return;
    try {
      const { endpoint, keys } = checkedSubscriber(sub);
      return subscriptions.find(s => s.endpoint === endpoint && s.keys.auth === keys.auth && s.keys.p256dh === keys.p256dh);
    } catch { return; }
  }

  function deviceStatus(sub) {
    const current = device(sub);
    return current
      ? { registered: true, details: current.details, deviceRevision: current.deviceRevision }
      : { registered: false };
  }

  function setDeviceDetails(sub) {
    if (stateError) return { ok: false, status: 503, error: "state_unavailable" };
    const prior = device(sub);
    if (!prior || prior.deviceRevision !== sub.deviceRevision) return { ok: false, status: 409, error: "prefs_changed" };
    if (typeof sub.details !== "boolean") return { ok: false, status: 400, error: "invalid_prefs" };
    const next = { ...prior, details: sub.details, deviceRevision: crypto.randomUUID(), updatedAt: Date.now() };
    saveSubs(subscriptions.map(s => s === prior ? next : s));
    return { ok: true, status: 200, ...deviceStatus(sub) };
  }

  function subscribe(sub) {
    if (vapidError || !vapid) {
      return { ok: false, status: 503, error: "vapid_corrupt", message: vapidError || "VAPID unavailable" };
    }
    if (stateError) return { ok: false, status: 503, error: "state_unavailable" };
    let checked;
    try {
      checked = checkedSubscriber(sub);
    } catch (e) {
      return { ok: false, status: 400, error: e.message === "push_host_not_allowed" ? e.message : "invalid_subscription" };
    }
    if (isRetired(sub.endpoint, checked.endpoint)) return { ok: false, status: 409, error: "retired_endpoint" };
    const prior = subscriptions.find((s) => s.endpoint === checked.endpoint);
    if (!prior && (subscriptions.length >= MAX_SUBSCRIPTIONS || retired.length + subscriptions.length >= MAX_RETIRED)) {
      return { ok: false, status: 409, error: "subscription_limit" };
    }
    const now = Date.now();
    const same = prior && prior.keys.p256dh === checked.keys.p256dh && prior.keys.auth === checked.keys.auth;
    const next = {
      ...checked,
      details: same ? prior.details : false,
      deviceRevision: same ? prior.deviceRevision : crypto.randomUUID(),
      lang: VALID_LANGS.has(sub.lang) ? sub.lang : config.lang,
      createdAt: same ? prior.createdAt : now,
      updatedAt: now,
      lastSuccessAt: same ? prior.lastSuccessAt : 0,
    };
    saveSubs([...subscriptions.filter((s) => s !== prior), next]);
    return { ok: true, status: 200, count: subscriptions.length };
  }

  function unsubscribe(endpoint, { retire = true } = {}) {
    if (stateError) return { ok: false, status: 503, error: "state_unavailable" };
    let canonical;
    try { canonical = endpointUrl(endpoint); }
    catch { return { ok: false, status: 400, error: "invalid_endpoint" }; }
    if (!subscriptions.some(s => s.endpoint === canonical)) return { ok: true, status: 200, count: subscriptions.length };
    if (retire) retireEndpoint(canonical);
    else saveSubs(subscriptions.filter((s) => s.endpoint !== canonical));
    if (stateError) return { ok: false, status: 503, error: "state_unavailable" };
    return { ok: true, status: 200, count: subscriptions.length };
  }

  function updateFocus({ clientId = "default", bot = "", session = "", focused = false, sequence } = {}) {
    const id = String(clientId || "default").slice(0, 64);
    const previous = focusClients.get(id);
    const ordered = Number.isSafeInteger(sequence) && sequence > 0;
    if (previous?.sequence && (!ordered || sequence <= previous.sequence)) return { ok: true };
    focusClients.set(id, {
      sequence: ordered ? sequence : 0,
      bot: typeof bot === "string" ? bot.slice(0, 128) : "",
      session: typeof session === "string" ? session.slice(0, 128) : "",
      focused: focused === true,
      updatedAt: Date.now(),
    });
    pruneBoundedMap(focusClients, MAX_TRACKED_MAPS);
    return { ok: true };
  }

  function getPrefs() {
    return {
      ...config,
      revision,
      kinds: { ...config.kinds },
      mutedTargets: [...config.mutedTargets],
      webhooks: config.webhooks.map(({ id, kind, enabled, url }) => ({ id, kind, enabled, origin: new URL(url).origin })),
    };
  }

  function setPrefs(patch) {
    if (stateError || !vapid) throw new Error("state_unavailable");
    if (patch?.revision !== undefined && patch.revision !== revision) throw new Error("prefs_changed");
    const next = { ...config, ...patch };
    if (patch?.kinds) next.kinds = { ...config.kinds, ...patch.kinds };
    if (Array.isArray(patch?.webhooks)) {
      next.webhooks = patch.webhooks.map((w) => {
        if (typeof w?.url === "string") return w;
        const prior = config.webhooks.find((hook) => hook.id === w?.id);
        if (!prior) throw new Error("unknown_webhook");
        return { ...prior, enabled: w.enabled ?? prior.enabled };
      });
    }
    const checked = normalizeConfig(next, allowLoopbackEndpoints);
    writeJsonAtomic(configFile, checked);
    config = checked;
    revision = crypto.randomUUID();
    updateWatch();
    return getPrefs();
  }

  function getHealth() {
    return {
      vapidOk: !vapidError && Boolean(vapid),
      vapidError,
      stateError,
      publicKey: vapid?.publicKey || null,
      subscriptionCount: subscriptions.length,
      retiredCount: retired.length,
      openAsks: openAskCount(),
      recentDeliveries: deliveries.slice(-10).filter((d) => d && typeof d === "object").map(({ ts, ok, status }) => ({
        ts: Number(ts), channel: "webpush", ok: ok === true, status: Number(status),
      })),
    };
  }

  async function sendWebPushRaw(sub, payloadObj, ttl = 120) {
    if (!vapid || vapidError) return { ok: false, status: 503, error: vapidError || "vapid_unavailable" };
    if (stateError) return { ok: false, status: 503, error: "state_unavailable" };
    try {
      const plaintext = Buffer.from(JSON.stringify(payloadObj), "utf8");
      const encrypted = encryptWebPushPayload(plaintext, sub.keys);
      const vapidHeaders = buildVapidHeaders(sub.endpoint, vapid);
      const res = await postFn(sub.endpoint, {
        headers: {
          ...vapidHeaders,
          "Content-Type": "application/octet-stream",
          "Content-Encoding": "aes128gcm",
          TTL: String(ttl),
          Urgency: payloadObj.type === "close-notification" ? "normal" : "high",
        },
        body: encrypted,
      });
      if (res.status === 404 || res.status === 410) {
        const current = subscriptions.find(s => s.endpoint === sub.endpoint);
        const result = {
          ok: false,
          status: res.status,
          retired: !!current && current.deviceRevision === sub.deviceRevision && retireEndpoint(sub.endpoint),
        };
        recordDelivery({ channel: "webpush", ...result, tag: payloadObj.tag || "" });
        return result;
      }
      const ok = res.status >= 200 && res.status < 300;
      if (ok) {
        const current = subscriptions.find(s => s.deviceRevision === sub.deviceRevision);
        if (current) current.lastSuccessAt = Date.now();
        try { saveSubs(subscriptions); } catch { log("push last success time unavailable"); }
      }
      recordDelivery({ channel: "webpush", ok, status: res.status, tag: payloadObj.tag || "" });
      return { ok, status: res.status };
    } catch (e) {
      recordDelivery({ channel: "webpush", ok: false, status: 0 });
      return { ok: false, status: 0, error: "delivery_failed" };
    }
  }

  async function dispatchNotification(note) {
    const tag = note.tag || `omher:${Date.now()}`;
    const inflight = { cancelled: false };
    inflightDispatches.set(tag, inflight);
    const currentSubs = [...subscriptions];
    const results = await Promise.all(currentSubs.map((sub) => {
      const lang = VALID_LANGS.has(sub.lang) ? sub.lang : config.lang;
      const localized = localizeNote(sub.details || note.test ? note : {
        kind: note.kind, who: "omher",
      }, lang);
      const actions = [];
      let actionToken = null;
      if (sub.details && note.promptKey && Array.isArray(note.actions) && note.actions.length) {
        for (const a of note.actions) {
          actions.push({ action: a.id, title: a.localizedTitle ? a.localizedTitle(lang) : a.title });
        }
        actionToken = mintActionToken({
          sub,
          promptKey: note.promptKey,
          allowedActions: note.actions.map((a) => a.id),
        });
      }
      const payload = {
        type: "notification",
        kind: note.kind,
        title: localized.title,
        body: localized.body,
        tag,
        url: note.url || "/",
        bot: note.bot || "",
        session: note.session || "",
        promptKey: note.promptKey || "",
        badgeCount: openAskCount(),
        ...(actionToken ? { actions, actionToken } : {}),
      };
      return sendWebPushRaw(sub, payload);
    }));
    const webhookResults = [];
    if (inflightDispatches.get(tag) === inflight) inflightDispatches.delete(tag);
    const prev = sentNotifications.get(tag);
    if (prev?.fallbackTimer) clearTimeout(prev.fallbackTimer);
    if (stopped) return { delivered: 0, webpush: results, webhooks: webhookResults };
    if (inflight.cancelled) {
      sentNotifications.delete(tag);
      const subsAfter = [...subscriptions];
      await Promise.all(subsAfter.map((sub) => sendWebPushRaw(sub, {
        type: "close-notification",
        tag,
        badgeCount: openAskCount(),
      }, 60)));
    } else if (note.promptKey) {
      sentNotifications.set(tag, { note, sentAt: Date.now(), fallbackTimer: null });
      pruneBoundedMap(sentNotifications, MAX_TRACKED_MAPS, (v) => v?.fallbackTimer && clearTimeout(v.fallbackTimer));
    }
    const delivered = results.filter((r) => r.ok).length + webhookResults.filter((r) => r.ok).length;
    return { delivered, webpush: results, webhooks: webhookResults };
  }

  async function dismissNotification(tag) {
    const pending = pendingTimers.get(tag);
    if (pending) {
      clearTimeout(pending.timer);
      pendingTimers.delete(tag);
    }
    const inflight = inflightDispatches.get(tag);
    if (inflight) {
      inflight.cancelled = true;
    }
    const sent = sentNotifications.get(tag);
    if (sent) {
      if (sent.fallbackTimer) clearTimeout(sent.fallbackTimer);
      sentNotifications.delete(tag);
      if (sent.sentAt > 0) {
        const currentSubs = [...subscriptions];
        await Promise.all(currentSubs.map((sub) => sendWebPushRaw(sub, {
          type: "close-notification",
          tag,
          badgeCount: openAskCount(),
        }, 60)));
      }
    }
  }

  function localizeNote(note, lang) {
    const c = COPY[VALID_LANGS.has(lang) ? lang : "en"];
    if (note.rawTitle) return { ...note, title: note.rawTitle, body: note.rawBody || "" };
    const who = note.who || note.bot || "omher";
    if (note.kind === "permission") return { ...note, title: c.permissionTitle(who), body: note.body || c.waiting };
    if (note.kind === "question") return { ...note, title: c.questionTitle(who), body: note.body || c.waiting };
    if (note.kind === "error") return { ...note, title: c.errorTitle(who), body: note.body || c.failed };
    return { ...note, title: c.doneTitle(who), body: note.body || c.finished };
  }

  function enabledFor(note) {
    return !stopped && !stateError && vapid && config.enabled && config.kinds[note.kind] !== false
      && !isTargetMuted(note.bot, note.session);
  }

  function scheduleNotification(note, delayMs) {
    if (!enabledFor(note)) return;
    const tag = note.tag;
    const existing = pendingTimers.get(tag);
    if (existing) clearTimeout(existing.timer);
    const fire = async () => {
      pendingTimers.delete(tag);
      if (!enabledFor(note) || (note.promptKey && livePrompts.get(note.promptKey)?.tag !== note.tag)) return;
      if (isTargetFocused(note.bot, note.session)) {
        if ((note.kind === "permission" || note.kind === "question") && note.promptKey && unansweredFallbackMs > 0) {
          const prevSent = sentNotifications.get(tag);
          if (prevSent?.fallbackTimer) clearTimeout(prevSent.fallbackTimer);
          const fb = setTimeout(() => {
            if (enabledFor(note) && livePrompts.get(note.promptKey)?.tag === note.tag) void dispatchNotification(note);
          }, unansweredFallbackMs);
          fb.unref?.();
          sentNotifications.set(tag, { note, sentAt: 0, fallbackTimer: fb });
          pruneBoundedMap(sentNotifications, MAX_TRACKED_MAPS, (v) => v?.fallbackTimer && clearTimeout(v.fallbackTimer));
        }
        return;
      }
      await dispatchNotification(note);
    };
    if (delayMs <= 0) {
      void fire();
    } else {
      const timer = setTimeout(() => void fire(), delayMs);
      timer.unref?.();
      pendingTimers.set(tag, { timer, note });
      pruneBoundedMap(pendingTimers, MAX_TRACKED_MAPS, (entry) => clearTimeout(entry.timer));
    }
  }

  async function sendTestPush() {
    if (stateError || !vapid) return { delivered: 0, webpush: [], webhooks: [] };
    const c = COPY[config.lang] || COPY.en;
    return dispatchNotification({
      kind: "done",
      tag: `omher:test:${Date.now()}`,
      test: true,
      rawTitle: c.testTitle,
      rawBody: c.testBody,
      url: "/",
    });
  }

  function forgetPrompt(key, prompt, settled = false) {
    if (livePrompts.get(key) !== prompt) return;
    if (prompt.timer) clearTimeout(prompt.timer);
    livePrompts.delete(key);
    if (settled || prompt.inflight) rememberClosed(key);
    return dismissNotification(prompt.tag);
  }

  function endPrompts(matches, settled = false) {
    for (const [key, prompt] of livePrompts) {
      if (matches(prompt)) void forgetPrompt(key, prompt, settled);
    }
  }

  const occurrence = (type, bot, session, id) => sha256Hex(JSON.stringify([type, bot, session, id]));
  const chatUrl = (bot, session) => "/?omherBot=" + encodeURIComponent(bot)
    + (session ? "&omherFolder=" + encodeURIComponent(session) : "");

  function rememberClosed(key) {
    settledPrompts.set(key, true);
    pruneBoundedMap(settledPrompts, 4096);
  }

  function shortenExpiry(key, prompt, deadline) {
    if (deadline >= prompt.deadline) return;
    if (prompt.timer) clearTimeout(prompt.timer);
    prompt.deadline = deadline;
    const wait = deadline - Date.now();
    if (wait <= 0) return void forgetPrompt(key, prompt, true);
    prompt.timer = setTimeout(() => void forgetPrompt(key, prompt, true), wait);
    prompt.timer.unref?.();
  }

  const fitsBanner = (s, max) => typeof s === "string" && s.length > 0 && s.length <= max
    && s === s.trim() && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]|[^\S ]|  /u.test(s);

  function announcePrompt(ev, bot, session) {
    const approval = ev.event === "approval.request";
    const type = approval ? "approval" : "clarify";
    const requestId = ev.request_id;
    const promptKey = occurrence(type, bot, session, requestId);
    if (settledPrompts.has(promptKey)) return;
    const fingerprint = sha256Hex(JSON.stringify([ev.command, ev.title, ev.question, ev.choices, ev.multi_select, ev.questions, ev.jobs]));
    const prior = livePrompts.get(promptKey);
    const deadline = ev.timeout_s == null ? Infinity : Number.isFinite(ev.timeout_s) && ev.timeout_s > 0
      ? Date.now() + Math.min(Math.floor(ev.timeout_s * 1000), 0x7fffffff) : 0;
    if (prior) {
      if (prior.fingerprint !== fingerprint) void forgetPrompt(promptKey, prior, true);
      else shortenExpiry(promptKey, prior, deadline);
      return;
    }
    if (deadline <= Date.now()) return rememberClosed(promptKey);
    if (livePrompts.size >= MAX_TRACKED_MAPS) return;
    const tag = "ask:" + crypto.randomBytes(16).toString("hex");
    const choices = Array.isArray(ev.choices) ? ev.choices : [];
    // A card that lists jobs is allowed only on the card, where each one can be read and unticked. Its command names
    // the first job alone, so the banner says them all or nothing.
    const jobs = approval && Array.isArray(ev.jobs) && ev.jobs.length ? ev.jobs : null;
    const raw = jobs ? jobs.map((j) => j?.name).join(", ") : approval ? ev.command : ev.question;
    // a character that draws nothing could hide a part of a command; in a question it is only an emoji's
    const legible = fitsBanner(raw, 96) && fitsBanner(bot, 36) && !(approval && (/[\p{Default_Ignorable_Code_Point}\u2800]/u.test(raw) || HIDDEN_PART.test(raw) || HIDDEN_PART.test(ev.title ?? "")));
    const actions = [];
    const optionMap = new Map();
    if (legible && approval) {
      if (choices.includes("once") && !jobs) actions.push({ id: "once", localizedTitle: (l) => COPY[l].allow });
      if (choices.includes("deny")) actions.push({ id: "deny", localizedTitle: (l) => COPY[l].deny });
    } else if (legible && !approval && choices.length === 2 && !ev.multi_select && !Array.isArray(ev.questions)
      && choices.every(c => fitsBanner(c, 24))
      && choices[0].normalize("NFKC") !== choices[1].normalize("NFKC")) {
      choices.forEach((choice, i) => {
        const id = "opt" + i;
        actions.push({ id, title: choice });
        optionMap.set(id, choice);
      });
    }
    const prompt = {
      type, bot, session, requestId, tag, fingerprint, optionMap,
      choices: actions.map(a => a.id), deadline: Infinity,
    };
    livePrompts.set(promptKey, prompt);
    shortenExpiry(promptKey, prompt, deadline);
    scheduleNotification({
      kind: approval ? "permission" : "question",
      bot, session, tag, promptKey,
      body: legible ? raw : "",
      url: chatUrl(bot, session),
      actions,
    }, askDelayMs);
  }

  function handleBridgeEvent(ev) {
    if (stopped || !ev || typeof ev !== "object" || typeof ev.event !== "string") return;
    const bot = typeof ev.bot === "string" ? ev.bot : "";
    const session = typeof ev.session === "string" ? ev.session : "";
    const chatKey = JSON.stringify([bot, session]);
    if (bot && (ev.event === "bot.restarted" || ev.event === "bot.deleted"
      || ((ev.event === "bot.status" || ev.event === "bots.update") && ev.status === "offline"))) {
      endPrompts((p) => p.bot === bot);
      return;
    }
    if (ev.event === "thread.removed" && bot && typeof ev.thread === "string" && ev.thread) {
      endPrompts(p => p.bot === bot && p.session === ev.thread, true);
      turnStarts.delete(JSON.stringify([bot, ev.thread]));
      return;
    }
    if (ev.event === "accounts.quota" && typeof ev.cli === "string" && typeof ev.kind === "string") {
      const cli = ev.cli.slice(0, 32);
      const kind = ev.kind;
      if (kind === "switched") {
        const toLabel = String(ev.to_label || ev.to_account || "").slice(0, 64);
        scheduleNotification({
          kind: "done",
          rawTitle: `Quota switched (${cli})`,
          rawBody: toLabel ? `New sessions now use ${toLabel}.` : `Switched to a healthier ${cli} account.`,
          tag: `quota:${cli}:switched`,
          url: "/?omherPage=accounts",
        }, 0);
      } else if (kind === "reset_ready") {
        const label = String(ev.label || ev.account || "").slice(0, 64);
        scheduleNotification({
          kind: "done",
          rawTitle: `Quota reset ready (${cli})`,
          rawBody: label ? `${label} quota has reset and is ready to resume.` : `${cli} quota has reset.`,
          tag: `quota:${cli}:reset`,
          url: "/?omherPage=home",
        }, 0);
      } else if (kind === "limited") {
        const label = String(ev.label || ev.account || "").slice(0, 64);
        scheduleNotification({
          kind: "error",
          rawTitle: `Quota limit reached (${cli})`,
          rawBody: label ? `${label} hit its usage limit.` : `${cli} hit its usage limit.`,
          tag: `quota:${cli}:limited`,
          url: "/?omherPage=home",
        }, 0);
      }
      return;
    }
    if (ev.event === "turn.start") {
      turnStarts.set(chatKey, Date.now());
      pruneBoundedMap(turnStarts, MAX_TRACKED_MAPS);
      return;
    }
    if ((ev.event === "approval.request" || ev.event === "clarify.request") && bot
      && typeof ev.request_id === "string" && ev.request_id) {
      announcePrompt(ev, bot, session);
      return;
    }
    if (ev.event === "approval.resolved" || ev.event === "clarify.resolved" || ev.event === "prompt.expired") {
      const kind = ev.event.startsWith("approval") ? "approval" : ev.event.startsWith("clarify") ? "clarify" : "";
      const rid = typeof ev.request_id === "string" ? ev.request_id : "";
      if (bot && rid) {
        for (const type of kind ? [kind] : ["approval", "clarify"]) rememberClosed(occurrence(type, bot, session, rid));
      }
      endPrompts(p => p.bot === bot && p.session === session && (!rid || p.requestId === rid)
        && (!kind || p.type === kind), true);
      return;
    }
    if (ev.event === "turn.end" && bot) {
      const started = turnStarts.get(chatKey) || 0;
      turnStarts.delete(chatKey);
      endPrompts((p) => p.bot === bot && p.session === session, true);
      if (ev.outcome === "error") {
        scheduleNotification({
          kind: "error",
          bot, session,
          who: bot,
          body: "",
          tag: `${bot}:${session || "main"}:error`,
          url: chatUrl(bot, session),
        }, askDelayMs);
      } else if (ev.outcome === "done" && started > 0 && Date.now() - started >= doneMinTurnMs) {
        scheduleNotification({
          kind: "done",
          bot, session,
          who: bot,
          body: "",
          tag: `${bot}:${session || "main"}:done`,
          url: chatUrl(bot, session),
        }, doneDelayMs);
      }
    }
  }

  function handleTerminalState(link, info) {
    if (stopped || !link) return;
    const promptKey = `term:${link}`;
    const tag = `term:${link}:ask`;
    if (info?.waiting) {
      const kind = info.wait === "permission" ? "permission" : "question";
      if (!livePrompts.has(promptKey) && livePrompts.size < MAX_TRACKED_MAPS) {
        livePrompts.set(promptKey, {
          type: "terminal",
          session: link,
          tag,
          createdAt: Date.now(),
        });
        scheduleNotification({
          kind,
          session: link,
          who: info.name || link,
          body: "",
          tag,
          url: `/?omherSession=${encodeURIComponent(link)}`,
          promptKey,
          actions: [],
        }, askDelayMs);
      }
    } else if (livePrompts.has(promptKey)) {
      livePrompts.delete(promptKey);
      void dismissNotification(tag);
    }
  }

  async function answerPrompt({ promptKey, action, actionToken }) {
    if (typeof promptKey !== "string" || typeof action !== "string") {
      return { ok: false, status: 400, error: "bad_request" };
    }
    const tokenClaims = verifyActionToken(actionToken, action);
    if (!tokenClaims || tokenClaims.pk !== promptKey) {
      return { ok: false, status: 401, error: "invalid_action_token" };
    }
    const prompt = livePrompts.get(promptKey);
    if (!prompt || tokenClaims.tag !== prompt.tag || Date.now() >= prompt.deadline) {
      return { ok: false, status: 409, error: "stale_prompt" };
    }
    if (prompt.type === "terminal") {
      return { ok: false, status: 409, error: "open_terminal_required" };
    }
    if (!bridgeCall || stateError || stopped) {
      return { ok: false, status: 503, error: "bridge_unavailable" };
    }
    // One answer per prompt: a second POST while the first waits on the bridge is refused, so "once" and
    // "deny" can never both reach it.
    if (prompt.inflight) {
      return { ok: false, status: 409, error: "answer_in_flight" };
    }
    let op;
    let reply;
    if (prompt.type === "approval") {
      // Rule 11 once-only guard: push banners may ONLY send "once" or "deny", never "always" or "session".
      if (action !== "once" && action !== "deny") {
        return { ok: false, status: 400, error: "choice_not_once_only" };
      }
      if (!prompt.choices.includes(action)) {
        return { ok: false, status: 409, error: "stale_prompt" };
      }
      op = "approval.respond";
      reply = { choice: action };
    } else if (prompt.type === "clarify") {
      const answer = prompt.optionMap.get(action);
      if (typeof answer !== "string" || !answer) {
        return { ok: false, status: 409, error: "stale_prompt" };
      }
      op = "clarify.respond";
      reply = { answer };
    } else {
      return { ok: false, status: 409, error: "stale_prompt" };
    }
    prompt.inflight = true;
    consumeActionToken(tokenClaims);
    try {
      await bridgeCall(op, {
        bot: prompt.bot,
        ...(prompt.session ? { session: prompt.session } : {}),
        request_id: prompt.requestId,
        ...reply,
      });
    } catch (e) {
      if (e?.sent === false) {
        prompt.inflight = false;
        releaseActionToken(tokenClaims);
        return { ok: false, status: 503, error: "bridge_unavailable" };
      }
      await forgetPrompt(promptKey, prompt, true);
      if (e?.stale) return { ok: false, status: 409, error: "stale_prompt" };
      return { ok: false, status: 503, error: "answer_unconfirmed" };
    }
    await forgetPrompt(promptKey, prompt, true);
    return { ok: true, status: 200, dismissed: prompt.tag };
  }

  function setBridgeCaller(fn) {
    if (bridgeCall && bridgeCall !== fn) {
      endPrompts((p) => p.type !== "terminal");
      turnStarts.clear();
    }
    bridgeCall = typeof fn === "function" ? fn : null;
  }

  function close() {
    stopped = true;
    updateWatch();
    watchListeners.clear();
    bridgeCall = null;
    for (const { timer } of pendingTimers.values()) clearTimeout(timer);
    pendingTimers.clear();
    for (const { fallbackTimer } of sentNotifications.values()) if (fallbackTimer) clearTimeout(fallbackTimer);
    sentNotifications.clear();
    for (const prompt of livePrompts.values()) if (prompt.timer) clearTimeout(prompt.timer);
    livePrompts.clear();
    settledPrompts.clear();
  }

  return {
    getHealth,
    getPrefs,
    setPrefs,
    registered: sub => !!device(sub),
    deviceStatus,
    setDeviceDetails,
    subscribe,
    unsubscribe,
    updateFocus,
    sendTestPush,
    answerPrompt,
    handleBridgeEvent,
    handleTerminalState,
    dismissNotification,
    setBridgeCaller,
    watchEnabled,
    onWatchChange,
    close,
  };
}

// One recovery queue per bridge connection. A bot restart retires that bot's work, including
// replies already in flight. A foreground open shares the underlying resume at the bridge.
function recoverPushChats(sendReq, log) {
  const bots = new Map();
  const urgent = [], initial = [], running = [];
  let active = true;
  let busy = 0;
  let listing = false;
  let rescan = false;
  let retries = 0;
  let scanTimer = null;

  function pump() {
    while (active && busy < 4) {
      const job = urgent.shift() ?? initial.shift() ?? running.shift();
      if (!job) return;
      if (bots.get(job.state.bot) !== job.state) continue;
      busy++;
      void job.run().catch(() => retry(job.state)).finally(() => {
        busy--;
        pump();
      });
    }
  }

  function retry(state) {
    if (!active || bots.get(state.bot) !== state || state.timer) return;
    if (state.retries >= 3) {
      if (!state.warned) log("push recovery incomplete");
      state.warned = true;
      return;
    }
    state.timer = setTimeout(() => {
      state.timer = null;
      if (active && bots.get(state.bot) === state) schedule(state);
    }, [2000, 10000, 60000][state.retries++]);
    state.timer.unref?.();
  }

  async function restoreThreads(state) {
    const { bot } = state;
    const result = await sendReq("thread.list", { bot, watch_only: true });
    if (!active || bots.get(bot) !== state) return;
    if (result.watch_only !== true || !Array.isArray(result.threads)) {
      log("bridge lacks notification thread listing");
      return;
    }
    if (result.partial) retry(state);
    const targets = new Map();
    for (const row of result.threads) {
      const id = row?.thread;
      if (typeof id !== "string" || !id.trim() || state.threads.has(id) || state.removed.has(id)) continue;
      if (row.needs === true) targets.set(id, true);
      else if (row.running === true && !targets.has(id)) targets.set(id, false);
    }
    for (const [thread, waiting] of targets) {
      state.threads.add(thread);
      (waiting ? urgent : running).push({ state, run: async () => {
        if (state.removed.has(thread)) return;
        try {
          await sendReq("thread.open", { bot, thread, watch_only: true });
        } catch (e) {
          state.threads.delete(thread);
          if (!e.stale) retry(state);
        }
      } });
    }
  }

  function schedule(state) {
    if (!state.main) {
      state.main = true;
      initial.push({ state, run: async () => {
        try {
          await sendReq("chat.open", { bot: state.bot, existing_only: true });
        } catch (e) {
          if (!e.stale) {
            state.main = false;
            retry(state);
          }
        }
      } });
    }
    if (!state.listing) {
      state.listing = true;
      initial.push({ state, run: async () => {
        try { await restoreThreads(state); }
        finally { state.listing = false; }
      } });
    }
    pump();
  }

  function track(bot, online, restart = false) {
    if (typeof bot !== "string" || !bot) return;
    const prior = bots.get(bot);
    if (online && prior && !restart) return;
    if (prior?.timer) clearTimeout(prior.timer);
    const state = online ? { bot, threads: new Set(), removed: new Set(), retries: 0 } : null;
    bots.set(bot, state);
    if (state) schedule(state);
  }

  async function sync() {
    if (!active) return;
    if (listing) { rescan = true; return; }
    if (scanTimer) clearTimeout(scanTimer);
    listing = true;
    const before = new Map(bots);
    try {
      const answer = await sendReq("bots.list");
      if (!active) return;
      if (!Array.isArray(answer.bots)) throw new Error("invalid bot list");
      retries = 0;
      for (const b of answer.bots) {
        if (b?.name && bots.get(b.name) === before.get(b.name)) track(b.name, b.status !== "offline");
      }
    } catch {
      if (active && retries++ < 3) {
        scanTimer = setTimeout(sync, 5000);
        scanTimer.unref?.();
      } else if (active) log("push bot listing incomplete");
    } finally {
      listing = false;
      if (rescan) { rescan = false; void sync(); }
    }
  }

  void sync();
  return {
    handle({ event, bot, status, ok, thread }) {
      if (event === "bot.restarted") track(bot, ok !== false, true);
      else if (event === "bot.deleted") track(bot, false);
      else if (event === "bot.status" && (status === "offline" || status === "online")) track(bot, status === "online");
      else if (event === "bots.update") {
        if (bot) track(bot, status !== "offline");
        else void sync();
      } else if (event === "thread.removed" && typeof thread === "string") {
        const state = bots.get(bot);
        if (state?.listing || state?.threads.has(thread)) state.removed.add(thread);
      }
    },
    close() {
      active = false;
      if (scanTimer) clearTimeout(scanTimer);
      for (const state of bots.values()) if (state?.timer) clearTimeout(state.timer);
      bots.clear();
      urgent.length = initial.length = running.length = 0;
    },
  };
}

/** Connect only while at least one enabled channel can deliver notifications. */
export function startPushWatcher(options) {
  const { push } = options;
  let watcher = null;
  function setEnabled(on) {
    if (on && !watcher) watcher = watchBridge(options);
    if (!on && watcher) {
      watcher.close();
      watcher = null;
    }
  }
  const unsubscribe = push.onWatchChange(setEnabled);
  setEnabled(push.watchEnabled());
  return {
    close() {
      unsubscribe();
      setEnabled(false);
    },
  };
}

function watchBridge({ push, findBridge, relay, pollMs = 5000, log = () => {} }) {
  let stopped = false;
  let ws = null;
  let connecting = false;
  let pollingTerminals = false;
  let reconnectTimer = null;
  let pollTimer = null;
  let reqSeq = 1;
  const inflight = new Map();
  let recovery = null;
  const lastTermLinks = new Set();

  const sendReq = (op, params = {}) => new Promise((resolve, reject) => {
    if (!ws || ws.readyState !== 1) { reject(Object.assign(new Error("bridge not open"), { sent: false })); return; }
    const id = `pw-${reqSeq++}`;
    const timer = setTimeout(() => { inflight.delete(id); reject(new Error("bridge timeout")); }, 10_000);
    timer.unref?.();
    inflight.set(id, {
      timer,
      resolve: (v) => { clearTimeout(timer); resolve(v); },
      reject: (e) => { clearTimeout(timer); reject(e); },
    });
    try { ws.send(JSON.stringify({ ...params, id, op })); }
    catch {
      clearTimeout(timer);
      inflight.delete(id);
      reject(new Error("bridge write failed"));
    }
  });

  const scheduleReconnect = (ms = 3000) => {
    if (stopped || reconnectTimer) return;
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      void connectBridge();
    }, ms);
    reconnectTimer.unref?.();
  };

  const connectBridge = async () => {
    if (stopped || ws || connecting) return;
    connecting = true;
    let url;
    try { url = await findBridge(); } catch { connecting = false; scheduleReconnect(5000); return; }
    connecting = false;
    if (stopped || ws || typeof url !== "string" || !url.startsWith("ws://127.0.0.1:")) {
      scheduleReconnect(5000);
      return;
    }
    try {
      const sock = new WebSocket(url, { headers: { "X-Omher-Client": "phone" } });
      ws = sock;
      sock.onopen = () => {
        if (ws !== sock || stopped) return;
        push.setBridgeCaller(sendReq);
        recovery = recoverPushChats(sendReq, log);
      };
      sock.onmessage = (e) => {
        if (ws !== sock || stopped) return;
        let m;
        try { m = JSON.parse(String(e.data)); } catch { return; }
        if (!m || typeof m !== "object") return;
        if (typeof m.id === "string" && inflight.has(m.id)) {
          const q = inflight.get(m.id);
          inflight.delete(m.id);
          if (m.ok === true && m.result && typeof m.result === "object" && !Array.isArray(m.result)) q.resolve(m.result);
          else q.reject(Object.assign(new Error("bridge error"), {
            sent: true, stale: ["stale_prompt", "not_found", "expired"].includes(m.error?.code),
          }));
          return;
        }
        recovery?.handle(m);
        push.handleBridgeEvent(m);
      };
      const onClose = () => {
        if (ws !== sock) return;
        ws = null;
        push.setBridgeCaller(null);
        recovery?.close();
        recovery = null;
        for (const q of inflight.values()) q.reject(new Error("bridge closed"));
        inflight.clear();
        scheduleReconnect(3000);
      };
      sock.onclose = onClose;
      sock.onerror = (err) => {
        try { sock.close(); } catch (closeErr) { log("bridge socket close failed", String(closeErr?.message || closeErr)); }
        log("bridge socket error");
      };
    } catch (e) {
      log("push watcher connect error");
      ws = null;
      scheduleReconnect(5000);
    }
  };

  const pollTerminals = async () => {
    if (stopped || !relay || pollingTerminals) return;
    pollingTerminals = true;
    try {
      const sessions = await relay.invokeAsServer("remote_sessions", {}, 2000);
      if (stopped || !Array.isArray(sessions)) return;
      const seen = new Set();
      const asks = [];
      const byPty = new Map();
      for (const s of sessions) {
        if (!s || typeof s.link !== "string") continue;
        seen.add(s.link);
        if (typeof s.id === "number" && (s.agent === "claude" || s.agent === "codex")) {
          asks.push({ pty: s.id, agent: s.agent, list: true, ...(s.conv ? { conversation: s.conv } : {}) });
          byPty.set(s.id, s);
        }
      }
      for (const prev of lastTermLinks) {
        if (!seen.has(prev)) push.handleTerminalState(prev, { waiting: false });
      }
      lastTermLinks.clear();
      for (const k of seen) lastTermLinks.add(k);
      if (!asks.length) return;
      const states = await relay.invokeAsServer("agent_state", { asks }, 3000);
      if (!stopped && Array.isArray(states)) {
        for (const st of states) {
          const meta = typeof st?.pty === "number" ? byPty.get(st.pty) : null;
          if (!meta) continue;
          const link = meta.link;
          const wf = typeof st.waitingFor === "string" ? st.waitingFor.trim().toLowerCase() : "";
          const waitFromList = st.status === "waiting" && wf
            ? (wf.includes("perm") || wf.includes("approv") ? "permission" : "question")
            : null;
          const waitFromTail = st.tail?.question === true && st.tail?.turn === "open" ? "question" : null;
          const oscWaiting = st.oscState?.state === "waiting" || st.oscState?.rawState === "blocked";
          const waitFromOsc = oscWaiting
            ? (st.oscState?.kind === "permission" ? "permission" : "question")
            : null;
          const wait = waitFromList || waitFromOsc || waitFromTail;
          const waiting = Boolean(wait);
          const reason = (typeof st.oscState?.label === "string" && st.oscState.label) || (typeof st.waitingFor === "string" && st.waitingFor) || "";
          const folder = String(meta.cwd || "").split(/[\\/]/).filter(Boolean).pop() || meta.cwd || "";
          push.handleTerminalState(link, {
            waiting,
            wait: wait || "question",
            name: folder ? `${folder} · ${meta.agent}` : meta.agent,
            reason,
          });
        }
      }
    } catch { /* no host or agent_state not supported */ } finally {
      pollingTerminals = false;
    }
  };

  void connectBridge();
  if (pollMs > 0) {
    pollTimer = setInterval(() => void pollTerminals(), pollMs);
    pollTimer.unref?.();
  }

  return {
    close() {
      stopped = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pollTimer) clearInterval(pollTimer);
      recovery?.close();
      recovery = null;
      for (const link of lastTermLinks) push.handleTerminalState(link, { waiting: false });
      for (const q of inflight.values()) {
        clearTimeout(q.timer);
        q.reject(new Error("watcher closed"));
      }
      inflight.clear();
      const closing = ws;
      ws = null;
      try { closing?.close(); } catch (err) { log("watcher ws close failed", String(err?.message || err)); }
      push.setBridgeCaller(null);
    },
  };
}
