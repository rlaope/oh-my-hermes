import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { afterEach, describe, expect, it } from "vitest";
import { makeFakeBundle, runInstaller, installArgs } from "./installerFixture.mjs";
import { PHONE_REFUSED_BRIDGE_OPS, startServer } from "./server.mjs";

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
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "omher-dist-"));
  fs.mkdirSync(path.join(dir, "assets"));
  fs.writeFileSync(path.join(dir, "index.html"), "<!doctype html><html><head><title>omher</title></head><body></body></html>");
  fs.writeFileSync(path.join(dir, "assets", "app.js"), "console.log(1)");
  fs.mkdirSync(path.join(dir, "assets", "pdfjs-test"));
  fs.writeFileSync(path.join(dir, "assets", "pdfjs-test", "pdf.worker.min.mjs"), "export {};");
  fs.writeFileSync(path.join(dir, "assets", "pdfjs-test", "decoder.wasm"), Buffer.from([0, 97, 115, 109]));
  fs.writeFileSync(path.join(os.tmpdir(), "omher-secret.txt"), "secret");
  cleanup.push(() => fs.rmSync(dir, { recursive: true, force: true }));
  cleanup.push(() => fs.rmSync(path.join(os.tmpdir(), "omher-secret.txt"), { force: true }));
  return dir;
}

// A stand-in bridge: a WebSocket server on 127.0.0.1 that, like omher_bridge.py, takes only its token,
// and echoes text back with the request path it saw.
async function fakeBridge() {
  const seen = [];
  const server = http.createServer();
  server.on("upgrade", (req, sock) => {
    seen.push({ url: req.url, origin: req.headers.origin, cookie: req.headers.cookie, client: req.headers["x-omher-client"],
      ext: req.headers["sec-websocket-extensions"], authorization: req.headers.authorization,
      proxy: req.headers["proxy-authorization"], custom: req.headers["x-test-private"] });
    if (new URL(req.url, "http://b").searchParams.get("token") !== BRIDGE_TOKEN) { sock.end("HTTP/1.1 403 Forbidden\r\n\r\n"); return; }
    const key = req.headers["sec-websocket-key"];
    const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
    sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    sock.on("data", (d) => {
      // One small masked text frame in, the same text out unmasked.
      const len = d[1] & 127, mask = d.subarray(2, 6), body = Buffer.from(d.subarray(6, 6 + len).map((b, i) => b ^ mask[i & 3]));
      const out = Buffer.from("echo:" + body.toString());
      sock.write(Buffer.concat([Buffer.from([0x81, out.length]), out]));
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

  it("carries the terminals the server runs, as the host lists them, and none when the host does not answer in time", async () => {
    const s = await serve();
    const listed = (body) => JSON.parse(/window\.__OMHER_REMOTE_SESSIONS__=(.*?);\n/.exec(body)[1]);
    expect(listed((await get(s.base + "/")).body)).toEqual([]); // no host

    const terms = [{ id: 3, agent: "shell", cwd: "/w/</script><script>alert(1)</script>", link: "abcd2345wx", listed: true }];
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.cmd === "remote_sessions") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: terms }));
    };
    await sleep(100);
    const page = (await get(s.base + "/")).body;
    expect(listed(page)).toEqual(terms);
    expect(page.match(/<\/script>/g)).toHaveLength(1); // the folder's name stays inside the one script

    host.onmessage = () => {}; // a host that never answers
    const t = Date.now();
    expect(listed((await get(s.base + "/")).body)).toEqual([]);
    expect(Date.now() - t).toBeLessThan(2500);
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

describe("/api/dirs", () => {
  function tree() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "omher-tree-"));
    for (const d of ["b", "a", ".hidden", "a/inner"]) fs.mkdirSync(path.join(dir, d));
    fs.writeFileSync(path.join(dir, "file.txt"), "contents");
    fs.symlinkSync(path.join(dir, "a"), path.join(dir, "link-to-a"), process.platform === "win32" ? "junction" : "dir");
    cleanup.push(() => fs.rmSync(dir, { recursive: true, force: true }));
    return dir;
  }
  const dirs = (s, q, headers = { "X-Omher-Token": PHONE, Origin: ORIGIN }) =>
    fetch(`${s.base}/api/dirs?${new URLSearchParams(q)}`, { headers }).then(async (r) => ({ status: r.status, body: await r.json() }));

  it("lists a folder's folders by name, sorted, without files or hidden folders unless asked", async () => {
    const s = await serve();
    const dir = tree();
    const r = await dirs(s, { path: dir });
    expect(r.status).toBe(200);
    expect(r.body).toMatchObject({ path: dir, parent: path.dirname(dir), dirs: ["a", "b", "link-to-a"] });
    expect(JSON.stringify(r.body)).not.toContain("file.txt");
    expect((await dirs(s, { path: dir, hidden: "1" })).body.dirs).toEqual([".hidden", "a", "b", "link-to-a"]);
    expect((await dirs(s, { path: "" })).body.path).toBe(os.homedir());
    expect((await dirs(s, { path: "/" })).body.parent).toBeNull();
  });

  it("refuses without the phone token header or from another origin, and says why a path cannot be listed", async () => {
    const s = await serve();
    const dir = tree();
    expect((await dirs(s, { path: dir }, { Origin: ORIGIN })).status).toBe(401);
    expect((await dirs(s, { path: dir }, { "X-Omher-Token": HOST, Origin: ORIGIN })).status).toBe(401);
    expect((await dirs(s, { path: dir }, { "X-Omher-Token": PHONE, Origin: "https://evil.example" })).status).toBe(401);
    expect((await dirs(s, { path: dir }, { "X-Omher-Token": PHONE })).status).toBe(200); // same-origin GET: no Origin
    expect((await dirs(s, { path: dir, token: PHONE }, { Origin: ORIGIN })).status).toBe(401); // not in the query
    expect(await dirs(s, { path: "relative/dir" })).toEqual({ status: 400, body: { error: "not an absolute path" } });
    expect(await dirs(s, { path: path.join(dir, "missing") })).toEqual({ status: 400, body: { error: "no such folder" } });
    expect(await dirs(s, { path: path.join(dir, "file.txt") })).toEqual({ status: 400, body: { error: "not a folder" } });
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
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "ping", args: {} }));
    expect(await until(() => phone.inbox.some((d) => d.includes('"pong"')))).toBe(true);
  });

  it("joins the page's bridge socket to the real bridge with the bridge's own token, which the phone never sees", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN, Cookie: "CF_Authorization=x" });
    expect(b).not.toBeNull();
    b.send("hi");
    expect(await until(() => b.inbox.includes("echo:hi"))).toBe(true);
    expect(bridge.seen).toEqual([{ url: `/?token=${BRIDGE_TOKEN}`, origin: undefined, cookie: undefined, client: "phone", ext: undefined }]);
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
    b.send("x");
    expect(await until(() => b.inbox.includes("echo:x"))).toBe(true);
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

  it("joins a link only when the server's app made it with remote_check, and with that link's own token", async () => {
    const remote = await fakeBridge(); // stands in for another server's bridge at the end of an ssh forward
    const remotePort = new URL(remote.url).port;
    const s = await serve({ bridgeOf: async () => "ws://127.0.0.1:1/?token=unused" });
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remote.url } }));
    };
    // Before any remote_check: refused.
    expect(await ws(`${s.ws}/bridge?token=${PHONE}&link=${remotePort}`, { Origin: ORIGIN })).toBeNull();

    const phone = await ws(`${s.ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));

    const b = await ws(`${s.ws}/bridge?token=${PHONE}&link=${remotePort}`, { Origin: ORIGIN });
    expect(b).not.toBeNull();
    b.send(JSON.stringify({ id: "hello-1", op: "bots.list" }));
    expect(await until(() => b.inbox.some((d) => d.includes("echo:") && d.includes('"hello-1"')))).toBe(true);
    expect(remote.seen.map((x) => x.url)).toEqual([`/?token=${BRIDGE_TOKEN}`]);
    // Another loopback port stays closed.
    expect(await ws(`${s.ws}/bridge?token=${PHONE}&link=22`, { Origin: ORIGIN })).toBeNull();
  });

  it("refuses an upgrade on any other path", async () => {
    const s = await serve();
    expect(await ws(`${s.ws}/elsewhere?token=${PHONE}`, { Origin: ORIGIN })).toBeNull();
  });
});

describe("/api/update", () => {
  async function feedServer(body, status = 200) {
    const srv = http.createServer((_q, r) => {
      r.writeHead(status, { "Content-Type": "application/json" });
      r.end(typeof body === "string" ? body : JSON.stringify(body));
    });
    await new Promise((r) => srv.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => srv.close(r)));
    return `http://127.0.0.1:${srv.address().port}/latest.json`;
  }

  it("checks the configured omher update feed, requires the phone token, and returns null when none is newer", async () => {
    const feed = await feedServer({ version: "0.2.0" });
    const s = await serve({ updateFeed: feed, appVersion: "0.1.0" });
    expect((await fetch(`${s.base}/api/update`, { headers: { Origin: ORIGIN } })).status).toBe(401);
    const hit = await fetch(`${s.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(hit.status).toBe(200);
    expect(await hit.json()).toEqual({ update: { version: "0.2.0" } });
    expect((await get(s.base + "/")).body).toContain("window.__OMHER_UPDATE_CHANNEL__=true;");

    const same = await serve({ updateFeed: feed, appVersion: "0.2.0" });
    const sameRes = await fetch(`${same.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(await sameRes.json()).toEqual({ update: null });

    const preFeed = await feedServer({ version: "0.2.0-alpha.10" });
    const pre = await serve({ updateFeed: preFeed, appVersion: "0.2.0-alpha.2" });
    const preRes = await fetch(`${pre.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(await preRes.json()).toEqual({ update: { version: "0.2.0-alpha.10" } });

    const preOlderFeed = await feedServer({ version: "0.2.0-alpha.2" });
    const preOlder = await serve({ updateFeed: preOlderFeed, appVersion: "0.2.0-alpha.10" });
    const preOlderRes = await fetch(`${preOlder.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(await preOlderRes.json()).toEqual({ update: null });

    const off = await serve();
    const offRes = await fetch(`${off.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(await offRes.json()).toEqual({ update: null });
    expect((await get(off.base + "/")).body).toContain("window.__OMHER_UPDATE_CHANNEL__=false;");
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
      if (m.cmd === "remote_sessions") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: [] }));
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
    expect(asked).toEqual(["remote_sessions", "remote_sessions"]);
  });
});

// A copy of the web server's files under `dir` (as the installer lays them out in /opt/omher-remote/remote),
// with `change(name, text)` able to alter one.
const SERVER_FILES = ["server.mjs", "relay.mjs", "access.mjs", "push.mjs", "wire.js", "phone.js", "phone-local.json", "pwa/sw.js"];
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

  it("starts from a folder with a space in its name and reads the installed package version", async () => {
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

    // the feed offers exactly the installed version: nothing is newer
    const feed = http.createServer((_q, r) => { r.writeHead(200, { "Content-Type": "application/json" }); r.end(JSON.stringify({ version: app.version })); });
    await new Promise((r) => feed.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => feed.close(r)));
    const port = await freePort();
    const env = {
      PATH: process.env.PATH, OMHER_ACCESS: "off", OMHER_WEB_PORT: String(port), OMHER_DIST: distDir(), OMHER_STATE_DIR: scratch("omher-state-"), OMHER_WEB_ORIGIN: ORIGIN,
      OMHER_PHONE_TOKEN: PHONE, OMHER_HOST_TOKEN: HOST, OMHER_UPDATE_FEED: `http://127.0.0.1:${feed.address().port}/latest.json`,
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
    const r = await fetch(`http://127.0.0.1:${port}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(await r.json()).toEqual({ update: null });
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

  it("keeps paths, preview session identifiers and verifier detail out of rejected Access logs", async () => {
    const logs = [];
    const s = await serve({
      access: { verify: async () => { throw new Error("private verification detail"); } },
      log: (...args) => logs.push(args),
    });
    const path = "/preview/5012/mock-preview-identifier/private-document?draft=private";
    expect((await fetch(s.base + path)).status).toBe(403);
    expect(await ws(s.ws + path, { Origin: ORIGIN })).toBeNull();
    expect((await fetch(s.base + "/private-resource")).status).toBe(403);
    expect(logs).toEqual([
      ["refused", "Access HTTP"],
      ["refused", "Access upgrade"],
      ["refused", "Access HTTP"],
    ]);
  });

  it("validates strict integer ports on /bridge link query, caps /api/update feed size, and redacts tokens in error logs", async () => {
    const logs = [];
    const hugeFeed = http.createServer((_q, r) => {
      r.writeHead(200, { "Content-Type": "application/json" });
      r.end(JSON.stringify({ version: "9.9.9", pad: "a".repeat(80 * 1024) }));
    });
    await new Promise((r) => hugeFeed.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => hugeFeed.close(r)));

    let bridgeLookups = 0;
    const s = await serve({
      updateFeed: `http://127.0.0.1:${hugeFeed.address().port}/latest.json`,
      appVersion: "0.1.0",
      bridgeOf: async () => { bridgeLookups++; throw new Error("failed ws://127.0.0.1:9999/?token=supersecret123 for ops@example.com"); },
      log: (...a) => logs.push(a.join(" ")),
    });

    const rawBridge = (reqText) => new Promise((resolve) => {
      const c = net.connect(s.port, "127.0.0.1", () => c.write(reqText));
      c.once("data", (d) => { resolve(d.toString().split("\r\n")[0]); c.destroy(); });
    });
    expect(await rawBridge(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: h2c\r\nConnection: Upgrade\r\n\r\n`)).toBe("HTTP/1.1 400 Bad Request");
    expect(await rawBridge(`GET /bridge?token=${PHONE} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n`)).toBe("HTTP/1.1 400 Bad Request");
    expect(bridgeLookups).toBe(0);

    for (const badLink of ["1e2", "%20", "0", "70000", "0123", "-5"]) {
      expect(await ws(`${s.ws}/bridge?token=${PHONE}&link=${badLink}`, { Origin: ORIGIN }), badLink).toBeNull();
    }

    const upd = await fetch(`${s.base}/api/update`, { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
    expect(upd.status).toBe(502);
    expect(await upd.json()).toEqual({ error: "feed-unavailable" });

    expect(await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN })).toBeNull();
    await until(() => logs.length > 0);
    expect(logs.join("\n")).not.toContain("supersecret123");
    expect(logs.join("\n")).toContain("token=[REDACTED]");
    expect(logs.join("\n")).not.toContain("ops@example.com");
    expect(logs.join("\n")).toContain("[REDACTED_EMAIL]");
  });

  it("tags local /bridge connections as phone, strips spoofed client headers, and blocks bots.routes_set on /bridge?link=", async () => {
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const privateHeaders = { Authorization: "synthetic", "Proxy-Authorization": "synthetic", "X-Test-Private": "synthetic" };
    const b = await ws(`${s.ws}/bridge?token=${PHONE}`, { Origin: ORIGIN, "X-Omher-Client": "desktop", ...privateHeaders });
    expect(b).not.toBeNull();
    b.send("ok");
    expect(await until(() => b.inbox.includes("echo:ok"))).toBe(true);
    expect(bridge.seen).toEqual([{ url: `/?token=${BRIDGE_TOKEN}`, origin: undefined, cookie: undefined, client: "phone", ext: undefined }]);

    expect(bridge.seen[0]).toMatchObject({ authorization: undefined, proxy: undefined, custom: undefined });
    // Link bridge: blocks bots.routes_set in server.mjs before any byte reaches the remote bridge, fails closed on
    // non-JSON (`NaN` Python parser mismatch) and binary frames, strips Sec-WebSocket-Extensions, and allows reads.
    const remote = await fakeBridge();
    const remotePort = new URL(remote.url).port;
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remote.url } }));
    };
    const phone = await ws(`${s.ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));

    const linkWs = await ws(`${s.ws}/bridge?token=${PHONE}&link=${remotePort}`, { Origin: ORIGIN, ...privateHeaders, "Sec-WebSocket-Extensions": "permessage-deflate" });
    expect(linkWs).not.toBeNull();
    expect(remote.seen[0].ext).toBeUndefined();
    expect(remote.seen[0]).toMatchObject({ authorization: undefined, proxy: undefined, custom: undefined });
    linkWs.send(JSON.stringify({ id: "req-1", op: "bots.routes_set", bot: "kami", action: "add" }));
    expect(await until(() => linkWs.inbox.some((d) => d.includes('"req-1"')))).toBe(true);
    const errReply = JSON.parse(linkWs.inbox.find((d) => d.includes('"req-1"')));
    expect(errReply).toEqual({
      id: "req-1",
      ok: false,
      error: { code: "forbidden", message: "bots.routes_set is not available from a phone" },
    });
    // Fail-closed: Python-parseable NaN JSON and binary UTF-8 BOM payloads must never reach the remote bridge.
    linkWs.send('{"id":"req-nan","op":"bots.routes_set","x":NaN}');
    expect(await until(() => linkWs.inbox.some((d) => d.includes('"frame is not valid JSON"')))).toBe(true);
    linkWs.send(Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from('{"id":"req-bin","op":"bots.routes_set"}')]));
    expect(await until(() => linkWs.inbox.some((d) => d.includes('"binary frames are not allowed')))).toBe(true);
    // Allowed read still passes through to the remote bridge.
    linkWs.send(JSON.stringify({ id: "req-2", op: "bots.routes", bot: "kami" }));
    expect(await until(() => linkWs.inbox.some((d) => d.includes("echo:") && d.includes('"req-2"')))).toBe(true);
    expect(linkWs.inbox.some((d) => d.includes("echo:") && d.includes("bots.routes_set"))).toBe(false);
  });

  it("closes /bridge?link= on excessive zero-length continuation fragments (DoS guard)", async () => {
    const remote = await fakeBridge();
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const remotePort = new URL(remote.url).port;
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remote.url } }));
    };
    const phone = await ws(`${s.ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));

    const closed = await new Promise((resolve) => {
      const sock = net.connect(s.port, "127.0.0.1", () => {
        const key = Buffer.from("0123456789abcdef").toString("base64");
        sock.write(
          `GET /bridge?token=${PHONE}&link=${remotePort} HTTP/1.1\r\nHost: 127.0.0.1:${s.port}\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`,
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

describe("phone-refused bridge ops", () => {
  it("are the same list in the web server and in the bridge's PHONE_REFUSED_OPS", async () => {
    const { PHONE_REFUSED_BRIDGE_OPS } = await import("./server.mjs");
    const bridge = fs.readFileSync(new URL("../bridge/omher_bridge.py", import.meta.url), "utf8");
    const set = /^    PHONE_REFUSED_OPS = frozenset\(\{([^}]*)\}\)$/m.exec(bridge);
    expect(set).toBeTruthy();
    const ops = [...set[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    expect([...PHONE_REFUSED_BRIDGE_OPS].sort()).toEqual(ops.sort());
    expect(ops.length).toBeGreaterThan(0);
  });
});

describe("authenticated mobile preview proxy (/api/preview/* & /preview/*)", () => {
  async function fakeDevApp() {
    const seenHttp = [];
    const seenWs = [];
    let closed = false;
    const srv = http.createServer((req, res) => {
      if (req.url === "/held") {
        res.on("close", () => { closed = true; });
        res.writeHead(200, { "Content-Type": "application/octet-stream" });
        res.write("part");
        return;
      }
      seenHttp.push({ method: req.method, url: req.url, headers: { ...req.headers } });
      if (req.url === "/redirect") {
        res.writeHead(302, { Location: "/app", "Set-Cookie": "evil=1; Path=/" });
        res.end();
        return;
      }
      if (req.url === "/api/echo" && req.method === "POST") {
        const chunks = [];
        req.on("data", (c) => chunks.push(c));
        req.on("end", () => {
          res.writeHead(200, { "Content-Type": "application/json", "Set-Cookie": "leak=1" });
          res.end(JSON.stringify({ echoed: Buffer.concat(chunks).toString("utf8") }));
        });
        return;
      }
      res.writeHead(200, {
        "Content-Type": "text/html; charset=utf-8",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
        "Set-Cookie": "dev_sess=secret; Path=/",
      });
      res.end("<!doctype html><html><head><title>DevApp</title></head><body><h1>Hello Dev</h1></body></html>");
    });
    srv.on("upgrade", (req, sock) => {
      seenWs.push({ url: req.url, headers: { ...req.headers } });
      const key = req.headers["sec-websocket-key"];
      const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
      if (req.url === "/hmr-smuggle") {
        sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\nSet-Cookie: smuggled=1; Path=/\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
        return;
      }
      if (req.url === "/hmr-status-smuggle") {
        sock.write(`HTTP/1.1 101 Switching Protocols\nSet-Cookie: smuggled=2; Path=/\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
        return;
      }
      sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\nSet-Cookie: ws_poison=1; Path=/\r\n\r\n`);
      sock.on("data", (d) => {
        const len = d[1] & 127;
        const mask = d.subarray(2, 6);
        const body = Buffer.from(d.subarray(6, 6 + len).map((b, i) => b ^ mask[i & 3]));
        const out = Buffer.from("hmr:" + body.toString("utf8"));
        sock.write(Buffer.concat([Buffer.from([0x81, out.length]), out]));
      });
    });
    const sockets = new Set();
    srv.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
    await new Promise((r) => srv.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => { for (const s of sockets) s.destroy(); srv.close(r); }));
    return { port: srv.address().port, seenHttp, seenWs, streamClosed: () => closed };
  }

  it("revoking a preview closes its HTTP stream and HMR without disturbing a sibling tab", async () => {
    const dev = await fakeDevApp();
    const s = await serve({ allowedPortsOf: async () => [dev.port] });
    const headers = { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" };
    const issue = () => fetch(s.base + "/api/preview/session", {
      method: "POST", headers, body: JSON.stringify({ port: dev.port }),
    }).then(r => r.json());
    const a = await issue(), b = await issue();
    const first = await ws(s.ws + a.url + "hmr", { Origin: "null" });
    const sibling = await ws(s.ws + b.url + "hmr", { Origin: "null" });
    expect(first).not.toBeNull();
    expect(sibling).not.toBeNull();
    const stream = await fetch(s.base + a.url + "held");
    const ended = stream.text().then(() => true, () => true);
    const stopped = await fetch(s.base + "/api/preview/stop", {
      method: "POST", headers, body: JSON.stringify({ port: dev.port, token: a.token }),
    });
    expect(stopped.status).toBe(200);
    expect(await until(() => first.readyState === WebSocket.CLOSED && dev.streamClosed(), 1500)).toBe(true);
    await ended;
    sibling.send("other");
    expect(await until(() => sibling.inbox.includes("hmr:other"))).toBe(true);
  });

  it("refuses unauthenticated requests, wrong origin, unlisted ports, and omher own/bridge ports", async () => {
    const dev = await fakeDevApp();
    const bridge = await fakeBridge();
    const bridgePort = Number(new URL(bridge.url).port);
    const access = { verify: async (jwt) => { if (jwt !== "good-jwt") throw new Error("bad jwt"); return { exp: Date.now() / 1000 + 300 }; } };
    let allowed = [dev.port, bridgePort];
    const s = await serve({
      access,
      bridgeOf: async () => bridge.url,
      allowedPortsOf: async () => [...allowed, s.port],
    });
    const auth = { "Cf-Access-Jwt-Assertion": "good-jwt", "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" };

    // Missing Access JWT -> 403
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" }, body: JSON.stringify({ port: dev.port }) })).status).toBe(403);
    // Missing or wrong phone token -> 401
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: { "Cf-Access-Jwt-Assertion": "good-jwt", Origin: ORIGIN, "Content-Type": "application/json" }, body: JSON.stringify({ port: dev.port }) })).status).toBe(401);
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: { ...auth, "X-Omher-Token": HOST }, body: JSON.stringify({ port: dev.port }) })).status).toBe(401);
    // Wrong Origin -> 401
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: { ...auth, Origin: "https://evil.example" }, body: JSON.stringify({ port: dev.port }) })).status).toBe(401);
    // Privileged / invalid ports -> 400
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: auth, body: JSON.stringify({ port: 80 }) })).status).toBe(400);
    // Unlisted port (SSRF) -> 403
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: auth, body: JSON.stringify({ port: 54321 }) })).status).toBe(403);
    // Bridge port and omher's own server/relay port -> 403 even if listed
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: auth, body: JSON.stringify({ port: bridgePort }) })).status).toBe(403);
    expect((await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: auth, body: JSON.stringify({ port: s.port }) })).status).toBe(403);
    // Existing omher page security headers and 405 gate remain untouched
    const mainPage = await fetch(`${s.base}/`, { headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } });
    expect(mainPage.headers.get("x-frame-options")).toBe("DENY");
    expect(mainPage.headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
    expect((await fetch(`${s.base}/`, { method: "POST", headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } })).status).toBe(405);
  });

  it("proxies HTTP and HMR WebSocket to 127.0.0.1, strips cookies/secrets, rewrites CSP/base, and revokes on stop", async () => {
    const dev = await fakeDevApp();
    const bridge = await fakeBridge();
    const access = { verify: async (jwt) => { if (jwt !== "good-jwt") throw new Error("bad jwt"); return { exp: Date.now() / 1000 + 300 }; } };
    let activePorts = [dev.port];
    const s = await serve({
      access,
      bridgeOf: async () => bridge.url,
      allowedPortsOf: async () => activePorts,
    });
    const auth = { "Cf-Access-Jwt-Assertion": "good-jwt", "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" };

    const minted = await fetch(`${s.base}/api/preview/session`, { method: "POST", headers: auth, body: JSON.stringify({ port: dev.port }) });
    expect(minted.status).toBe(200);
    const session = await minted.json();
    expect(session.port).toBe(dev.port);
    expect(session.sandbox).toBe(true);
    expect(session.url).toMatch(new RegExp(`^/preview/${dev.port}/[A-Za-z0-9_-]{24,}/$`));

    // Invalid token or missing JWT on /preview/ -> 403
    expect((await fetch(`${s.base}/preview/${dev.port}/wrongtoken1234567890/`, { headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } })).status).toBe(403);
    expect((await fetch(`${s.base}${session.url}`)).status).toBe(403);

    // Valid HTTP GET: strips sensitive request headers & upstream Set-Cookie/X-Frame-Options, sets frame-ancestors 'self' + <base>
    const res = await fetch(`${s.base}${session.url}`, {
      headers: {
        "Cf-Access-Jwt-Assertion": "good-jwt",
        Cookie: "CF_Authorization=topsecret",
        Authorization: "Bearer supersecret",
        "X-Omher-Token": PHONE,
      },
    });
    expect(res.status).toBe(200);
    expect(res.headers.get("set-cookie")).toBeNull();
    expect(res.headers.get("x-frame-options")).toBeNull();
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(res.headers.get("content-security-policy")).toContain("frame-ancestors 'self'");
    expect(res.headers.get("content-security-policy")).toContain("sandbox allow-scripts allow-forms allow-popups");
    expect(res.headers.get("content-security-policy")).not.toContain("allow-same-origin");
    expect(res.headers.get("content-security-policy")).not.toContain("frame-ancestors 'none'");
    const html = await res.text();
    expect(html).toContain(`<base href="${session.url}">`);
    expect(html).toContain("Hello Dev");
    expect(dev.seenHttp[0].headers.cookie).toBeUndefined();
    expect(dev.seenHttp[0].headers["cf-access-jwt-assertion"]).toBeUndefined();
    expect(dev.seenHttp[0].headers.authorization).toBeUndefined();
    expect(dev.seenHttp[0].headers["x-omher-token"]).toBeUndefined();

    // Valid POST through preview proxy also works & strips Set-Cookie
    const postRes = await fetch(`${s.base}${session.url}api/echo`, {
      method: "POST",
      headers: { "Cf-Access-Jwt-Assertion": "good-jwt", "Content-Type": "text/plain" },
      body: "ping",
    });
    expect(postRes.status).toBe(200);
    expect(postRes.headers.get("set-cookie")).toBeNull();
    expect(await postRes.json()).toEqual({ echoed: "ping" });

    // Valid HMR WebSocket upgrade (including Origin: null from sandboxed iframe)
    const hmr = await ws(`${s.ws}${session.url}hmr?v=1`, {
      "Proxy-Authorization": "synthetic", "X-Test-Private": "synthetic",
      "Cf-Access-Jwt-Assertion": "good-jwt",
      Origin: "null",
      Cookie: "CF_Authorization=topsecret",
      Authorization: "Bearer supersecret",
    });
    expect(hmr).not.toBeNull();
    hmr.send("reload");
    expect(await until(() => hmr.inbox.includes("hmr:reload"))).toBe(true);
    expect(dev.seenWs[0].url).toBe("/hmr?v=1");
    expect(dev.seenWs[0].headers.cookie).toBeUndefined();
    expect(dev.seenWs[0].headers.authorization).toBeUndefined();
    expect(dev.seenWs[0].headers["proxy-authorization"]).toBeUndefined();
    expect(dev.seenWs[0].headers["x-test-private"]).toBeUndefined();
    expect(dev.seenWs[0].headers["cf-access-jwt-assertion"]).toBeUndefined();

    // Verify raw 101 upgrade response strips upstream Set-Cookie header
    const raw101 = await new Promise((resolve, reject) => {
      const sock = net.connect(s.port, "127.0.0.1", () => {
        sock.write(
          `GET ${session.url}hmr-cookie HTTP/1.1\r\nHost: 127.0.0.1:${s.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nOrigin: null\r\nCf-Access-Jwt-Assertion: good-jwt\r\n\r\n`,
        );
      });
      let acc = "";
      sock.on("data", (d) => {
        acc += d.toString("latin1");
        if (acc.includes("\r\n\r\n")) {
          sock.destroy();
          resolve(acc.split("\r\n\r\n")[0]);
        }
      });
      sock.on("error", reject);
    });
    expect(raw101).toContain("HTTP/1.1 101");
    expect(raw101.toLowerCase()).not.toContain("set-cookie");

    // Verify bare-LF Set-Cookie header smuggling on 101 upgrade is rejected with 502
    const smuggledResp = await new Promise((resolve, reject) => {
      const sock = net.connect(s.port, "127.0.0.1", () => {
        sock.write(
          `GET ${session.url}hmr-smuggle HTTP/1.1\r\nHost: 127.0.0.1:${s.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nOrigin: null\r\nCf-Access-Jwt-Assertion: good-jwt\r\n\r\n`,
        );
      });
      let acc = "";
      sock.on("data", (d) => {
        acc += d.toString("latin1");
        if (acc.includes("\r\n\r\n")) {
          sock.destroy();
          resolve(acc.split("\r\n\r\n")[0]);
        }
      });
      sock.on("error", reject);
    });
    expect(smuggledResp).toContain("502 Bad Gateway");
    expect(smuggledResp.toLowerCase()).not.toContain("set-cookie");

    // Verify bare-LF Set-Cookie header smuggling on 101 status line is also rejected with 502
    const smuggledStatusResp = await new Promise((resolve, reject) => {
      const sock = net.connect(s.port, "127.0.0.1", () => {
        sock.write(
          `GET ${session.url}hmr-status-smuggle HTTP/1.1\r\nHost: 127.0.0.1:${s.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nOrigin: null\r\nCf-Access-Jwt-Assertion: good-jwt\r\n\r\n`,
        );
      });
      let acc = "";
      sock.on("data", (d) => {
        acc += d.toString("latin1");
        if (acc.includes("\r\n\r\n")) {
          sock.destroy();
          resolve(acc.split("\r\n\r\n")[0]);
        }
      });
      sock.on("error", reject);
    });
    expect(smuggledStatusResp).toContain("502 Bad Gateway");
    expect(smuggledStatusResp.toLowerCase()).not.toContain("set-cookie");

    // Invalid token on HMR WebSocket -> refused
    expect(await ws(`${s.ws}/preview/${dev.port}/invalidtoken12345678/hmr`, { "Cf-Access-Jwt-Assertion": "good-jwt", Origin: ORIGIN })).toBeNull();

    // If port disappears from active term_ports, live token is immediately refused
    activePorts = [];
    expect((await fetch(`${s.base}${session.url}`, { headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } })).status).toBe(403);
    activePorts = [dev.port];
    expect((await fetch(`${s.base}${session.url}`, { headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } })).status).toBe(200);

    // Stopping preview session revokes token
    const stopped = await fetch(`${s.base}/api/preview/stop`, { method: "POST", headers: auth, body: JSON.stringify({ port: dev.port }) });
    expect(stopped.status).toBe(200);
    expect((await fetch(`${s.base}${session.url}`, { headers: { "Cf-Access-Jwt-Assertion": "good-jwt" } })).status).toBe(403);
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
    b.send("hi");
    expect(await until(() => b.inbox.includes("echo:hi"))).toBe(true);
    expect(await wsp(s.ws + "/relay?role=phone", ["omher", "omher.auth." + b64url(HOST)], { Origin: ORIGIN })).toBeNull();
    expect(await wsp(s.ws + "/bridge", ["omher", "omher.auth." + b64url("x")], { Origin: ORIGIN })).toBeNull();
  });

  it("bridge close handshake completes with 1000", async () => {
    // Another server's bridge that answers a Close with its own Close (1000), as a real one does.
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
    const remotePort = srv.address().port;
    const s = await serve({ bridgeOf: async () => "ws://127.0.0.1:1/?token=unused" });
    const host = await ws(s.ws + "/relay?token=" + HOST + "&role=host");
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: "ws://127.0.0.1:" + remotePort + "/?token=" + BRIDGE_TOKEN } }));
    };
    const phone = await ws(s.ws + "/relay?token=" + PHONE + "&role=phone", { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));
    const b = await ws(s.ws + "/bridge?token=" + PHONE + "&link=" + remotePort, { Origin: ORIGIN });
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

  it("update feed is cached", async () => {
    let hits = 0;
    const feed = http.createServer((_q, r) => { hits += 1; r.writeHead(200, { "Content-Type": "application/json" }); r.end(JSON.stringify({ version: "999.0.0" })); });
    await new Promise((r) => feed.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => feed.close(r)));
    const s = await serve({ updateFeed: "http://127.0.0.1:" + feed.address().port + "/latest.json", appVersion: "1.0.0" });
    for (let i = 0; i < 3; i += 1) {
      const r = await fetch(s.base + "/api/update", { headers: { "X-Omher-Token": PHONE, Origin: ORIGIN } });
      expect(await r.json()).toEqual({ update: { version: "999.0.0" } });
    }
    expect(hits).toBe(1);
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
});

describe("harden-remote: preview proxy", () => {
  // A dev server: an HTML page with root-relative URLs, a module that imports by root path, and a response
  // carrying headers that would act on omher's own origin.
  async function devApp() {
    const srv = http.createServer((req, res) => {
      if (req.url === "/src/main.js") {
        res.writeHead(200, { "Content-Type": "application/javascript" });
        res.end('import { a } from "/src/a.js";\nconst lazy = () => import("/src/lazy.js");\n');
        return;
      }
      if (req.url === "/headers") {
        res.writeHead(200, {
          "Content-Type": "text/plain",
          ETag: '"v1"',
          "Clear-Site-Data": '"*"',
          "Access-Control-Allow-Origin": "*",
          Refresh: "0; url=https://evil.example/",
          Link: "</x.css>; rel=preload",
          "Strict-Transport-Security": "max-age=63072000",
          "Alt-Svc": 'h3=":443"',
        });
        res.end("ok");
        return;
      }
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end('<!doctype html><html><head><script type="module" src="/@vite/client"></script></head><body><img src="//cdn.example/x.png"><a href="/about">a</a><script type="module">import "/src/main.js";</script></body></html>');
    });
    const socks = new Set();
    srv.on("connection", (c) => { socks.add(c); c.on("close", () => socks.delete(c)); });
    await new Promise((r) => srv.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => { for (const c of socks) c.destroy(); srv.close(r); }));
    return srv.address().port;
  }
  const auth = { "X-Omher-Token": PHONE, Origin: ORIGIN, "Content-Type": "application/json" };
  const mint = async (s, port) => {
    const r = await fetch(s.base + "/api/preview/session", { method: "POST", headers: auth, body: JSON.stringify({ port }) });
    return { status: r.status, body: await r.json() };
  };
  const stop = (s, body) => fetch(s.base + "/api/preview/stop", { method: "POST", headers: auth, body: JSON.stringify(body) }).then((r) => r.status);

  it("a port check that resolves after stop cannot authorize a revoked preview", async () => {
    const dev = await devApp();
    let pause = false;
    const began = Promise.withResolvers();
    const proceed = Promise.withResolvers();
    const s = await serve({ allowedPortsOf: async () => {
      if (pause) {
        began.resolve();
        await proceed.promise;
      }
      return [dev];
    } });
    const { body: session } = await mint(s, dev);
    pause = true;
    const pending = fetch(s.base + session.url);
    await began.promise;
    try {
      expect(await stop(s, { port: dev, token: session.token })).toBe(200);
    } finally {
      proceed.resolve();
    }
    expect((await pending).status).toBe(403);
  });

  it("preview assets reuse cached port check", async () => {
    const dev = await devApp();
    const bridge = await fakeBridge();
    const s = await serve({ bridgeOf: async () => bridge.url });
    const host = await ws(s.ws + "/relay?token=" + HOST + "&role=host");
    let portChecks = 0;
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t !== "inv") return;
      if (m.cmd === "remote_sessions") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: [{ id: 1 }] }));
      if (m.cmd === "term_ports") { portChecks += 1; host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: [{ ports: [{ port: dev }] }] })); }
    };
    const session = await mint(s, dev);
    expect(session.status).toBe(200);
    expect(portChecks).toBe(1);
    for (let i = 0; i < 3; i += 1) {
      const r = await fetch(s.base + session.body.url + "src/main.js", { headers: { "Sec-Fetch-Dest": "script" } });
      expect(r.status).toBe(200);
      await r.text();
    }
    expect(portChecks).toBe(1);
    // A navigation always checks again.
    expect((await fetch(s.base + session.body.url)).status).toBe(200);
    expect(portChecks).toBe(2);
  });

  it("preview rewrites root relative urls", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev] });
    const { body: session } = await mint(s, dev);
    const prefix = session.url.slice(0, -1);
    const html = await (await fetch(s.base + session.url)).text();
    expect(html).toContain('<script type="module" src="' + prefix + '/@vite/client">');
    expect(html).toContain('<a href="' + prefix + '/about">');
    expect(html).toContain('<img src="//cdn.example/x.png">');
    expect(html).toContain('import "' + prefix + '/src/main.js";');
    expect(html).not.toContain('"/@vite/client"');
    const js = await (await fetch(s.base + session.url + "src/main.js")).text();
    expect(js).toContain('from "' + prefix + '/src/a.js"');
    expect(js).toContain('import("' + prefix + '/src/lazy.js")');
  });

  it("preview pages load the design mode picker from the preview's own prefix", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev] });
    const { body: session } = await mint(s, dev);
    const prefix = session.url.slice(0, -1);
    const html = await (await fetch(s.base + session.url)).text();
    const tag = '<script data-omher-design-bridge="1" src="' + prefix + '/__omher_design_bridge.js"></script>';
    expect(html.split(tag)).toHaveLength(2);
    expect(html.indexOf(tag)).toBeLessThan(html.indexOf("/@vite/client"));
    const r = await fetch(s.base + prefix + "/__omher_design_bridge.js", { headers: { "Sec-Fetch-Dest": "script" } });
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^text\/javascript/);
    const js = await r.text();
    expect(js.startsWith("var PARENT_ORIGIN=" + JSON.stringify(ORIGIN) + ";")).toBe(true);
    expect(js).not.toContain(',"*")');
    expect((await fetch(s.base + "/preview/" + dev + "/wrongtoken1234567890/__omher_design_bridge.js")).status).toBe(403);
  });

  it("preview drops clear-site-data", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev] });
    const { body: session } = await mint(s, dev);
    const r = await fetch(s.base + session.url + "headers");
    expect(r.status).toBe(200);
    for (const h of ["clear-site-data", "access-control-allow-origin", "refresh", "link", "strict-transport-security", "alt-svc"]) expect(r.headers.get(h), h).toBeNull();
    expect(r.headers.get("etag")).toBe('"v1"');
    expect(r.headers.get("content-type")).toBe("text/plain");
  });

  it("preview stop without port is 400", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev] });
    const { body: session } = await mint(s, dev);
    expect(await stop(s, {})).toBe(400);
    expect(await stop(s, { port: "nope" })).toBe(400);
    expect((await fetch(s.base + session.url)).status).toBe(200);
  });

  it("two preview sessions on one port both work", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev] });
    const a = (await mint(s, dev)).body;
    const b = (await mint(s, dev)).body;
    expect(a.url).not.toBe(b.url);
    expect((await fetch(s.base + a.url)).status).toBe(200);
    expect((await fetch(s.base + b.url)).status).toBe(200);
    // One viewer's teardown ends only its own preview.
    expect(await stop(s, { port: dev, tokens: [a.token] })).toBe(200);
    expect((await fetch(s.base + a.url)).status).toBe(403);
    expect((await fetch(s.base + b.url)).status).toBe(200);
  });

  it("preview refuses relay link ports", async () => {
    const remote = await fakeBridge();
    const remotePort = Number(new URL(remote.url).port);
    const s = await serve({ bridgeOf: async () => "ws://127.0.0.1:1/?token=unused", allowedPortsOf: async () => [remotePort] });
    const host = await ws(s.ws + "/relay?token=" + HOST + "&role=host");
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remote.url } }));
    };
    expect((await mint(s, remotePort)).status).toBe(200); // before any link it is just a listed port
    const phone = await ws(s.ws + "/relay?token=" + PHONE + "&role=phone", { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));
    expect((await mint(s, remotePort)).status).toBe(403);
  });

  it("wrong preview and api secrets lock the client out", async () => {
    const dev = await devApp();
    const s = await serve({ allowedPortsOf: async () => [dev], authLimit: { max: 3 } });
    const { body: session } = await mint(s, dev);
    expect((await fetch(s.base + "/preview/" + dev + "/wrongtoken1234567890/")).status).toBe(403);
    expect((await fetch(s.base + "/api/dirs", { headers: { "X-Omher-Token": HOST } })).status).toBe(401);
    expect((await fetch(s.base + "/api/push/vapid", { headers: { "X-Omher-Token": HOST } })).status).toBe(401);
    const locked = await fetch(s.base + session.url);
    expect(locked.status).toBe(429);
    expect(Number(locked.headers.get("retry-after"))).toBeGreaterThan(0);
    expect(await upgradeStatus(s.port, "/bridge?token=" + PHONE, { Origin: ORIGIN })).toBe("HTTP/1.1 429 Too Many Requests");
  });

  it("refuses sensitive system and credential folders on /api/dirs even with hidden=1", async () => {
    const s = await serve();
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "omher-sensitive-"));
    cleanup.push(() => fs.rmSync(dir, { recursive: true, force: true }));
    for (const name of ["safe", ".ssh", ".gnupg", ".hermes", ".omher", ".claude", ".codex", ".gemini"]) {
      fs.mkdirSync(path.join(dir, name));
    }
    const headers = { "X-Omher-Token": PHONE, Origin: ORIGIN };
    const listed = await fetch(`${s.base}/api/dirs?${new URLSearchParams({ path: dir, hidden: "1" })}`, { headers });
    expect(listed.status).toBe(200);
    expect((await listed.json()).dirs).toEqual(["safe"]);
    for (const blocked of [...(process.platform === "win32" ? [] : ["/etc"]), path.join(dir, ".ssh"), path.join(dir, ".hermes"), path.join(dir, ".claude")]) {
      const r = await fetch(`${s.base}/api/dirs?${new URLSearchParams({ path: blocked })}`, { headers });
      expect(r.status, blocked).toBe(400);
      expect((await r.json()).error, blocked).toBe("not allowed");
    }
  });

  it("keeps phone-local.json aligned with wire.js PHONE_LOCAL and stamps CSP nonce on inline index.html script", async () => {
    const phoneLocal = JSON.parse(fs.readFileSync(new URL("./phone-local.json", import.meta.url), "utf8"));
    const wire = fs.readFileSync(new URL("./wire.js", import.meta.url), "utf8");
    const m = /PHONE_LOCAL\s*=\s*Object\.freeze\((\[[\s\S]*?\])\)/.exec(wire);
    expect(m).not.toBeNull();
    const wireList = [...m[1].matchAll(/"([^"]+)"/g)].map((hit) => hit[1]);
    expect(wireList).toEqual(phoneLocal);

    const dist = fs.mkdtempSync(path.join(os.tmpdir(), "omher-inline-"));
    cleanup.push(() => fs.rmSync(dist, { recursive: true, force: true }));
    fs.writeFileSync(path.join(dist, "index.html"), "<!doctype html><html><head><title>omher</title><script>window.__ok=1;</script></head><body></body></html>");
    const s = await serve({ dist });
    const page = await get(s.base + "/");
    const csp = page.headers.get("content-security-policy");
    const nonce = /'nonce-([A-Za-z0-9+/=]+)'/.exec(csp)?.[1];
    expect(nonce).toBeTruthy();
    expect(page.body).toContain(`<script nonce="${nonce}">window.__ok=1;</script>`);
  });

  it("refuses every op in PHONE_REFUSED_BRIDGE_OPS on a linked phone bridge socket", async () => {
    const remote = await fakeBridge();
    const remotePort = new URL(remote.url).port;
    const s = await serve({ bridgeOf: async () => "ws://127.0.0.1:1/?token=unused" });
    const host = await ws(`${s.ws}/relay?token=${HOST}&role=host`);
    host.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "remote_check") host.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: { check: 1, url: remote.url } }));
    };
    const phone = await ws(`${s.ws}/relay?token=${PHONE}&role=phone`, { Origin: ORIGIN });
    await until(() => phone.inbox.some((d) => d.includes('"up":true')));
    const gen = JSON.parse(phone.inbox.find((d) => d.includes('"up":true'))).gen;
    phone.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "remote_check", args: { host: "box" } }));
    await until(() => phone.inbox.some((d) => d.includes('"check":1')));
    const b = await ws(`${s.ws}/bridge?token=${PHONE}&link=${remotePort}`, { Origin: ORIGIN });
    expect(b).not.toBeNull();
    for (const [idx, op] of PHONE_REFUSED_BRIDGE_OPS.entries()) {
      const id = `refuse-${idx}`;
      b.send(JSON.stringify({ id, op, params: {} }));
      expect(await until(() => b.inbox.some((d) => d.includes(`"id":"${id}"`))), op).toBe(true);
      const reply = JSON.parse(b.inbox.find((d) => d.includes(`"id":"${id}"`)));
      expect(reply, op).toMatchObject({ id, ok: false, error: { code: "forbidden" } });
    }
    expect(b.inbox.some((d) => d.startsWith("echo:"))).toBe(false);
  });
});
