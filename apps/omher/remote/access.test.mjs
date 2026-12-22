import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { CERTS_FAILED_RETRY_MS, CERTS_RETRY_MS, createAccessVerifier } from "./access.mjs";
import { wsFrame } from "./relay.mjs";
import { startServer } from "./server.mjs";
import { GREETING_DRAFT_KEY, greetingOwnerScope, readGreetingSnapshot, saveGreetingDraft, saveGreetingReview } from "../src/home/firstReply.ts";
import { BridgeClient } from "../src/lib/bridge.ts";
import { createStore } from "../src/state/store.ts";

const TEAM = "team.cloudflareaccess.com";
const AUD = "a".repeat(64);
const NOW = 1_800_000_000_000;

// A team key pair, its JWKS, and tokens signed the way Access signs them.
const { privateKey, publicKey } = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const other = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = (key, kid) => ({ ...key.export({ format: "jwk" }), kid, alg: "RS256", use: "sig" });
const JWKS = { keys: [jwk(publicKey, "k1")] };
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
function token({ kid = "k1", alg = "RS256", key = privateKey, ...claims } = {}) {
  const body = { aud: [AUD], iss: `https://${TEAM}`, email: "owner@example.com", exp: NOW / 1000 + 600, iat: NOW / 1000, ...claims };
  const unsigned = b64({ alg, kid, typ: "JWT" }) + "." + b64(body);
  return unsigned + "." + crypto.sign("RSA-SHA256", Buffer.from(unsigned), key).toString("base64url");
}
const verifier = (opts = {}) => createAccessVerifier({ team: TEAM, aud: AUD, fetchCerts: async () => JWKS, now: () => NOW, ...opts });

describe("createAccessVerifier", () => {
  it("accepts a token Access signed for this application", async () => {
    expect((await verifier().verify(token())).email).toBe("owner@example.com");
    expect((await verifier().verify(token({ aud: AUD }))).email).toBe("owner@example.com"); // aud as a string
  });

  it("refuses a token that is missing, malformed, signed by another key, for another app or issuer, expired or early", async () => {
    const v = verifier();
    const cases = [
      [undefined, "no Access token"],
      ["", "no Access token"],
      ["a.b", "malformed token"],
      ["x.y.z", "malformed token"],
      [token({ alg: "HS256" }), "unexpected algorithm"],
      [token({ kid: "k2" }), "unknown signing key"],
      [token({ key: other.privateKey }), "bad signature"],
      [token({ aud: ["someone-else"] }), "wrong audience"],
      [token({ iss: "https://evil.cloudflareaccess.com" }), "wrong issuer"],
      [token({ exp: NOW / 1000 - 120 }), "expired"],
      [token({ exp: undefined }), "expired"],
      [token({ nbf: NOW / 1000 + 120 }), "not yet valid"],
    ];
    for (const [t, why] of cases) await expect(v.verify(t), String(why)).rejects.toThrow(why);
    // A changed payload under the original signature.
    const [h, , sig] = token().split(".");
    await expect(v.verify(`${h}.${b64({ aud: [AUD], iss: `https://${TEAM}`, exp: NOW / 1000 + 600, email: "x@evil" })}.${sig}`)).rejects.toThrow("bad signature");
  });

  it("fetches the team's keys again when a token names one it does not have, and once for concurrent requests", async () => {
    let fetches = 0;
    let jwks = { keys: [] };
    let t = NOW;
    const v = verifier({ fetchCerts: async () => { fetches++; return jwks; }, now: () => t });
    await expect(v.verify(token())).rejects.toThrow("unknown signing key");
    jwks = JWKS; // the team rotated in k1
    t += CERTS_RETRY_MS;
    await Promise.all([v.verify(token()), v.verify(token())]);
    expect(fetches).toBe(2);
    await v.verify(token());
    expect(fetches).toBe(2);
  });

  it("fetches again for an unknown key at most once every CERTS_RETRY_MS, however many tokens name one (NET-9)", async () => {
    let fetches = 0;
    let t = NOW;
    const v = verifier({ fetchCerts: async () => { fetches++; return JWKS; }, now: () => t });
    await v.verify(token());
    expect(fetches).toBe(1);
    for (let i = 0; i < 20; i++) await expect(v.verify(token({ kid: `random-${i}` }))).rejects.toThrow("unknown signing key");
    expect(fetches).toBe(1);
    t += CERTS_RETRY_MS;
    await expect(v.verify(token({ kid: "random-x" }))).rejects.toThrow("unknown signing key");
    await expect(v.verify(token({ kid: "random-y" }))).rejects.toThrow("unknown signing key");
    expect(fetches).toBe(2);
    expect((await v.verify(token())).email).toBe("owner@example.com"); // a known key needs no fetch
    expect(fetches).toBe(2);
  });

  it("fetches again on the next request after a failed fetch, not only after CERTS_RETRY_MS (NET-9, R-1)", async () => {
    let fetches = 0;
    let up = false;
    let t = NOW;
    const v = verifier({ fetchCerts: async () => { fetches++; if (!up) throw new Error("ECONNRESET"); return JWKS; }, now: () => t });
    await expect(v.verify(token())).rejects.toThrow("ECONNRESET");
    expect(fetches).toBe(1);
    up = true; // the certs endpoint is reachable again
    t += 1000;
    await Promise.all([v.verify(token()), v.verify(token())]); // one fetch for both
    expect(fetches).toBe(2);
    // keys loaded: an unknown key id is held to CERTS_RETRY_MS again
    await expect(v.verify(token({ kid: "random" }))).rejects.toThrow("unknown signing key");
    expect(fetches).toBe(2);
  });

  it("refuses tokens once the keys are past their TTL and the certs endpoint is down, also inside the backoff (R-11)", async () => {
    let fetches = 0;
    let up = true;
    let t = NOW;
    const tok = () => token({ exp: NOW / 1000 + 3 * 60 * 60 }); // valid for the whole test: only the keys decide
    const v = verifier({ fetchCerts: async () => { fetches++; if (!up) throw new Error("ECONNRESET"); return JWKS; }, now: () => t });
    expect((await v.verify(tok())).email).toBe("owner@example.com");
    expect(fetches).toBe(1);
    up = false;
    t += 60 * 60 * 1000 + 1; // the keys are past their TTL; the endpoint is down
    await expect(v.verify(tok())).rejects.toThrow("ECONNRESET");
    expect(fetches).toBe(2);
    t += 300; // inside the backoff: no fetch, and the expired keys are not used
    await expect(v.verify(tok())).rejects.toThrow("ECONNRESET");
    expect(fetches).toBe(2);
    t += CERTS_FAILED_RETRY_MS; // past the backoff: fetches again, still down
    await expect(v.verify(tok())).rejects.toThrow("ECONNRESET");
    expect(fetches).toBe(3);
    up = true;
    t += CERTS_FAILED_RETRY_MS;
    expect((await v.verify(tok())).email).toBe("owner@example.com");
    expect(fetches).toBe(4);
  });

  it("will not start without a team and an audience", () => {
    expect(() => createAccessVerifier({ team: "", aud: AUD })).toThrow();
    expect(() => createAccessVerifier({ team: TEAM, aud: "" })).toThrow();
  });
});

describe("the server behind Access", () => {
  let cleanup = [];
  afterEach(async () => { for (const c of cleanup.reverse()) await c(); cleanup = []; });
  const PHONE = "p".repeat(32), HOST = "h".repeat(32), ORIGIN = "https://omher.example";
  async function serve(overrides = {}) {
    const dist = fs.mkdtempSync(path.join(os.tmpdir(), "omher-dist-"));
    fs.writeFileSync(path.join(dist, "index.html"), "<html><head></head><body></body></html>");
    cleanup.push(() => fs.rmSync(dist, { recursive: true, force: true }));
    const s = await startServer({
      dist,
      origin: ORIGIN,
      phoneToken: PHONE,
      hostToken: HOST,
      access: verifier({ now: () => Date.now(), fetchCerts: async () => JWKS }),
      ...overrides,
    });
    cleanup.push(s.close);
    return s;
  }
  const live = () => token({ exp: Math.floor(Date.now() / 1000) + 600, iat: Math.floor(Date.now() / 1000) });
  const opens = (url, headers) => new Promise((resolve) => {
    const ws = new WebSocket(url, { headers });
    ws.onopen = () => { ws.close(); resolve(true); };
    ws.onerror = () => resolve(false);
  });

  it("serves nothing, the page and its phone token included, without a valid Access token", async () => {
    const s = await serve();
    const base = `http://127.0.0.1:${s.port}`;
    const bare = await fetch(base + "/");
    expect(bare.status).toBe(403);
    expect(await bare.text()).not.toContain(PHONE);
    expect((await fetch(base + "/", { headers: { "Cf-Access-Jwt-Assertion": "forged.token.here" } })).status).toBe(403);
    expect((await fetch(base + "/api/dirs", { headers: { "X-Omher-Token": PHONE } })).status).toBe(403);
    // The install files go through the same check: a manifest fetched without the Access cookie fails, it is not served.
    for (const p of ["/manifest.webmanifest", "/sw.js", "/pwa/icon-512.png"]) {
      expect((await fetch(base + p)).status, p).toBe(403);
      expect((await fetch(base + p, { headers: { "Cf-Access-Jwt-Assertion": live() } })).status, p).toBe(200);
    }
    const ok = await fetch(base + "/", { headers: { "Cf-Access-Jwt-Assertion": live() } });
    expect(ok.status).toBe(200);
    expect(await ok.text()).toContain(PHONE);
  });

  it("expires an already admitted relay socket and keeps the host connected", async () => {
    const s = await serve();
    const base = `ws://127.0.0.1:${s.port}/relay`;
    const host = new WebSocket(base + "?role=host&token=" + HOST);
    cleanup.push(() => host.close());
    await new Promise((resolve, reject) => { host.onopen = resolve; host.onerror = reject; });
    const expires = Date.now() / 1000 + 1;
    const viewer = new WebSocket(base + "?role=phone&token=" + PHONE, { headers: {
      Origin: ORIGIN, "Cf-Access-Jwt-Assertion": token({ sub: "viewer", exp: expires }),
    } });
    cleanup.push(() => viewer.close());
    const closed = new Promise(resolve => { viewer.onclose = resolve; });
    await new Promise((resolve, reject) => { viewer.onopen = resolve; viewer.onerror = reject; });
    const timeout = AbortSignal.timeout(3000);
    await Promise.race([closed, new Promise(resolve => timeout.addEventListener("abort", resolve, { once: true }))]);
    expect(viewer.readyState).toBe(WebSocket.CLOSED);
    expect(host.readyState).toBe(WebSocket.OPEN);
    expect(await opens(base + "?role=phone&token=" + PHONE, { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": live() })).toBe(true);
  });

  it("binds private chats to the verified subject across token renewals, without sending claims to the host", async () => {
    const s = await serve();
    const base = `ws://127.0.0.1:${s.port}/relay`;
    const host = new WebSocket(base + "?role=host&token=" + HOST);
    cleanup.push(() => host.close());
    await new Promise((resolve, reject) => { host.onopen = resolve; host.onerror = reject; });
    const owner = async (sub, nonce, cmd) => {
      const result = new Promise(resolve => {
        host.onmessage = ({ data }) => {
          const m = JSON.parse(data);
          if (m.t === "inv") resolve(m);
        };
      });
      const jwt = token({ sub, nonce, exp: Date.now() / 1000 + 60 });
      const p = new WebSocket(base + "?role=phone&token=" + PHONE, { headers: { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": jwt } });
      cleanup.push(() => p.close());
      p.onmessage = ({ data }) => {
        const h = JSON.parse(data);
        if (h.t === "host" && h.up) p.send(JSON.stringify({ t: "inv", gen: h.gen, id: 1, cmd, chatOwner: "from-page", args: {} }));
      };
      const msg = await result;
      p.close();
      expect(msg.chatOwner).toMatch(/^[a-f0-9]{64}$/);
      expect(JSON.stringify(msg)).not.toContain(sub);
      expect(JSON.stringify(msg)).not.toContain(jwt);
      return msg.chatOwner;
    };
    const first = await owner("viewer-one", 1, "chat_start");
    expect(await owner("viewer-one", 2, "remote_chat_attach")).toBe(first);
    expect(await owner("viewer-two", 3, "remote_chat_attach")).not.toBe(first);
  });

  it("refuses a phone's relay and bridge sockets without a valid Access token, and lets the host join on its token alone", async () => {
    const s = await serve();
    const ws = `ws://127.0.0.1:${s.port}`;
    expect(await opens(`${ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN })).toBe(false);
    expect(await opens(`${ws}/bridge?token=${PHONE}`, { Origin: ORIGIN })).toBe(false);
    expect(await opens(`${ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": live() })).toBe(true);
    expect(await opens(`${ws}/relay?token=${HOST}&role=host`)).toBe(true);
    expect(await opens(`${ws}/relay?token=${PHONE}&role=host`)).toBe(false);
  });

  it("delivers one-time upgrade owner scope before upstream remainder while keeping raw stream pipes, old clients, and isolation intact", async () => {
    const BRIDGE_TOKEN = "b".repeat(32);
    const startLoopbackBridge = async ({ spoofOwner = null, remainderEvent = null } = {}) => {
      const sockets = new Set();
      const srv = http.createServer((_req, res) => { res.writeHead(404); res.end(); });
      srv.on("upgrade", (req, sock) => {
        sockets.add(sock);
        sock.on("close", () => sockets.delete(sock));
        const key = req.headers["sec-websocket-key"];
        const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
        const headResp = Buffer.from(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`, "latin1");
        if (remainderEvent) {
          // Coalesce an immediate upstream frame into the same write as 101 to verify server writes metadata BEFORE remainder.
          sock.write(Buffer.concat([headResp, wsFrame(1, Buffer.from(JSON.stringify(remainderEvent), "utf8"))]));
        } else {
          sock.write(headResp);
        }
        let buf = Buffer.alloc(0);
        sock.on("data", (chunk) => {
          buf = Buffer.concat([buf, chunk]);
          while (buf.length >= 2) {
            const op = buf[0] & 0x0f;
            const masked = (buf[1] & 0x80) !== 0;
            let len = buf[1] & 0x7f;
            let off = 2;
            if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); off = 4; }
            else if (len === 127) { if (buf.length < 10) return; len = Number(buf.readBigUInt64BE(2)); off = 10; }
            const total = off + (masked ? 4 : 0) + len;
            if (buf.length < total) return;
            let body = Buffer.from(buf.subarray(off + (masked ? 4 : 0), total));
            if (masked) {
              const mask = buf.subarray(off, off + 4);
              for (let i = 0; i < body.length; i += 1) body[i] ^= mask[i & 3];
            }
            buf = buf.subarray(total);
            if (op === 8) { sock.end(); return; }
            if (op === 2) { sock.write(wsFrame(2, body)); continue; }
            if (op !== 1) continue;
            const m = JSON.parse(body.toString("utf8"));
            if (m.op === "hello") {
              const result = { bridge: "real", version: "1.0.0", hermes: { home: "/isolated" } };
              if (spoofOwner !== null) result.owner_scope = spoofOwner;
              sock.write(wsFrame(1, Buffer.from(JSON.stringify({ id: m.id, ok: true, result }), "utf8")));
              continue;
            }
            if (m.op === "large.echo") {
              sock.write(wsFrame(1, Buffer.from(JSON.stringify({ id: m.id, ok: true, result: { size: m.blob.length } }), "utf8")));
              continue;
            }
            sock.write(wsFrame(1, Buffer.from(JSON.stringify({ id: m.id, ok: true, result: { echo: m.op } }), "utf8")));
          }
        });
      });
      await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
      const port = srv.address().port;
      cleanup.push(() => new Promise((resolve) => { for (const s of sockets) s.destroy(); srv.close(resolve); }));
      return { port, url: `ws://127.0.0.1:${port}/?token=${BRIDGE_TOKEN}` };
    };

    const bridge = await startLoopbackBridge({ spoofOwner: "f".repeat(64), remainderEvent: { event: "boot.ready", seq: 1 } });
    const s = await serve({ bridgeOf: async () => bridge.url });

    // Capture private chatOwner on /relay to verify strict domain separation (never equal to owner_scope).
    const relayHost = new WebSocket(`ws://127.0.0.1:${s.port}/relay?role=host&token=${HOST}`);
    cleanup.push(() => relayHost.close());
    await new Promise((resolve, reject) => { relayHost.onopen = resolve; relayHost.onerror = reject; });
    const chatOwnerFor = async (jwt) => {
      const seen = new Promise((resolve) => {
        relayHost.onmessage = ({ data }) => {
          const m = JSON.parse(data);
          if (m.t === "inv" && m.cmd === "chat_start") resolve(m.chatOwner);
        };
      });
      const p = new WebSocket(`ws://127.0.0.1:${s.port}/relay?role=phone&token=${PHONE}`, {
        headers: { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": jwt },
      });
      cleanup.push(() => p.close());
      p.onmessage = ({ data }) => {
        const h = JSON.parse(data);
        if (h.t === "host" && h.up) p.send(JSON.stringify({ t: "inv", gen: h.gen, id: 1, cmd: "chat_start", args: {} }));
      };
      const owner = await seen;
      p.close();
      return owner;
    };

    const bridgeConnect = async (serverPort, { jwt = null, origin = ORIGIN, linkPort = null, scopeOptIn = true, useSubprotocol = false } = {}) => {
      const headers = { Origin: origin };
      if (jwt) headers["Cf-Access-Jwt-Assertion"] = jwt;
      const params = new URLSearchParams();
      if (!useSubprotocol) params.set("token", PHONE);
      if (linkPort) params.set("link", String(linkPort));
      if (scopeOptIn) params.set("scope", "1");
      const qs = params.toString();
      const url = `ws://127.0.0.1:${serverPort}/bridge${qs ? `?${qs}` : ""}`;
      const protocols = useSubprotocol ? ["omher", "omher.auth." + Buffer.from(PHONE).toString("base64url")] : undefined;
      const ws = protocols ? new WebSocket(url, { protocols, headers }) : new WebSocket(url, { headers });
      ws.binaryType = "arraybuffer";
      cleanup.push(() => ws.close());
      const frames = [];
      const waiters = [];
      ws.onmessage = ({ data }) => {
        const item = typeof data === "string" ? JSON.parse(data) : Buffer.from(data);
        if (waiters.length) waiters.shift()(item);
        else frames.push(item);
      };
      const nextFrame = () => frames.length ? Promise.resolve(frames.shift()) : new Promise((resolve, reject) => {
        waiters.push(resolve);
        ws.onerror = reject;
      });
      await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
      return { ws, nextFrame };
    };

    const jwtA1 = token({ sub: "viewer-alpha", email: "alpha@example.com", nonce: 1, exp: Math.floor(Date.now() / 1000) + 600 });
    const jwtA2 = token({ sub: "viewer-alpha", email: "alpha@example.com", nonce: 2, exp: Math.floor(Date.now() / 1000) + 600 });
    const jwtB = token({ sub: "viewer-beta", email: "beta@example.com", nonce: 3, exp: Math.floor(Date.now() / 1000) + 600 });

    const chatOwnerA = await chatOwnerFor(jwtA1);
    // Opted-in local phone socket (subprotocol auth, matching real phone.js): receives metadata frame BEFORE upstream remainder.
    const connA1 = await bridgeConnect(s.port, { jwt: jwtA1, scopeOptIn: true, useSubprotocol: true });
    const metaA1 = await connA1.nextFrame();
    const remA1 = await connA1.nextFrame();
    expect(remA1).toEqual({ event: "boot.ready", seq: 1 });
    // Large ongoing payload (>2 MiB) streams straight through original sock.pipe/upstream.pipe without frame parser limits.
    const largeBlob = "x".repeat(2 * 1024 * 1024);
    connA1.ws.send(JSON.stringify({ id: "big1", op: "large.echo", blob: largeBlob }));
    expect(await connA1.nextFrame()).toEqual({ id: "big1", ok: true, result: { size: largeBlob.length } });
    const binaryPayload = Buffer.alloc(128 * 1024, 0x5a);
    connA1.ws.send(binaryPayload);
    expect(Buffer.compare(await connA1.nextFrame(), binaryPayload)).toBe(0);
    connA1.ws.close();

    const connA2 = await bridgeConnect(s.port, { jwt: jwtA2, scopeOptIn: true });
    const metaA2 = await connA2.nextFrame();
    connA2.ws.close();

    const connB = await bridgeConnect(s.port, { jwt: jwtB, scopeOptIn: true });
    const metaB = await connB.nextFrame();
    connB.ws.close();

    // Old client without opt-in receives NO metadata frame — first frame is immediately upstream's own remainder.
    const connOld = await bridgeConnect(s.port, { jwt: jwtA1, scopeOptIn: false });
    expect(await connOld.nextFrame()).toEqual({ event: "boot.ready", seq: 1 });
    connOld.ws.close();

    const scopeA1 = greetingOwnerScope(metaA1.__omher_phone_scope__);
    const scopeA2 = greetingOwnerScope(metaA2.__omher_phone_scope__);
    const scopeB = greetingOwnerScope(metaB.__omher_phone_scope__);

    expect(scopeA1).toMatch(/^[a-f0-9]{64}$/);
    expect(scopeA1).not.toBe("f".repeat(64));
    expect(scopeA1).not.toBe(chatOwnerA); // domain-separated from private chatOwner
    expect(scopeA2).toBe(scopeA1); // stable across token renewal & replacement socket
    expect(scopeB).toMatch(/^[a-f0-9]{64}$/);
    expect(scopeB).not.toBe(scopeA1);
    const wire = JSON.stringify(metaA1);
    for (const secret of ["viewer-alpha", "alpha@example.com", jwtA1, HOST, PHONE, ORIGIN, chatOwnerA]) {
      expect(wire).not.toContain(secret);
    }

    // Same-owner draft survives replacement; changed owner purges immediately; uncertain review never replays.
    const backing = new Map();
    const storage = {
      getItem: (k) => backing.get(k) ?? null,
      setItem: (k, v) => { backing.set(k, v); },
      removeItem: (k) => { backing.delete(k); },
    };
    expect(saveGreetingDraft(storage, scopeA1, "omh-tui", "unsent draft on real transport")).toBe(true);
    expect(readGreetingSnapshot(storage, scopeA2)).toEqual({ kind: "draft", bot: "omh-tui", text: "unsent draft on real transport" });
    expect(readGreetingSnapshot(storage, scopeB)).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    expect(saveGreetingReview(storage, scopeA1)).toBe(true);
    expect(readGreetingSnapshot(storage, scopeA2)).toEqual({ kind: "review" });
    expect(readGreetingSnapshot(storage, scopeB)).toBeNull();

    // Different server (different origin or hostToken) produces a distinct scope for the same user.
    const otherOrigin = "https://other.example";
    const sOther = await serve({ origin: otherOrigin, bridgeOf: async () => bridge.url });
    const connOther = await bridgeConnect(sOther.port, { jwt: jwtA1, origin: otherOrigin, scopeOptIn: true });
    const metaOther = await connOther.nextFrame();
    connOther.ws.close();
    const scopeOther = greetingOwnerScope(metaOther.__omher_phone_scope__);
    expect(scopeOther).toMatch(/^[a-f0-9]{64}$/);
    expect(scopeOther).not.toBe(scopeA1);

    // No Access verifier (no Access proof) -> opted-in socket explicitly receives null metadata frame and isolates.
    const sNoAccess = await serve({ access: null, bridgeOf: async () => bridge.url });
    const connNoAccess = await bridgeConnect(sNoAccess.port, { scopeOptIn: true });
    const metaNoAccess = await connNoAccess.nextFrame();
    expect(metaNoAccess).toEqual({ __omher_phone_scope__: null });
    expect(await connNoAccess.nextFrame()).toEqual({ event: "boot.ready", seq: 1 });
    connNoAccess.ws.close();
    expect(greetingOwnerScope(metaNoAccess.__omher_phone_scope__)).toBeNull();
    expect(saveGreetingDraft(storage, scopeA1, "omh-tui", "isolated when access absent")).toBe(true);
    expect(readGreetingSnapshot(storage, greetingOwnerScope(metaNoAccess.__omher_phone_scope__))).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    // Remote SSH link (/bridge?link=<port>) never emits upgrade metadata even if ?scope=1 is requested.
    const remoteBridge = await startLoopbackBridge({ spoofOwner: "e".repeat(64), remainderEvent: { event: "remote.ready", seq: 1 } });
    const linkReady = new Promise((resolve) => {
      relayHost.onmessage = ({ data }) => {
        const m = JSON.parse(data);
        if (m.t === "inv" && m.cmd === "remote_check") {
          relayHost.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remoteBridge.url } }));
        }
      };
      const p = new WebSocket(`ws://127.0.0.1:${s.port}/relay?role=phone&token=${PHONE}`, {
        headers: { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": jwtA1 },
      });
      cleanup.push(() => p.close());
      p.onmessage = ({ data }) => {
        const msg = JSON.parse(data);
        if (msg.t === "host" && msg.up) p.send(JSON.stringify({ t: "inv", gen: msg.gen, id: 2, cmd: "remote_check", args: { host: "box" } }));
        if (msg.t === "res" && msg.id === 2) { p.close(); resolve(); }
      };
    });
    await linkReady;
    const connRemote = await bridgeConnect(s.port, { jwt: jwtA1, linkPort: remoteBridge.port, scopeOptIn: true });
    const firstRemote = await connRemote.nextFrame();
    expect(firstRemote).toEqual({ event: "remote.ready", seq: 1 });
    expect("__omher_phone_scope__" in firstRemote).toBe(false);
    connRemote.ws.close();
  });

  it("binds one-time upgrade owner scope on the primary BridgeClient replacement socket through startServer without opening an extra socket", async () => {
    const BRIDGE_TOKEN = "b".repeat(32);
    const bridgeSockets = [];
    let bridgeUpgrades = 0;
    const srv = http.createServer((_req, res) => { res.writeHead(404); res.end(); });
    srv.on("upgrade", (req, sock) => {
      bridgeUpgrades += 1;
      bridgeSockets.push(sock);
      const key = req.headers["sec-websocket-key"];
      const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
      sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
      let buf = Buffer.alloc(0);
      sock.on("data", (chunk) => {
        buf = Buffer.concat([buf, chunk]);
        while (buf.length >= 2) {
          const op = buf[0] & 0x0f;
          const masked = (buf[1] & 0x80) !== 0;
          let len = buf[1] & 0x7f;
          let off = 2;
          if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); off = 4; }
          const total = off + (masked ? 4 : 0) + len;
          if (buf.length < total) return;
          let body = Buffer.from(buf.subarray(off + (masked ? 4 : 0), total));
          if (masked) {
            const mask = buf.subarray(off, off + 4);
            for (let i = 0; i < body.length; i += 1) body[i] ^= mask[i & 3];
          }
          buf = buf.subarray(total);
          if (op === 8) { sock.end(); return; }
          if (op !== 1) continue;
          const m = JSON.parse(body.toString("utf8"));
          let result = {};
          if (m.op === "hello") {
            // Upstream spoofs both raw hello.owner_scope and a later metadata frame; client must ignore both.
            result = { bridge: "real", version: "1.0.0", hermes: { home: "/isolated" }, owner_scope: "f".repeat(64) };
            sock.write(wsFrame(1, Buffer.from(JSON.stringify({ __omher_phone_scope__: "e".repeat(64) }), "utf8")));
          }
          else if (m.op === "bots.list") result = { bots: [{ name: "omh-tui", display_name: "OMH", is_default: true, description: "", model: "m", provider: "p", status: "online", running: false }] };
          else if (m.op === "chat.open") result = { session_id: "s1", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "low" };
          else if (m.op === "thread.list") result = { threads: [] };
          else if (m.op === "elsewhere.list") result = { sessions: [] };
          else if (m.op === "routines.list") result = { routines: [] };
          else if (m.op === "automations.list") result = { automations: [] };
          else if (m.op === "bots.platforms") result = { available: true, bots: {} };
          else if (m.op === "models.options") result = { providers: [], current: { model: "m", provider: "p", reasoning: "low", reasoning_levels: [] } };
          sock.write(wsFrame(1, Buffer.from(JSON.stringify({ id: m.id, ok: true, result }), "utf8")));
        }
      });
    });
    await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
    const bridgePort = srv.address().port;
    cleanup.push(() => new Promise((resolve) => { for (const s of bridgeSockets) s.destroy(); srv.close(resolve); }));

    const s = await serve({ bridgeOf: async () => `ws://127.0.0.1:${bridgePort}/?token=${BRIDGE_TOKEN}` });
    let currentJwt = token({ sub: "viewer-alpha", nonce: 10, exp: Math.floor(Date.now() / 1000) + 600 });
    class HeaderWS extends WebSocket {
      constructor(url) {
        super(url, { headers: { Origin: ORIGIN, "Cf-Access-Jwt-Assertion": currentJwt } });
      }
    }
    const client = new BridgeClient({
      url: `ws://127.0.0.1:${s.port}/bridge?token=${PHONE}`,
      phoneScope: true,
      WebSocketImpl: HeaderWS,
      minDelay: 25,
      maxDelay: 50,
    });
    cleanup.push(() => client.close());
    const store = createStore(client);
    const waitFor = async (pred, timeoutMs = 4000) => {
      const start = Date.now();
      while (Date.now() - start < timeoutMs) {
        if (pred()) return;
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("timed out waiting for store state");
    };

    await store.actions.init();
    await waitFor(() => store.getState().conn === "open" && store.getState().ownerScopeSettled);
    const firstConn = store.getState().connectionId;
    const scope1 = greetingOwnerScope(store.getState().ownerScope);
    expect(scope1).toMatch(/^[a-f0-9]{64}$/);
    expect(scope1).not.toBe("f".repeat(64));
    expect(scope1).not.toBe("e".repeat(64));
    expect(bridgeUpgrades).toBe(1);

    // Replace the primary socket with renewed token for the SAME user -> same scope, exactly +1 upgrade.
    currentJwt = token({ sub: "viewer-alpha", nonce: 11, exp: Math.floor(Date.now() / 1000) + 600 });
    bridgeSockets.at(-1).destroy();
    await waitFor(() => store.getState().conn === "open" && store.getState().connectionId > firstConn && store.getState().ownerScopeSettled);
    const secondConn = store.getState().connectionId;
    expect(greetingOwnerScope(store.getState().ownerScope)).toBe(scope1);
    expect(bridgeUpgrades).toBe(2);

    // Replace the primary socket with a DIFFERENT user -> distinct scope on the single replacement socket.
    currentJwt = token({ sub: "viewer-beta", nonce: 12, exp: Math.floor(Date.now() / 1000) + 600 });
    bridgeSockets.at(-1).destroy();
    await waitFor(() => store.getState().conn === "open" && store.getState().connectionId > secondConn && store.getState().ownerScopeSettled);
    const scopeBeta = greetingOwnerScope(store.getState().ownerScope);
    expect(scopeBeta).toMatch(/^[a-f0-9]{64}$/);
    expect(scopeBeta).not.toBe(scope1);
    expect(bridgeUpgrades).toBe(3);
  });
});

describe("access hardening regressions", () => {
  it("rejects oversized tokens, non-object JWT header/claims, and non-numeric nbf with explicit errors", async () => {
    const v = verifier();
    const big = `${b64({ alg: "RS256", kid: "k1" })}.${b64({ pad: "x".repeat(20 * 1024) })}.sig`;
    await expect(v.verify(big)).rejects.toThrow("malformed token");
    await expect(v.verify(`${b64(null)}.${b64({})}.sig`)).rejects.toThrow("malformed token");
    await expect(v.verify(`${b64(["RS256"])}.${b64({})}.sig`)).rejects.toThrow("malformed token");
    await expect(v.verify(`${b64({ alg: "RS256", kid: "k1" })}.${b64(null)}.sig`)).rejects.toThrow("malformed token");
    await expect(v.verify(`${b64({ alg: "RS256", kid: "k1" })}.${b64(["claim"])}.sig`)).rejects.toThrow("malformed token");
    await expect(v.verify(token({ nbf: "later" }))).rejects.toThrow("not yet valid");
    await expect(v.verify(token({ nbf: null }))).rejects.toThrow("not yet valid");
  });

  it("blocks missing or non-string kid before fetching JWKS so retry cooldown is not exhausted", async () => {
    let fetches = 0;
    let jwks = JWKS;
    let t = NOW;
    const v = verifier({ fetchCerts: async () => { fetches++; return jwks; }, now: () => t });
    expect((await v.verify(token())).email).toBe("owner@example.com");
    expect(fetches).toBe(1);

    t += CERTS_RETRY_MS;
    const noKidToken = `${b64({ alg: "RS256", typ: "JWT" })}.${b64({ aud: [AUD], iss: `https://${TEAM}`, email: "owner@example.com", exp: NOW / 1000 + 600 })}.sig`;
    await expect(v.verify(noKidToken)).rejects.toThrow("malformed token");
    for (const badKid of ["", null, 123, "k".repeat(300)]) {
      await expect(v.verify(token({ kid: badKid }))).rejects.toThrow("malformed token");
    }
    expect(fetches).toBe(1);

    // Real key rotation immediately triggers one refresh because cooldown was not wasted.
    jwks = { keys: [jwk(publicKey, "k1"), jwk(other.publicKey, "k2")] };
    expect((await v.verify(token({ kid: "k2", key: other.privateKey }))).email).toBe("owner@example.com");
    expect(fetches).toBe(2);
  });

  it("filters out non-RS256/non-sig or malformed JWK entries without dropping valid keys", async () => {
    const encOnly = { ...other.publicKey.export({ format: "jwk" }), kid: "enc-key", alg: "RS256", use: "enc" };
    const wrongAlg = { ...other.publicKey.export({ format: "jwk" }), kid: "alg-key", alg: "RS384", use: "sig" };
    const broken = { kty: "RSA", kid: "broken", n: "!!!", e: "AQAB", use: "sig", alg: "RS256" };
    const v = verifier({ fetchCerts: async () => ({ keys: [broken, encOnly, wrongAlg, jwk(publicKey, "k1")] }) });
    expect((await v.verify(token())).email).toBe("owner@example.com");
    await expect(v.verify(token({ kid: "enc-key", key: other.privateKey }))).rejects.toThrow("unknown signing key");
    await expect(v.verify(token({ kid: "alg-key", key: other.privateKey }))).rejects.toThrow("unknown signing key");
  });

  it("rejects team domains containing paths, queries, or whitespace", () => {
    for (const bad of ["team.cloudflareaccess.com/evil", "team.cloudflareaccess.com?x=1", "bad host.example", "localhost"]) {
      expect(() => createAccessVerifier({ team: bad, aud: AUD }), bad).toThrow();
    }
  });
});
