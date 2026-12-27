import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { makeFakeBundle, runInstaller, installArgs } from "./installerFixture.mjs";
import { PHONE_OPS } from "./relay.mjs";
import { REFUSED_OPS } from "./refused.fixture.mjs";
import { startServer, wayIn } from "./server.mjs";

const PHONE = "p".repeat(32);
const HOST = "h".repeat(32);
const BRIDGE_TOKEN = "b".repeat(32);
const ORIGIN = "https://omher.example";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let cleanup = [];
afterEach(async () => {
  for (const c of cleanup.reverse()) await c();
  cleanup = [];
});

function distDir() {
  const built = fs.mkdtempSync(path.join(os.tmpdir(), "omher-dist-"));
  fs.mkdirSync(path.join(built, "assets"));
  fs.writeFileSync(path.join(built, "index.html"), "<!doctype html><html><head><title>the desktop page</title></head><body></body></html>");
  fs.writeFileSync(path.join(built, "assets", "desktop.js"), "terminals");
  const dir = path.join(built, "phone");
  fs.mkdirSync(path.join(dir, "assets"), { recursive: true });
  fs.writeFileSync(path.join(dir, "phone.html"), "<!doctype html><html><head><title>omher</title></head><body></body></html>");
  fs.writeFileSync(path.join(dir, "assets", "app.js"), "console.log(1)");
  fs.mkdirSync(path.join(dir, "assets", "pdfjs-test"));
  fs.writeFileSync(path.join(dir, "assets", "pdfjs-test", "pdf.worker.min.mjs"), "export {};");
  fs.writeFileSync(path.join(dir, "assets", "pdfjs-test", "decoder.wasm"), Buffer.from([0, 97, 115, 109]));
  fs.writeFileSync(path.join(os.tmpdir(), "omher-secret.txt"), "secret");
  cleanup.push(() => fs.rmSync(built, { recursive: true, force: true }));
  cleanup.push(() => fs.rmSync(path.join(os.tmpdir(), "omher-secret.txt"), { force: true }));
  return built;
}

// A stand-in bridge: a WebSocket server on 127.0.0.1 that, like omher_bridge.py, takes only its token,
// and echoes text back with the request path it saw.
async function fakeBridge() {
  const seen = [];
  const server = http.createServer();
  server.on("upgrade", (req, sock) => {
    seen.push({ url: req.url, origin: req.headers.origin, cookie: req.headers.cookie, client: req.headers["x-omher-client"], push: req.headers["x-omher-push"], way: req.headers["x-omher-way"],
      ext: req.headers["sec-websocket-extensions"], authorization: req.headers.authorization,
      proxy: req.headers["proxy-authorization"], custom: req.headers["x-test-private"] });
    if (new URL(req.url, "http://b").searchParams.get("token") !== BRIDGE_TOKEN) { sock.end("HTTP/1.1 403 Forbidden\r\n\r\n"); return; }
    const key = req.headers["sec-websocket-key"];
    const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
    sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    sock.on("data", (d) => {
      // Small masked text frames in, the same text out unmasked.
      for (let at = 0; at < d.length; ) {
        const len = d[at + 1] & 127, mask = d.subarray(at + 2, at + 6), body = Buffer.from(d.subarray(at + 6, at + 6 + len).map((b, i) => b ^ mask[i & 3]));
        at += 6 + len;
        const out = Buffer.from("echo:" + body.toString());
        sock.write(Buffer.concat([Buffer.from([0x81, out.length]), out]));
      }
    });
  });
  const sockets = new Set();
  server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  cleanup.push(() => new Promise((r) => { for (const s of sockets) s.destroy(); server.close(r); }));
  return { url: `ws://127.0.0.1:${server.address().port}/?token=${BRIDGE_TOKEN}`, seen };
}

async function serve(opts = {}) {
  const s = await startServer({ dist: distDir(), stateDir: scratch("omher-state-"), origin: ORIGIN, phoneToken: PHONE, hostToken: HOST, ...opts });
  cleanup.push(s.close);
  return { ...s, base: `http://127.0.0.1:${s.port}`, ws: `ws://127.0.0.1:${s.port}` };
}
// A request a phone may make, as it goes to the bridge.
const HI = JSON.stringify({ id: "1", op: "hello" });
const get = (url) => fetch(url).then(async (r) => ({ status: r.status, type: r.headers.get("content-type"), body: await r.text(), headers: r.headers }));
function ws(url, headers) {
  return new Promise((resolve) => {
    const s = new WebSocket(url, { headers });
    s.inbox = [];
    s.onmessage = (e) => s.inbox.push(e.data);
    s.onopen = () => { cleanup.push(() => s.close()); resolve(s); };
    s.onerror = () => resolve(null);
  });
}
const until = async (cond, ms = 3000) => {
  const t = Date.now();
  while (!cond() && Date.now() - t < ms) await sleep(20);
  return cond();
};

describe("the page", () => {
  it("puts the phone script before everything else in <head>, with the public relay and bridge URLs", async () => {
    const s = await serve();
    const page = await get(s.base + "/");
    expect(page.status).toBe(200);
    expect(page.type).toMatch(/^text\/html/);
    const head = page.body.slice(page.body.indexOf("<head>") + 6);
    const m = /^<script nonce="([A-Za-z0-9+/=]+)">window\.__OMHER_RELAY__=/.exec(head);
    expect(m).not.toBeNull();
    expect(page.headers.get("content-security-policy")).toContain(`script-src 'self' 'nonce-${m[1]}'`);
    const second = await get(s.base + "/");
    const m2 = /^<script nonce="([A-Za-z0-9+/=]+)">window\.__OMHER_RELAY__=/.exec(second.body.slice(second.body.indexOf("<head>") + 6));
    expect(m2).not.toBeNull();
    expect(m2[1]).not.toBe(m[1]);
    // R21: the token is handed to phone.js on its own, never inside a URL the tunnel's edge could log.
    expect(page.body).toContain(`window.__OMHER_RELAY__="wss://omher.example/relay";`);
    expect(page.body).toContain(`window.__OMHER_REMOTE_BRIDGE__="wss://omher.example/bridge";`);
    expect(page.body).toContain(`window.__OMHER_PHONE_TOKEN__="${PHONE}";`);
    expect(page.body).not.toContain(`token=${PHONE}`);
    expect(page.body).toContain("const OmherWire");
    expect(page.body).not.toContain(HOST);
    expect(page.headers.get("cache-control")).toContain("no-store");
  });

  it("serves files under dist, the page for any other path, and nothing outside dist", async () => {
    const s = await serve();
    const js = await get(s.base + "/assets/app.js");
    expect(js.status).toBe(200);
    expect(js.type).toMatch(/^text\/javascript/);
    expect(js.body).toBe("console.log(1)");
    const worker = await get(s.base + "/assets/pdfjs-test/pdf.worker.min.mjs");
    expect(worker.status).toBe(200);
    expect(worker.type).toMatch(/^text\/javascript/);
    expect(worker.body).toEqual("export {};");
    expect((await get(s.base + "/assets/pdfjs-test/decoder.wasm")).type).toBe("application/wasm");
    expect((await get(s.base + "/")).headers.get("content-security-policy")).toContain("object-src 'none'");
    expect((await get(s.base + "/settings/bots")).body).toContain("__OMHER_RELAY__");
    for (const p of ["/../omher-secret.txt", "/%2e%2e/omher-secret.txt", "/assets/..%2f..%2fomher-secret.txt"]) {
      expect((await get(s.base + p)).body).not.toBe("secret");
    }
    expect((await fetch(s.base + "/", { method: "POST" })).status).toBe(405);
  });
});

describe("/relay and /bridge", () => {
  it("relays a phone's invoke to the host", async () => {
    const s = await serve();
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => { const m = JSON.parse(e.data); if (m.t === "inv") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: "pong" })); };
    const phone = await ws(`${s.ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "bridge_status", args: {} }));
    expect(await until(() => phone.inbox.some((d) => d.includes('"pong"')))).toBe(true);
  });

  it("joins the page's bridge socket to the real bridge with the bridge's own token, which the phone never sees", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN, Cookie: "CF_Authorization=x" });
    expect(b).not.toBeNull();
    b.send(HI);
    expect(await until(() => b.inbox.includes("echo:" + HI))).toBe(true);
    expect(bridge.seen).toEqual([{ url: `/?token=${BRIDGE_TOKEN}`, origin: undefined, cookie: undefined, client: "phone", way: "unknown", ext: undefined }]);
  });

  it("asks the server's app for bridge_url through the relay by default", async () => {
    const bridge = await fakeBridge();
    const s = await serve();
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    const asked = [];
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv") { asked.push([m.p, m.cmd]); host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: bridge.url })); }
    };
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN });
    b.send(HI);
    expect(await until(() => b.inbox.includes("echo:" + HI))).toBe(true);
    expect(asked).toEqual([[0, "bridge_url"]]);
  });

  it("refuses a bridge socket with a wrong token or Origin, and says 503 when no host can name the bridge", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    expect(await ws(`${s.ws}/bridge?token=${HOST}`, { Origin: ORIGIN })).toBeNull();
    expect(await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: "https://evil.example" })).toBeNull();
    expect(await ws(`${s.ws}/bridge?token=${PHONE}`)).toBeNull();
    expect(bridge.seen).toEqual([]);

    const noHost = await serve();
    const status = await new Promise((resolve) => {
      const c = net.connect(noHost.port, "127.0.0.1", () => c.write(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`));
      c.once("data", (d) => { resolve(d.toString().split("\r\n")[0]); c.destroy(); });
    });
    expect(status).toBe("HTTP/1.1 503 Service Unavailable");
  });

  it("refuses an upgrade on any other path", async () => {
    const s = await serve();
    expect(await ws(`${s.ws}/elsewhere?token=${PHONE}`, { Origin: ORIGIN })).toBeNull();
  });
});

describe("a file this build does not have (NET-11)", () => {
  it("is a 404, not the page, and asks the host nothing; omher's own routes and /index.html are still the page", async () => {
    const s = await serve();
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    const asked = [];
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      asked.push(m.cmd);
    };
    await sleep(100);
    for (const p of ["/assets/index-0ld.js", "/assets/gone", "/favicon.ico", "/x/y.css"]) {
      const r = await get(s.base + p);
      expect(r.status, p).toBe(404);
      expect(r.type, p).toMatch(/^text\/plain/);
      expect(r.body, p).not.toContain("__OMHER_RELAY__");
    }
    expect((await fetch(s.base + "/assets/gone.js", { method: "HEAD" })).status).toBe(404);
    expect(asked).toEqual([]);
    for (const p of ["/settings/bots", "/index.html"]) {
      const r = await get(s.base + p);
      expect(r.status, p).toBe(200);
      expect(r.body, p).toContain("__OMHER_RELAY__");
    }
    expect(asked).toEqual([]);
  });
});

// A copy of the web server's files under `dir` (as the installer lays them out in /opt/omher-remote/remote),
// with `change(name, text)` able to alter one.
const SERVER_FILES = ["server.mjs", "relay.mjs", "access.mjs", "push.mjs", "wire.js", "phone.js", "phone-allow.json", "pwa/sw.js"];
function copyRemote(dir, change = (_f, t) => t) {
  fs.mkdirSync(path.join(dir, "remote", "pwa"), { recursive: true });
  for (const f of SERVER_FILES) {
    fs.writeFileSync(path.join(dir, "remote", f), change(f, fs.readFileSync(new URL("./" + f, import.meta.url), "utf8")));
  }
  return path.join(dir, "remote");
}
function scratch(name) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), name));
  cleanup.push(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

describe("the build a phone's page is told of (NET-10)", () => {
  it("changes with the scripts put at the page's top and with the worker, not only with index.html", async () => {
    const dist = distDir();
    const builds = [];
    for (const f of [null, "wire.js", "phone.js", "pwa/sw.js"]) {
      const remote = copyRemote(scratch("omher-build-"), (name, text) => (name === f ? text + "\n// changed\n" : text));
      const { startServer: start } = await import(pathToFileURL(path.join(remote, "server.mjs")).href + `?v=${builds.length}`);
      const s = await start({ dist, stateDir: scratch("omher-state-"), origin: ORIGIN, phoneToken: PHONE, hostToken: HOST });
      cleanup.push(s.close);
      const base = `http://127.0.0.1:${s.port}`;
      const build = JSON.parse(/window\.__OMHER_BUILD__=(".*?");/.exec((await get(base + "/")).body)[1]);
      expect((await get(base + "/sw.js")).body.startsWith(`/* build:${build} */`)).toBe(true);
      builds.push(build);
    }
    expect(new Set(builds).size).toBe(4);
  });
});

describe("the installed server (SWN-4, SWN-11)", () => {
  const freePort = () => new Promise((resolve) => {
    const srv = net.createServer();
    srv.listen(0, "127.0.0.1", () => { const { port } = srv.address(); srv.close(() => resolve(port)); });
  });

  it("starts from a folder with a space in its name and serves the phone's page", async () => {
    const app = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
    const dest = path.join(scratch("omher-install-"), "opt omher remote");
    const useInstaller = process.platform === "linux";
    const bundle = useInstaller ? makeFakeBundle() : dest;
    copyRemote(bundle);
    fs.writeFileSync(path.join(bundle, "package.json"), JSON.stringify(app));
    if (useInstaller) {
      const { res } = runInstaller(bundle, installArgs, { OMHER_INSTALL_DEST: dest });
      expect(res.status, res.stderr).toBe(0);
    }
    const remote = path.join(dest, "remote");
    expect(JSON.parse(fs.readFileSync(path.join(dest, "package.json"), "utf8")).version).toBe(app.version);

    const port = await freePort();
    const env = {
      PATH: process.env.PATH, OMHER_ACCESS: "off", OMHER_WEB_PORT: String(port), OMHER_DIST: distDir(), OMHER_STATE_DIR: scratch("omher-state-"), OMHER_WEB_ORIGIN: ORIGIN,
      OMHER_PHONE_TOKEN: PHONE, OMHER_HOST_TOKEN: HOST,
    };
    const child = spawn(process.execPath, [path.join(remote, "server.mjs")], { env, stdio: ["ignore", "pipe", "pipe"] });
    let out = "";
    let exited = null;
    child.stdout.on("data", (d) => (out += d));
    child.stderr.on("data", (d) => (out += d));
    child.on("exit", (code) => (exited = code));
    cleanup.push(() => { if (exited === null) child.kill(); });
    expect(await until(() => out.includes(`listening on 127.0.0.1:${port}`) || exited !== null, 10000), out).toBe(true);
    expect(exited, out).toBeNull();
    expect((await get(`http://127.0.0.1:${port}/`)).body).toContain("<title>omher</title>");
    expect(out).toContain("Cloudflare Access check is OFF (OMHER_ACCESS=off): everyone who can open this address can use the bots");
  }, 20000);

  it("says nothing of an open address when Access is checked, and lets nobody in without it", async () => {
    const remote = copyRemote(scratch("omher-access-"));
    const port = await freePort();
    const env = {
      PATH: process.env.PATH, OMHER_ACCESS_TEAM: "team.cloudflareaccess.com", OMHER_ACCESS_AUD: "a".repeat(64), OMHER_WEB_PORT: String(port), OMHER_DIST: distDir(),
      OMHER_STATE_DIR: scratch("omher-state-"), OMHER_WEB_ORIGIN: ORIGIN, OMHER_PHONE_TOKEN: PHONE, OMHER_HOST_TOKEN: HOST,
    };
    const child = spawn(process.execPath, [path.join(remote, "server.mjs")], { env, stdio: ["ignore", "pipe", "pipe"] });
    cleanup.push(() => { child.kill(); });
    let out = "";
    child.stdout.on("data", (d) => (out += d));
    child.stderr.on("data", (d) => (out += d));
    expect(await until(() => out.includes(`listening on 127.0.0.1:${port}`), 10000), out).toBe(true);
    expect(out).not.toMatch(/everyone who can open|check is OFF/);
    const page = await get(`http://127.0.0.1:${port}/`);
    expect(page.status).toBe(403);
    expect(page.body).not.toContain(PHONE);
  }, 20000);

  it("will not start with an origin a browser's Origin header can never equal", async () => {
    const remote = copyRemote(scratch("omher-origin-"));
    for (const origin of [ORIGIN + "/", ORIGIN + "/omher", "omher.example"]) {
      const env = { PATH: process.env.PATH, OMHER_ACCESS: "off", OMHER_WEB_PORT: "0", OMHER_DIST: distDir(), OMHER_STATE_DIR: scratch("omher-state-"), OMHER_WEB_ORIGIN: origin, OMHER_PHONE_TOKEN: PHONE, OMHER_HOST_TOKEN: HOST };
      const child = spawn(process.execPath, [path.join(remote, "server.mjs")], { env, stdio: ["ignore", "pipe", "pipe"] });
      cleanup.push(() => { child.kill(); });
      let out = "";
      child.stdout.on("data", (d) => (out += d));
      child.stderr.on("data", (d) => (out += d));
      const code = await new Promise((resolve) => child.on("close", resolve));
      expect(code, origin).not.toBe(0);
      expect(out).toContain("OMHER_WEB_ORIGIN must be scheme://host[:port]");
      expect(out).not.toContain("listening on");
    }
  }, 20000);

  it("enables set -eu in the installer", () => {
    const installer = fs.readFileSync(new URL("./install-service.sh", import.meta.url), "utf8");
    expect(installer.split(/\r?\n/)).toContain("set -eu");
  });

  it.runIf(process.platform === "linux")("stops the install when the app has no version (R-3)", () => {
    const app = makeFakeBundle();
    fs.writeFileSync(path.join(app, "package.json"), JSON.stringify({ name: "omher" }));
    const { res, dest, sysLog } = runInstaller(app, installArgs);
    expect(res.status).not.toBe(0);
    expect(res.stderr).toContain("missing package version");
    expect(fs.existsSync(sysLog)).toBe(false);
    expect(fs.existsSync(path.join(dest, "package.json"))).toBe(false);
  });
});

describe("server hardening regressions", () => {
  it("requires the notification signature before checking the request even for an authenticated phone", async () => {
    const s = await serve();
    const res = await fetch(s.base + "/api/push/answer", {
      method: "POST",
      headers: { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" },
      body: JSON.stringify({ promptKey: "unknown", action: "once" }),
    });
    expect(res.status).toBe(401);
    expect(await res.json()).toMatchObject({ error: "invalid_action_token" });
  });

  it("returns 400 for protocol-relative HTTP and WebSocket upgrade URLs", async () => {
    const s = await serve();
    const rawReq = (reqText) => new Promise((resolve) => {
      const c = net.connect(s.port, "127.0.0.1", () => c.write(reqText));
      c.once("data", (d) => { resolve(d.toString().split("\r\n")[0]); c.destroy(); });
    });
    expect(await rawReq("GET //evil.example/index.html HTTP/1.1\r\nHost: x\r\n\r\n")).toBe("HTTP/1.1 400 Bad Request");
    expect(await rawReq(
      `GET //evil.example/relay?token=${PHONE}&role=phone HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`,
    )).toBe("HTTP/1.1 400 Bad Request");
  });

  it("refuses symlinks inside dist pointing outside dist", async () => {
    const dist = distDir();
    const outside = path.join(os.tmpdir(), `omher-outside-${Date.now()}.txt`);
    fs.writeFileSync(outside, "top-secret-outside");
    cleanup.push(() => fs.rmSync(outside, { force: true }));
    try {
      fs.symlinkSync(outside, path.join(dist, "assets", "leak.js"));
    } catch (err) {
      if (process.platform === "win32" && err?.code === "EPERM") return;
      throw err;
    }

    const s = await serve({ dist });
    const res = await get(s.base + "/assets/leak.js");
    expect(res.status).toBe(404);
    expect(res.body).not.toContain("top-secret-outside");
  });

  it("does not open a ghost upstream bridge connection when the client disconnects while findBridge is pending", async () => {
    const bridge = await fakeBridge();
    let releaseBridge;
    const waitBridge = new Promise((r) => { releaseBridge = r; });
    const s = await serve({ bridgeOf: async () => { await waitBridge; return bridge.url; } });

    const c = net.connect(s.port, "127.0.0.1", () => {
      c.write(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`);
    });
    await sleep(50);
    c.destroy();
    await sleep(50);
    releaseBridge();
    await sleep(100);
    expect(bridge.seen).toEqual([]);
  });

  it("tags every /bridge connection as a phone's and passes on none of its other headers", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const privateHeaders = { Authorization: "synthetic", "Proxy-Authorization": "synthetic", "X-Test-Private": "synthetic", "Sec-WebSocket-Extensions": "permessage-deflate" };
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN, "X-Omher-Client": "desktop", "X-Omher-Push": "1", "X-Omher-Way": "tailscale", ...privateHeaders });
    expect(b).not.toBeNull();
    b.send(HI);
    expect(await until(() => b.inbox.includes("echo:" + HI))).toBe(true);
    expect(bridge.seen).toEqual([{ url: `/?token=${BRIDGE_TOKEN}`, origin: undefined, cookie: undefined, client: "phone", push: undefined, way: "unknown", ext: undefined }]);
    expect(bridge.seen[0]).toMatchObject({ authorization: undefined, proxy: undefined, custom: undefined });
  });

  it("says which way a phone came in, and trusts only those that end on this computer", () => {
    const req = (headers = {}, remoteAddress = "127.0.0.1") => ({ headers: { host: "127.0.0.1:8797", ...headers }, socket: { remoteAddress } });
    const TS = "https://mac.tail1234.ts.net";
    const cases = [
      ["tailscale", req({ host: "mac.tail1234.ts.net", "x-forwarded-for": "100.64.0.2" }), TS],
      ["tailscale", req(), "https://mac.tail1234.ts.net:8443"],
      ["local", req(), "http://127.0.0.1:8797"],
      ["local", req({ host: "localhost:8797" }), "http://localhost:8797"],
      ["cloudflare", req({ "cf-ray": "1" }), TS], // any mark of Cloudflare wins over the address
      ["cloudflare", req({ "cdn-loop": "cloudflare" }), "http://127.0.0.1:8797"],
      ["cloudflare", req({ "cf-connecting-ip": "203.0.113.9" }), ORIGIN],
      ["cloudflare", req(), TS, {}], // Access is set up, so the tunnel is Cloudflare's
      ["unknown", req(), ORIGIN],
      ["unknown", req({ "tailscale-user-login": "a@b.example" }), ORIGIN], // a phone can write that itself
      ["unknown", req(), "http://mac.tail1234.ts.net"],
      ["unknown", req(), "https://mac.ts.net.evil.example"],
      ["unknown", req(), "https://evil-ts.net"],
      ["unknown", req({ "x-forwarded-for": "203.0.113.9" }), "http://127.0.0.1:8797"], // through some proxy
      ["unknown", req({ host: "omher.example" }), "http://127.0.0.1:8797"],
      ["unknown", req({}, "192.168.0.9"), "http://localhost:8797"],
    ];
    for (const [way, r, origin, access = null] of cases) expect(wayIn(r, origin, access), `${origin} ${JSON.stringify(r.headers)}`).toBe(way);
  });

  it("lets a bot wait for a phone only at an address where a phone may answer", async () => {
    const ecdh = crypto.createECDH("prime256v1");
    const p256dh = ecdh.generateKeys().toString("base64url"), auth = crypto.randomBytes(16).toString("base64url");
    const access = { verify: async () => ({ email: "a@b.example" }) };
    for (const [accepted, opts] of [
      [true, { origin: "https://mac.tail1234.ts.net" }], [true, { origin: "http://127.0.0.1:8797" }],
      [false, { origin: ORIGIN }], [false, { origin: "https://mac.tail1234.ts.net", access }],
    ]) {
      const posts = [], calls = [];
      const { push } = await serve({ ...opts, pushOpts: { askDelayMs: 0, transport: async (url) => (posts.push(url), { status: 201 }) } });
      expect(push.subscribe({ endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys: { p256dh, auth } }).ok).toBe(true);
      push.setBridgeCaller(async (op, params) => calls.push([op, params.accepted]));
      push.handleBridgeEvent({ event: "secure.waiting", bot: "kami", request_id: "r", kind: "vault.code", left_s: 60 });
      await vi.waitFor(() => expect(calls, opts.origin).toEqual([["secure.hold", accepted]]));
      expect(posts).toHaveLength(accepted ? 1 : 0);
    }
  });

  it("sends the notice when the phone's page is gone, although its last word was that the chat is open", async () => {
    const ecdh = crypto.createECDH("prime256v1");
    const p256dh = ecdh.generateKeys().toString("base64url"), auth = crypto.randomBytes(16).toString("base64url");
    const bridge = await fakeBridge();
    const s = await serve({ origin: "https://mac.tail1234.ts.net", bridgeOf: async () => bridge.url, pushOpts: { askDelayMs: 0, transport: async () => ({ status: 201 }) } });
    const page = net.connect(s.port, "127.0.0.1"); // a plain socket: a killed page says no goodbye
    page.write(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: https://mac.tail1234.ts.net\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: ${crypto.randomBytes(16).toString("base64")}\r\n\r\n`);
    await vi.waitFor(() => expect(bridge.seen).toHaveLength(1));
    const calls = [];
    s.push.subscribe({ endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys: { p256dh, auth } });
    s.push.setBridgeCaller(async (op, params) => calls.push([op, params.accepted]));
    s.push.updateFocus({ focused: true, bot: "kami", session: "" });
    s.push.handleBridgeEvent({ event: "secure.waiting", bot: "kami", request_id: "r", kind: "vault.code", left_s: 60 });
    await new Promise((r) => setTimeout(r, 1300));
    expect(calls).toEqual([]);
    page.destroy();
    await vi.waitFor(() => expect(calls).toEqual([["secure.hold", true]]), 3000);
  });

  it("passes a killed page's end on to the bridge, after what the page sent last", async () => {
    let got = Buffer.alloc(0), ended = false;
    const upstream = net.createServer((c) => {
      c.on("error", () => {});
      c.once("data", (head) => {
        const key = /sec-websocket-key: (\S+)/i.exec(String(head))[1];
        c.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64")}\r\n\r\n`);
        c.on("data", (d) => { got = Buffer.concat([got, d]); });
        c.on("end", () => { ended = true; });
      });
    });
    await new Promise((r) => upstream.listen(0, "127.0.0.1", r));
    cleanup.push(() => upstream.close());
    const s = await serve({ bridgeOf: async () => `ws://127.0.0.1:${upstream.address().port}/?token=${BRIDGE_TOKEN}` });
    const page = net.connect(s.port, "127.0.0.1");
    page.write(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: ${crypto.randomBytes(16).toString("base64")}\r\n\r\n`);
    await new Promise((r) => page.once("data", r));
    page.end(Buffer.concat([Buffer.from([0x81, 0x80 | HI.length, 0, 0, 0, 0]), Buffer.from(HI)])); // a mask of zeros leaves the text as it is
    await vi.waitFor(() => expect(ended).toBe(true));
    expect(String(got)).toContain(HI);
  });

  it("tells the bridge it is a phone once, whatever mark a changed page sends or leaves out", async () => {
    // The bridge refuses a vault password, a key and sudo by this mark alone, so no request may be without it.
    const heads = [];
    const upstream = net.createServer((c) => { c.on("error", () => {}); c.once("data", (d) => { heads.push(String(d)); c.destroy(); }); });
    await new Promise((r) => upstream.listen(0, "127.0.0.1", r));
    cleanup.push(() => upstream.close());
    const s = await serve({ bridgeOf: async () => `ws://127.0.0.1:${upstream.address().port}/?token=${BRIDGE_TOKEN}` });
    const tries = [
      "", "X-Omher-Client: desktop\r\n", "x-omher-client: \r\nX-OMHER-CLIENT: desktop\r\n", "X-Omher-Client : desktop\r\n",
      "X-Omher-Client: desktop\r\n folded\r\n", "Connection: X-Omher-Client\r\n", "Sec-WebSocket-Protocol: omher, X-Omher-Client\r\n",
      "X-Omher-Push: 1\r\n", "x-omher-push:1\r\nX-Omher-Client: phone\r\n", "Upgrade: websocket\r\n X-Omher-Push: 1\r\n",
      "X-Omher-Way: tailscale\r\n", "Connection: X-Omher-Way\r\nx-omher-way:local\r\n",
    ];
    for (const extra of tries) for (const query of ["", "&X-Omher-Client=desktop", "&scope=1%0d%0aX-Omher-Client:%20desktop"]) {
      const c = net.connect(new URL(s.ws).port, "127.0.0.1");
      c.on("error", () => {});
      c.resume();
      c.write(`GET /bridge?token=${PHONE}${query} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n${extra}Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`);
      await Promise.race([new Promise((r) => c.on("close", r)), sleep(1000)]);
      c.destroy();
    }
    // Node itself refuses the malformed ones; every one that got through carries the server's own mark and no other
    expect(heads.length).toBeGreaterThanOrEqual(tries.length);
    for (const h of heads) expect(h.split("\r\n").filter((l) => /^\s*x-omher-client/i.test(l)), h).toEqual(["X-Omher-Client: phone"]);
    for (const h of heads) expect(h.split("\r\n").filter((l) => /^\s*x-omher-way/i.test(l)), h).toEqual(["X-Omher-Way: unknown"]);
    // and none passes for the server's own push watcher, which may keep a login prompt open (rule 121)
    for (const h of heads) expect(h).not.toMatch(/x-omher-push/i);
  });

  it("passes only the ops phone-allow.json names, whatever a changed page sends", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN });
    const refused = [...REFUSED_OPS, "an.op_added_tomorrow", "constructor", ""];
    for (const [i, op] of refused.entries()) b.send(JSON.stringify({ id: `no-${i}`, op }));
    for (const [i, op] of PHONE_OPS.entries()) b.send(JSON.stringify({ id: `yes-${i}`, op }));
    // what Python would read as an op and JavaScript would not, and bytes that are not text
    b.send('{"id":"nan","op":"rooms.create","x":NaN}');
    b.send(Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from('{"id":"bin","op":"rooms.create"}')]));
    b.send(JSON.stringify({ id: "last", op: "hello" }));
    expect(await until(() => b.inbox.some((d) => d.startsWith("echo:") && d.includes('"last"')) && b.inbox.length >= refused.length + PHONE_OPS.length + 3)).toBe(true);
    const own = b.inbox.filter((d) => !d.startsWith("echo:")).map((d) => JSON.parse(d));
    expect(own.slice(0, refused.length)).toEqual(refused.map((op, i) => ({ id: `no-${i}`, ok: false, error: { code: "forbidden", message: `${op} is not available from a phone` } })));
    expect(own.slice(refused.length).map((m) => m.error.message)).toEqual(["frame is not valid JSON", "binary frames are not allowed on remote bridge links"]);
    expect(b.inbox.filter((d) => d.startsWith("echo:")).map((d) => JSON.parse(d.slice(5)).op)).toEqual([...PHONE_OPS, "hello"]);
  });

  it("joins no other bridge: ?link= is not read", async () => {
    const other = await fakeBridge();
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const b = await ws(`${s.ws}/bridge?token=${PHONE}&link=${new URL(other.url).port}`, { Origin: ORIGIN });
    b.send(HI);
    expect(await until(() => b.inbox.includes("echo:" + HI))).toBe(true);
    expect(other.seen).toEqual([]);
  });

  it("has no route that lists folders, carries a local port or serves the desktop's page", async () => {
    const s = await serve();
    const headers = { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" };
    for (const [method, p] of [["GET", "/api/dirs?path=/"], ["GET", "/api/update"], ["POST", "/api/preview/session"], ["DELETE", "/api/preview/session"], ["POST", "/api/preview/stop"], ["GET", "/preview/5173/abcdefghijklmnop/"], ["GET", "/api/anything"]]) {
      const r = await fetch(s.base + p, { method, headers, ...(method === "GET" ? {} : { body: '{"port":5173}' }) });
      expect(r.status, p).toBe(404);
      expect(await r.json(), p).toEqual({ error: "not_found" });
    }
    expect(await upgradeStatus(s.port, "/preview/5173/abcdefghijklmnop/", { Origin: ORIGIN })).toBe("HTTP/1.1 404 Not Found");
    expect((await get(s.base + "/assets/desktop.js")).status).toBe(404);
    for (const p of ["/", "/index.html"]) expect((await get(s.base + p)).body, p).not.toContain("the desktop page");
  });

  it("closes /bridge on excessive zero-length continuation fragments (DoS guard)", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const closed = await new Promise((resolve) => {
      const sock = net.connect(s.port, "127.0.0.1", () => {
        const key = Buffer.from("0123456789abcdef").toString("base64");
        sock.write(
          `GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: 127.0.0.1:${s.port}\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`,
        );
      });
      let upgraded = false;
      let buf = "";
      sock.on("data", (d) => {
        if (!upgraded) {
          buf += d.toString("latin1");
          if (buf.includes("\r\n\r\n")) {
            upgraded = true;
            const first = Buffer.from([0x01, 0x80, 1, 2, 3, 4]);
            const cont = Buffer.from([0x00, 0x80, 1, 2, 3, 4]);
            const flood = [first];
            for (let i = 0; i < 1030; i += 1) flood.push(cont);
            sock.write(Buffer.concat(flood));
          }
        }
      });
      sock.on("close", () => resolve(true));
      sock.on("error", () => resolve(true));
      setTimeout(() => { sock.destroy(); resolve(false); }, 5000);
    });
    expect(closed).toBe(true);
  });
});

// The status line an upgrade request gets, sent raw so a test controls every header.
function upgradeStatus(port, path, headers = {}) {
  return new Promise((resolve) => {
    const c = net.connect(port, "127.0.0.1", () => {
      const extra = Object.entries(headers).map(([k, v]) => k + ": " + v + "\r\n").join("");
      c.write("GET " + path + " HTTP/1.1\r\nHost: 127.0.0.1:" + port + "\r\n" + extra + "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n");
    });
    c.once("data", (d) => { resolve(d.toString("latin1").split("\r\n")[0]); c.destroy(); });
    c.on("error", () => resolve("error"));
  });
}
const b64url = (s) => Buffer.from(s, "utf8").toString("base64url");
function wsp(url, protocols, headers) {
  return new Promise((resolve) => {
    const s = new WebSocket(url, { protocols, headers });
    s.inbox = [];
    s.onmessage = (e) => s.inbox.push(e.data);
    s.onopen = () => { cleanup.push(() => s.close()); resolve(s); };
    s.onerror = () => resolve(null);
  });
}

describe("harden-remote: relay and bridge auth", () => {
  it("host relay requires loopback listener or access", async () => {
    const access = { verify: async (jwt) => { if (jwt !== "good-jwt") throw new Error("bad jwt"); return { exp: Date.now() / 1000 + 300 }; } };
    const s = await serve({ access, authLimit: { max: 3 } });
    const viaTunnel = { "Cf-Connecting-Ip": "203.0.113.9" };
    // Through the tunnel (cloudflared is on loopback too but marks each request): the host token alone is refused.
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + HOST, viaTunnel)).toBe("HTTP/1.1 403 Forbidden");
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + HOST, { "Cf-Ray": "abc" })).toBe("HTTP/1.1 403 Forbidden");
    // Through Access as well, it joins.
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + HOST, { ...viaTunnel, "Cf-Access-Jwt-Assertion": "good-jwt" })).toBe("HTTP/1.1 101 Switching Protocols");
    // Wrong host tokens lock that client out (1 refusal above + 2 here = 3), even with the right token after.
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + PHONE, { ...viaTunnel, "Cf-Access-Jwt-Assertion": "good-jwt" })).toBe("HTTP/1.1 401 Unauthorized");
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + PHONE, { ...viaTunnel, "Cf-Access-Jwt-Assertion": "good-jwt" })).toBe("HTTP/1.1 401 Unauthorized");
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + HOST, { ...viaTunnel, "Cf-Access-Jwt-Assertion": "good-jwt" })).toBe("HTTP/1.1 429 Too Many Requests");
    // The server's own webview, straight from loopback, still joins.
    expect(await upgradeStatus(s.port, "/relay?role=host&token=" + HOST)).toBe("HTTP/1.1 101 Switching Protocols");
  });

  it("phone token rides in a websocket subprotocol, not a url", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const host = await ws(s.ws + "/relay?token=" + HOST + "&role=host");
    expect(host).not.toBeNull();
    const offer = ["omher", "omher.auth." + b64url(PHONE)];
    const phone = await wsp(s.ws + "/relay?role=phone", offer, { Origin: ORIGIN });
    expect(phone).not.toBeNull();
    expect(phone.protocol).toBe("omher");
    expect(await until(() => phone.inbox.some((d) => d.includes('"up":true')))).toBe(true);
    const b = await wsp(s.ws + "/bridge", offer, { Origin: ORIGIN });
    expect(b).not.toBeNull();
    expect(b.protocol).toBe("omher");
    b.send(HI);
    expect(await until(() => b.inbox.includes("echo:" + HI))).toBe(true);
    expect(await wsp(s.ws + "/relay?role=phone", ["omher", "omher.auth." + b64url(HOST)], { Origin: ORIGIN })).toBeNull();
    expect(await wsp(s.ws + "/bridge", ["omher", "omher.auth." + b64url("x")], { Origin: ORIGIN })).toBeNull();
  });

  it("bridge close handshake completes with 1000", async () => {
    // A bridge that answers a Close with its own Close (1000), as a real one does.
    const srv = http.createServer();
    srv.on("upgrade", (req, sock) => {
      const accept = crypto.createHash("sha1").update(req.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
      sock.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + accept + "\r\n\r\n");
      sock.on("data", (d) => { if ((d[0] & 0x0f) === 8) sock.end(Buffer.from([0x88, 0x02, 0x03, 0xe8])); });
      sock.on("error", () => {});
    });
    const socks = new Set();
    srv.on("connection", (c) => { socks.add(c); c.on("close", () => socks.delete(c)); });
    await new Promise((r) => srv.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => { for (const c of socks) c.destroy(); srv.close(r); }));
    const s = await serve({ bridgeOf: async () => "ws://127.0.0.1:" + srv.address().port + "/?token=" + BRIDGE_TOKEN });
    const b = await ws(s.ws + "/bridge?token=" + PHONE, { Origin: ORIGIN });
    expect(b).not.toBeNull();
    const closed = new Promise((r) => { b.onclose = (e) => r({ code: e.code, clean: e.wasClean }); });
    b.close(1000);
    expect(await closed).toEqual({ code: 1000, clean: true });
  });

  it("oversize push body answers 413", async () => {
    const s = await serve();
    const status = await new Promise((resolve, reject) => {
      const req = http.request({ hostname: "127.0.0.1", port: s.port, method: "POST", path: "/api/push/subscribe", headers: { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json", "Content-Length": String(256 * 1024) } }, (res) => {
        res.resume();
        res.on("end", () => resolve({ status: res.statusCode, connection: res.headers.connection }));
      });
      req.on("error", reject);
      const chunk = Buffer.alloc(64 * 1024, 0x20);
      for (let i = 0; i < 4; i += 1) req.write(chunk);
      req.end();
    });
    expect(status).toEqual({ status: 413, connection: "close" });
  });

  it("served scripts match build id", async () => {
    const remote = copyRemote(scratch("omher-build-"));
    const { startServer: start } = await import(pathToFileURL(path.join(remote, "server.mjs")).href + "?v=served");
    const s = await start({ dist: distDir(), stateDir: scratch("omher-state-"), origin: ORIGIN, phoneToken: PHONE, hostToken: HOST });
    cleanup.push(s.close);
    const base = "http://127.0.0.1:" + s.port;
    const page = (await get(base + "/")).body;
    const sw = (await get(base + "/sw.js")).body;
    // A deploy edits the files under a running server: it keeps serving the bytes its build id names.
    for (const f of ["wire.js", "phone.js", path.join("pwa", "sw.js")]) fs.appendFileSync(path.join(remote, f), "\n// changed\n");
    const stripNonce = (html) => html.replace(/ nonce="[A-Za-z0-9+/=]+"/g, "");
    expect(stripNonce((await get(base + "/")).body)).toBe(stripNonce(page));
    expect((await get(base + "/sw.js")).body).toBe(sw);
    expect(page).not.toContain("// changed");
  });

  it("wrong secrets lock the client out, on every route that takes one", async () => {
    const s = await serve({ authLimit: { max: 3 } });
    for (let i = 0; i < 2; i += 1) expect((await fetch(s.base + "/api/push/vapid", { headers: { "X-Omher-Token": HOST } })).status).toBe(401);
    expect(await upgradeStatus(s.port, "/bridge?token=" + HOST, { Origin: ORIGIN })).toBe("HTTP/1.1 401 Unauthorized");
    const locked = await fetch(s.base + "/api/push/vapid", { headers: { "X-Omher-Token": PHONE } });
    expect(locked.status).toBe(429);
    expect(Number(locked.headers.get("retry-after"))).toBeGreaterThan(0);
    expect(await upgradeStatus(s.port, "/bridge?token=" + PHONE, { Origin: ORIGIN })).toBe("HTTP/1.1 429 Too Many Requests");
  });

  it("stamps the page's own inline script with the CSP nonce", async () => {
    const dist = distDir();
    fs.writeFileSync(path.join(dist, "phone", "phone.html"), "<!doctype html><html><head><title>omher</title><script>window.__ok=1;</script></head><body></body></html>");
    const s = await serve({ dist });
    const page = await get(s.base + "/");
    const nonce = /'nonce-([A-Za-z0-9+/=]+)'/.exec(page.headers.get("content-security-policy"))?.[1];
    expect(nonce).toBeTruthy();
    expect(page.body).toContain(`<script nonce="${nonce}">window.__ok=1;</script>`);
  });
});
