// The phone can install omher as a web app: the server hands the page a manifest, icons, a service
// worker and the iOS home-screen tags. The desktop page (dist/index.html as Tauri shows it) has none.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { afterEach, describe, expect, it, vi } from "vitest";
import { makeFakeBundle, runInstaller, installArgs } from "./installerFixture.mjs";
import { startServer } from "./server.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const APP = path.join(HERE, "..");
const APP_NAME = "omher";
const DESKTOP_HEAD = '<head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" /><title>omher</title></head>';

let cleanup = [];
afterEach(async () => {
  for (const c of cleanup.reverse()) await c();
  cleanup = [];
});

async function serve() {
  const dist = fs.mkdtempSync(path.join(os.tmpdir(), "omher-dist-"));
  fs.writeFileSync(path.join(dist, "index.html"), `<!doctype html><html>${DESKTOP_HEAD}<body></body></html>`);
  cleanup.push(() => fs.rmSync(dist, { recursive: true, force: true }));
  const stateDir = fs.mkdtempSync(path.join(os.tmpdir(), "omher-state-"));
  cleanup.push(() => fs.rmSync(stateDir, { recursive: true, force: true }));
  const s = await startServer({ dist, stateDir, origin: "https://omher.example", phoneToken: "p".repeat(32), hostToken: "h".repeat(32) });
  cleanup.push(s.close);
  return `http://127.0.0.1:${s.port}`;
}
const head = (html) => html.slice(html.indexOf("<head>"), html.indexOf("</head>"));
// A PNG's width and height, from its IHDR chunk.
const pngSize = (buf) => (buf.subarray(1, 4).toString() === "PNG" ? [buf.readUInt32BE(16), buf.readUInt32BE(20)] : null);

describe("installing omher on a phone", () => {
  it("gives the page a credentialed manifest link, the iOS home-screen tags and a viewport that reaches the screen's edges", async () => {
    const base = await serve();
    const h = head(await (await fetch(base + "/")).text());
    expect(h).toContain('<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">');
    expect(h).toContain('<link rel="apple-touch-icon" href="/pwa/apple-touch-icon.png">');
    expect(h).toContain('<meta name="apple-mobile-web-app-capable" content="yes">');
    expect(h).toContain('<meta name="mobile-web-app-capable" content="yes">');
    expect(h).toContain('<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">');
    expect(h).toContain('<meta name="apple-mobile-web-app-title" content="' + APP_NAME + '">');
    expect(h).toContain('<meta name="color-scheme" content="dark light">');
    expect(h).toMatch(/<meta name="theme-color" content="#0c0c0e" media="\(prefers-color-scheme: dark\)">/);
    expect(h).toMatch(/<meta name="theme-color" content="#ffffff" media="\(prefers-color-scheme: light\)">/);
    const viewports = h.match(/<meta name="viewport"[^>]*>/g);
    expect(viewports).toHaveLength(1);
    expect(viewports[0]).toContain("viewport-fit=cover");
    expect(h).toContain('navigator.serviceWorker.register("/sw.js",{updateViaCache:"none"})');
    expect(h).toContain("window.__OMHER_BUILD__=");
  });

  it("serves a manifest Chrome can install from, with every icon it names", async () => {
    const base = await serve();
    const r = await fetch(base + "/manifest.webmanifest");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^application\/manifest\+json/);
    const m = await r.json();
    expect(m).toMatchObject({ name: APP_NAME, short_name: APP_NAME, id: "/", start_url: "/", scope: "/", display: "standalone", background_color: "#0c0c0e", theme_color: "#0c0c0e" });
    const sizes = new Set();
    for (const icon of m.icons) {
      const res = await fetch(new URL(icon.src, base));
      expect(res.status, icon.src).toBe(200);
      expect(res.headers.get("content-type")).toBe("image/png");
      const [w, hgt] = pngSize(Buffer.from(await res.arrayBuffer()));
      expect(`${w}x${hgt}`, icon.src).toBe(icon.sizes);
      sizes.add(`${icon.purpose ?? "any"} ${icon.sizes}`);
    }
    expect([...sizes].sort()).toEqual(["any 192x192", "any 512x512", "maskable 512x512"]);
    const apple = await fetch(base + "/pwa/apple-touch-icon.png");
    expect(pngSize(Buffer.from(await apple.arrayBuffer()))).toEqual([180, 180]);
  });

  it("serves a service worker at the root that a new deploy replaces at once and that never caches", async () => {
    const base = await serve();
    const r = await fetch(base + "/sw.js");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^text\/javascript/);
    expect(r.headers.get("cache-control")).toContain("no-store");
    expect(r.headers.get("cache-control")).toContain("no-cache");
    const sw = await r.text();
    expect(sw).toMatch(/^\/\* build:[0-9a-f]{12} \*\//);
    expect(sw).toContain("skipWaiting()");
    expect(sw).toContain("clients.claim()");
    expect(sw).toContain("fetch(e.request)");
    expect(sw).not.toMatch(/fetch\(e\.request\s*,/);
    expect(sw).not.toMatch(/caches\.open|cache\.put/);
  });

  it.runIf(process.platform === "linux")("is copied whole by the service installer, which serves from its own copy", () => {
    const bundle = makeFakeBundle();
    const served = fs.readdirSync(path.join(HERE, "pwa")).filter((f) => f !== "make-icons.mjs");
    for (const name of served) fs.copyFileSync(path.join(HERE, "pwa", name), path.join(bundle, "remote/pwa", name));
    const { res, dest } = runInstaller(bundle, installArgs);
    expect(res.status, res.stderr).toBe(0);
    const installed = path.join(dest, "remote/pwa");
    expect(fs.readdirSync(installed).sort()).toEqual(served.sort());
    for (const name of served) {
      expect(fs.readFileSync(path.join(installed, name)).equals(fs.readFileSync(path.join(HERE, "pwa", name))), name).toBe(true);
    }
  });

  it("leaves the desktop page without any of it", () => {
    const desktop = fs.readFileSync(path.join(APP, "index.html"), "utf8");
    expect(desktop).not.toMatch(/manifest|apple-mobile|serviceWorker|viewport-fit/);
    expect(desktop).toContain(`<title>${APP_NAME}</title>`);
    expect(fs.readdirSync(path.join(APP, "public")).filter((f) => /manifest|sw\.js|touch-icon/.test(f))).toEqual([]);
    const built = path.join(APP, "dist", "index.html");
    if (fs.existsSync(built)) expect(fs.readFileSync(built, "utf8")).not.toMatch(/manifest|apple-mobile|serviceWorker/);
  });

  it("preserves official omher app identity and space-free product name", () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(APP, "package.json"), "utf8"));
    const conf = JSON.parse(fs.readFileSync(path.join(APP, "src-tauri", "tauri.conf.json"), "utf8"));
    const cargo = fs.readFileSync(path.join(APP, "src-tauri", "Cargo.toml"), "utf8");
    expect(pkg.name).toBe("omher");
    expect(conf.productName).toBe("omher");
    expect(cargo).toMatch(/^\[package\]\r?\nname = "omher"$/m);
    // Linux single-instance uses this identifier for its D-Bus service and object path.
    for (const component of conf.identifier.split(".")) expect(component).toMatch(/^[A-Za-z_][A-Za-z0-9_]*$/);
    expect(conf.identifier).toBe("dev.ohmyhermes.omher");
    expect(conf.app.windows[0].title).toBe(APP_NAME);
  });

  it.runIf(process.platform === "linux")("installs the bridge script under the Tauri productName lib directory for Linux resource_dir", () => {
    const conf = JSON.parse(fs.readFileSync(path.join(APP, "src-tauri", "tauri.conf.json"), "utf8"));
    expect(conf.productName).toBeTruthy();
    for (const productName of [conf.productName, "omher-test-product"]) {
      const checkout = makeFakeBundle("checkout");
      fs.writeFileSync(path.join(checkout, "src-tauri/tauri.conf.json"), JSON.stringify({ ...conf, productName }));
      const { res, dest } = runInstaller(checkout, installArgs);
      expect(res.status, res.stderr).toBe(0);
      expect(fs.readFileSync(path.join(dest, "lib", productName, "bridge/omher_bridge.py"), "utf8"))
        .toBe(fs.readFileSync(path.join(checkout, "bridge/omher_bridge.py"), "utf8"));
    }
  });
});

describe("the offline page", () => {
  const offline = async (lang) => {
    const on = {};
    const self = { addEventListener: (t, f) => (on[t] = f), skipWaiting() {}, clients: { claim() {} } };
    const fetch = () => Promise.reject(new TypeError("offline"));
    new Function("self", "fetch", "Response", fs.readFileSync(path.join(HERE, "pwa/sw.js"), "utf8"))(self, fetch, Response);
    let answer;
    on.fetch({ request: { mode: "navigate", headers: new Headers({ "Accept-Language": lang }) }, respondWith: (p) => (answer = p) });
    const r = await answer;
    return { status: r.status, text: await r.text() };
  };
  it("uses the phone’s language", async () => {
    const ko = await offline("ko-KR,ko;q=0.9,en;q=0.8");
    expect(ko.status).toBe(503);
    expect(ko.text).toContain("서버에 연결할 수 없어요");
    expect(ko.text).toContain('lang="ko"');
    const en = await offline("en-US,en;q=0.9");
    expect(en.text).toContain("omher can't reach the server.");
    expect((await offline("ja-JP")).text).toContain('lang="ja"');
    expect((await offline("zh-CN")).text).toContain('lang="zh"');
    expect((await offline("it-IT")).text).toContain('lang="en"');
  });

  it("never intercepts /preview/ navigation requests", () => {
    const on = {};
    const self = { addEventListener: (t, f) => (on[t] = f), skipWaiting() {}, clients: { claim() {} } };
    const fetch = () => Promise.reject(new TypeError("offline"));
    new Function("self", "fetch", "Response", fs.readFileSync(path.join(HERE, "pwa/sw.js"), "utf8"))(self, fetch, Response);
    let called = false;
    on.fetch({
      request: { mode: "navigate", url: "https://omher.example/preview/5173/tok123/", headers: new Headers() },
      respondWith: () => { called = true; },
    });
    expect(called).toBe(false);
  });
});

describe("harden-remote: page scripts", () => {
  const WIRE = fs.readFileSync(path.join(HERE, "wire.js"), "utf8");
  const read = (f) => fs.readFileSync(path.join(HERE, f), "utf8");
  // A stand-in browser: sockets never connect by themselves, timers wait until a test runs them.
  function page(source, win, href, extra = {}) {
    const sockets = [];
    const timers = [];
    class FakeSocket {
      constructor(url, protocols) { this.url = url; this.protocols = protocols; this.readyState = 0; this.sent = []; this.listeners = {}; sockets.push(this); }
      addEventListener(type, fn) { this.listeners[type] = fn; }
      send(d) { this.sent.push(d); }
      close() {}
    }
    const ctx = vm.createContext({
      window: win, location: new URL(href), localStorage: { getItem: () => null, setItem: () => {} }, WebSocket: FakeSocket,
      setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout: () => {},
      URL, Headers, btoa, atob, crypto: globalThis.crypto, ArrayBuffer, Uint8Array, Promise, JSON, Map, Set, console, ...extra,
    });
    vm.runInContext(source, ctx);
    return { ctx, sockets, timers };
  }

  function pushPage(fetch, subscription) {
    const win = { __OMHER_RELAY__: "wss://omher.example/relay", __OMHER_PHONE_TOKEN__: "t-config", PushManager: class {} };
    const pushManager = { getSubscription: async () => subscription, subscribe: vi.fn() };
    const serviceWorker = { getRegistration: async () => ({ pushManager, active: {} }), ready: Promise.resolve({ pushManager }), addEventListener() {} };
    page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/", { navigator: { serviceWorker }, fetch, AbortController, AbortSignal });
    return { api: win.__OMHER_PUSH__, pushManager };
  }

  it("never follows a redirect with the phone header or accepts a sign-in document as confirmation", async () => {
    const fetch = vi.fn(async () => new Response("<html>sign in</html>"));
    const { api } = pushPage(fetch, null);
    await expect(api.test()).rejects.toThrow();
    await api.focus({ focused: false });
    expect(fetch.mock.calls.map(([, options]) => options.redirect)).toEqual(["error", "error"]);
  });

  it("does not invalidate the browser subscription when the server is full", async () => {
    const fetch = async (url) => url.endsWith("/vapid")
      ? Response.json({ publicKey: "AA" }) : Response.json({ error: "subscription_limit" }, { status: 409 });
    const sub = { toJSON: () => ({}), unsubscribe: vi.fn(async () => true) };
    const { api, pushManager } = pushPage(fetch, sub);
    await expect(api.subscribe("ko")).rejects.toMatchObject({ status: 409 });
    expect(sub.unsubscribe).not.toHaveBeenCalled();
    expect(pushManager.subscribe).not.toHaveBeenCalled();
  });

  it("distinguishes a browser subscription from one still registered with this server", async () => {
    const fetch = async (url) => url.endsWith("/health")
      ? Response.json({ health: { subscriptionCount: 2 }, prefs: { webhooks: [] } }) : Response.json({ ok: true, registered: false });
    const { api } = pushPage(fetch, { toJSON: () => ({}) });
    expect((await api.health()).health).toMatchObject({ local: true, registered: false });
  });

  it("changes lock-screen visibility only for this registration and its displayed revision", async () => {
    const sub = { endpoint: "https://push.example/device", keys: { auth: "local", p256dh: "sample" } };
    const calls = [];
    const fetch = async (url, opts) => {
      if (url.endsWith("/health")) return Response.json({ health: {}, prefs: { webhooks: [] } });
      if (url.endsWith("/registered")) return Response.json({ ok: true, registered: true, details: false, deviceRevision: "one" });
      calls.push({ url, data: JSON.parse(opts.body) });
      return Response.json({ ok: true });
    };
    const { api } = pushPage(fetch, { toJSON: () => sub });
    const { health } = await api.health();
    expect(health).toMatchObject({ registered: true, details: false, deviceRevision: "one" });
    await api.setDeviceDetails(true, health.deviceRevision);
    expect(calls).toEqual([{ url: "/api/push/details", data: { ...sub, details: true, deviceRevision: "one" } }]);
  });

  it("reports incomplete unsubscription if the device still holds a subscription", async () => {
    const fetch = vi.fn(async () => Response.json({ ok: true }));
    const sub = { endpoint: "https://push.example.org/a", unsubscribe: vi.fn(async () => false) };
    const { api } = pushPage(fetch, sub);
    await expect(api.unsubscribe()).rejects.toThrow();
    expect(sub.unsubscribe).toHaveBeenCalledOnce();
    expect(fetch).toHaveBeenCalledOnce();
  });

  it("leaves other applications’ caches and a busy page alone during an update", () => {
    const listeners = {};
    const serviceWorker = { controller: {}, addEventListener: (name, f) => (listeners[name] = f) };
    const reload = vi.fn();
    const caches = { keys: vi.fn(async () => ["other"]), delete: vi.fn() };
    const win = {
      __OMHER_RELAY__: "wss://omher.example/relay", __OMHER_BUILD__: "v1",
      dispatchEvent: (e) => e.type !== "omher-before-update",
    };
    const storage = new Map();
    const sessionStorage = { getItem: (k) => storage.get(k), setItem: (k, v) => storage.set(k, v) };
    page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/", {
      caches, sessionStorage, navigator: { serviceWorker }, location: { href: "https://omher.example/", reload }, CustomEvent,
    });
    listeners.controllerchange();
    expect(caches.keys).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  function phoneRelay() {
    const events = [];
    const win = {
      __OMHER_RELAY__: "wss://omher.example/relay",
      dispatchEvent: (e) => { events.push(e.type); return true; },
    };
    const { sockets, timers } = page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/", { CustomEvent });
    const relay = (msg) => sockets.at(-1).onmessage({ data: JSON.stringify(msg) });
    const up = (gen) => {
      sockets.at(-1).readyState = 1;
      relay({ t: "host", up: true, gen });
    };
    const sent = () => sockets.at(-1).sent.map(s => JSON.parse(s)).filter(m => m.t === "inv");
    const api = win.__TAURI_INTERNALS__;
    const down = () => {
      sockets.at(-1).onclose();
      timers.at(-1).fn();
    };
    return { events, api, relay, up, down, sent };
  }

  it("never carries terminal writes or closes through a reconnect, even with a reused number", async () => {
    const { api, up, down, sent } = phoneRelay();
    up(1);
    down();
    const calls = ["session_write", "session_close", "session_resize"].map(cmd =>
      api.invoke(cmd, { id: 8, data: "unsubmitted" }).catch(e => e));
    up(2);
    expect(sent()).toEqual([]);
    expect(await Promise.all(calls)).toEqual([expect.any(String), expect.any(String), expect.any(String)]);
  });

  it("invalidates phone confirmations immediately on host or relay loss", () => {
    const { events, up, relay, down } = phoneRelay();
    up(1);
    relay({ t: "host", up: false });
    expect(events).toEqual(["omher-relay-down"]);
    up(2);
    down();
    expect(events).toEqual(["omher-relay-down", "omher-relay-restored", "omher-relay-down"]);
  });

  it.each([true, false])("holds input until replay has caught up even if the response arrives first (%s)", async (first) => {
    const { api, up, relay, down, sent } = phoneRelay();
    const seen = [];
    const data = api.transformCallback(m => seen.push(m.index));
    const row = { t: "term", id: 33, boot: "page", data, exit: null, at: 0, next: 0, exitNext: 0 };
    up(1);
    relay(row);
    down();
    up(2);
    const [attach] = sent();
    const reply = () => relay({ t: "res", id: attach.id, ok: { id: 33 } });
    if (first) reply();
    relay({ ...row, through: 3 });
    if (!first) reply();
    await Promise.resolve();
    await Promise.resolve();
    const type = () => api.invoke("session_write", { id: 33, data: "key" }).catch(e => e);
    const lost = type();
    expect(sent()).toHaveLength(1);
    expect(await lost).toEqual(expect.any(String));
    relay({ t: "cb", cb: data, msg: { message: { __b64: "YWI=" }, index: 0 } });
    const still = type();
    expect(sent()).toHaveLength(1);
    expect(await still).toEqual(expect.any(String));
    relay({ t: "cb", cb: data, msg: { message: { __b64: "Yw==" }, index: 1 } });
    expect(seen).toEqual([0, 1]);
    const next = type();
    expect(sent()).toHaveLength(2);
    relay({ t: "res", id: sent()[1].id, ok: null });
    expect(await next).toBeNull();
  });

  it("keeps a local chat handle distinct after the host reuses its number", async () => {
    const { api, up, relay, down, sent } = phoneRelay();
    const start = () => {
      const cb = api.transformCallback(() => {});
      const r = api.invoke("chat_start", { agent: "claude", onEvent: "__CHANNEL__:" + cb });
      relay({ t: "res", id: sent().at(-1).id, ok: 12 });
      return r;
    };
    up(1);
    const old = await start();
    const message = api.invoke("chat_input", { id: old, input: { text: "pending" } }).catch(e => e);
    down();
    expect(await message).toMatchObject({ sent: true, code: "disconnected" });
    up(2);
    for (const q of sent()) relay({ t: "res", id: q.id, err: "gone" });
    const active = await start();
    expect(active).not.toBe(old);
    const count = sent().length;
    const rejected = api.invoke("chat_input", { id: old, input: { text: "stale" } }).catch(e => e);
    expect(sent()).toHaveLength(count);
    expect(await rejected).toBeDefined();
    const done = api.invoke("chat_input", { id: active, input: { text: "current" } });
    const msg = sent().at(-1);
    expect(msg.args).toMatchObject({ id: 12, input: { text: "current" } });
    relay({ t: "res", id: msg.id, ok: null });
    await done;
  });

  it("waits for the watched PTY and its own generation before it can accept keys", async () => {
    const { api, up, down, sent, relay } = phoneRelay();
    const data = api.transformCallback(() => {});
    const exit = api.transformCallback(() => {});
    const row = { t: "term", id: 3, boot: "page-a", data, exit, at: 0, next: 0, exitNext: 0 };
    up(1);
    relay(row);
    down();
    up(2);
    const [attach] = sent();
    expect(attach).toMatchObject({ cmd: "remote_attach", args: { boot: "page-a", id: 3 } });
    const write = () => api.invoke("session_write", { id: 3, data: "key" }).catch(e => e);
    const first = write();
    expect(sent()).toHaveLength(1);
    expect(await first).toEqual(expect.any(String));
    relay({ t: "res", id: attach.id, ok: { id: 3 } });
    await Promise.resolve();
    const beforeMetadata = write();
    expect(sent()).toHaveLength(1);
    expect(await beforeMetadata).toEqual(expect.any(String));
    relay(row);
    const last = write();
    const actual = sent().at(-1);
    expect(actual).toMatchObject({ cmd: "session_write", gen: 2, args: { id: 3, data: "key" } });
    relay({ t: "res", id: actual.id, ok: null });
    expect(await last).toBeNull();
  });

  it("does not deliver an old terminal frame or a new invoke after a host disappears", async () => {
    const { api, up, sent, relay } = phoneRelay();
    const messages = [];
    const data = api.transformCallback(m => messages.push(m));
    const exit = api.transformCallback(() => {});
    up(1);
    relay({ t: "term", id: 4, boot: "page-c", data, exit, at: 0, next: 0, exitNext: 0 });
    relay({ t: "host", up: false });
    relay({ t: "cb", cb: data, msg: { message: "old", index: 0 } });
    expect(messages).toEqual([]);
    await expect(api.invoke("session_write", { id: 4, data: "k" })).rejects.toBeDefined();
    expect(sent()).toEqual([]);
  });

  it("processes a replacement host immediately while output is decompressing", async () => {
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    const win = { __OMHER_RELAY__: "wss://omher.example/relay" };
    const { sockets } = page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/", {
      ReadableStream: class { pipeThrough() {} },
      Response: class { text() { return pending; } },
      DecompressionStream: class {},
    });
    const api = win.__TAURI_INTERNALS__;
    const seen = [];
    const cb = api.transformCallback(m => seen.push(m));
    const s = sockets[0];
    s.readyState = 1;
    const emit = m => s.onmessage({ data: JSON.stringify(m) });
    emit({ t: "host", up: true, gen: 1 });
    emit({ t: "cb", cb, z: 1, d: "YQ==" });
    await Promise.resolve();
    emit({ t: "host", up: false });
    emit({ t: "host", up: true, gen: 2 });
    const request = api.invoke("echo").catch(e => e);
    const msg = JSON.parse(s.sent.at(-1));
    release(JSON.stringify({ index: 0, message: "old" }));
    await new Promise(resolve => setImmediate(resolve));
    expect(seen).toEqual([]);
    expect(msg).toMatchObject({ t: "inv", gen: 2 });
    emit({ t: "res", id: msg.id, ok: "new" });
    expect(await request).toBe("new");
  });

  it("never applies a lost chat channel's input to another host's reused number", async () => {
    const { api, up, down, sent, relay } = phoneRelay();
    up(1);
    const start = api.invoke("chat_start", { agent: "claude", onEvent: "__CHANNEL__:42" });
    relay({ t: "res", id: sent()[0].id, ok: 12 });
    expect(await start).toBe(12);
    const ok = api.invoke("chat_input", { id: 12, input: { text: "first" } });
    relay({ t: "res", id: sent().at(-1).id, ok: null });
    await ok;
    down();
    up(1);
    const next = api.invoke("chat_input", { id: 12, input: { text: "lost" } }).catch(e => e);
    expect(sent()).toEqual([]);
    expect(await next).toEqual(expect.any(String));
  });

  it("warns when ring replay starts past the last byte received and when an input reply is missing", async () => {
    const { api, up, sent, relay, down, events } = phoneRelay();
    const data = api.transformCallback(() => {});
    const exit = api.transformCallback(() => {});
    const row = { t: "term", id: 8, boot: "page", data, exit, at: 20, next: 1, exitNext: 0 };
    up(1);
    relay(row);
    const input = api.invoke("session_write", { id: 8, data: "key" }).catch(e => e);
    expect(sent()).toHaveLength(1);
    down();
    expect(await input).toBe("relay disconnected");
    expect(events).toContain("omher-input-unknown");
    up(2);
    relay({ ...row, at: 9000 });
    expect(events).toContain("omher-output-gap");
  });

  it("times out an unacknowledged write without sending the payload twice", async () => {
    const win = { __OMHER_RELAY__: "wss://omher.example/relay" };
    const { sockets, timers } = page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/");
    const api = win.__TAURI_INTERNALS__;
    const data = api.transformCallback(() => {});
    const s = sockets[0];
    const emit = m => s.onmessage({ data: JSON.stringify(m) });
    s.readyState = 1;
    emit({ t: "host", up: true, gen: 1 });
    emit({ t: "term", id: 4, boot: "page", data, exit: null, at: 0, next: 0, exitNext: 0 });
    const result = api.invoke("session_write", { id: 4, data: "once" }).catch(e => e);
    const last = JSON.parse(s.sent.at(-1));
    expect(last).toMatchObject({ t: "inv", cmd: "session_write" });
    const watchdog = timers.find(t => t.ms > 1000 && t.ms <= 30_000);
    expect(watchdog).toBeDefined();
    watchdog.fn();
    emit({ t: "res", id: last.id, ok: null });
    expect(await result).toEqual(expect.any(String));
    expect(s.sent.filter(v => v.includes("session_write"))).toHaveLength(1);
  });

  it("wire reconnect backs off", () => {
    const downs = [];
    const { ctx, sockets, timers } = page(WIRE, {}, "https://omher.example/");
    ctx.onDown = (n) => downs.push(n);
    vm.runInContext('OmherWire.connect("wss://omher.example/relay", { onMessage() {}, onDown })', ctx);
    for (let i = 1; i <= 7; i += 1) {
      sockets.at(-1).onerror();
      const base = Math.min(30000, 1000 * 2 ** (i - 1));
      const { ms, fn } = timers.at(-1);
      expect(ms, "wait after " + i + " failures").toBeGreaterThanOrEqual(base / 2);
      expect(ms).toBeLessThanOrEqual(base);
      fn();
    }
    expect(downs).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(timers.at(-1).ms).toBeGreaterThanOrEqual(15000);
    // A socket that opens starts the count again.
    sockets.at(-1).listeners.open();
    sockets.at(-1).onclose();
    expect(downs.at(-1)).toBe(1);
    expect(timers.at(-1).ms).toBeLessThanOrEqual(1000);
  });

  it("phone offers sign in after repeated relay failures", () => {
    const shown = [];
    const document = {
      body: { appendChild: (el) => shown.push(el) },
      documentElement: { lang: "en" },
      createElement: () => { const el = { style: {}, removed: false, remove() { el.removed = true; } }; return el; },
    };
    const { sockets, timers } = page(WIRE + "\n" + read("phone.js"), { __OMHER_RELAY__: "wss://omher.example/relay", __OMHER_PHONE_TOKEN__: "t" }, "https://omher.example/", { document });
    for (let i = 0; i < 4; i += 1) { sockets.at(-1).onerror(); timers.at(-1).fn(); }
    expect(shown).toHaveLength(0);
    sockets.at(-1).onerror();
    expect(shown).toHaveLength(1);
    expect(shown[0].textContent).toMatch(/sign in again/);
    timers.at(-1).fn();
    sockets.at(-1).onmessage({ data: JSON.stringify({ t: "host", up: false }) });
    expect(shown[0].removed).toBe(true);
  });

  it.each([
    ["en", /sign in again/, /unsaved/],
    ["ko-KR", /다시 로그인/, /저장하지 않은/],
    ["ja", /再ログイン/, /未保存/],
    ["zh-CN", /重新登录/, /未保存/],
  ])("warns before signing in again and leaves unsaved work on cancel (%s)", (lang, label, warning) => {
    let banner;
    const document = {
      documentElement: { lang },
      body: { appendChild: el => { banner = el; } },
      createElement: () => ({ style: {}, remove() { banner = undefined; } }),
    };
    let reloads = 0;
    const prompts = [];
    const win = {
      __OMHER_RELAY__: "wss://omher.example/relay",
      confirm(message) { prompts.push(message); return prompts.length > 1; },
    };
    const location = { href: "https://omher.example/", reload() { reloads += 1; } };
    const { sockets, timers } = page(WIRE + "\n" + read("phone.js"), win, location.href, { document, location });
    for (let i = 0; i < 5; i++) { sockets.at(-1).onerror(); timers.at(-1).fn(); }
    expect(banner.textContent).toMatch(label);
    banner.onclick();
    expect(reloads).toBe(0);
    expect(prompts[0]).toMatch(warning);
    banner.onclick();
    expect(reloads).toBe(1);
    expect(prompts).toEqual([prompts[0], prompts[0]]);
  });

  it("phone page offers its token as a subprotocol to its own server only and wipes __OMHER_PHONE_TOKEN__", () => {
    const token = "p".repeat(32);
    const win = { __OMHER_RELAY__: "wss://omher.example/relay", __OMHER_PHONE_TOKEN__: token, __OMHER_REMOTE_BRIDGE__: "wss://omher.example/bridge" };
    const { ctx, sockets } = page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/");
    expect("__OMHER_PHONE_TOKEN__" in win).toBe(false);
    expect(win.__OMHER_PHONE_TOKEN__).toBeUndefined();
    const offer = ["omher", "omher.auth." + Buffer.from(token).toString("base64url")];
    expect(sockets[0].url).toBe("wss://omher.example/relay?role=phone");
    expect(sockets[0].protocols).toEqual(offer);
    vm.runInContext('new WebSocket("wss://omher.example/bridge"); new WebSocket("wss://omher.example/bridge?scope=1"); new WebSocket("wss://elsewhere.example/bridge"); new WebSocket("wss://omher.example/preview/5173/x/hmr")', ctx);
    expect(sockets.slice(1).map((s) => [s.url, s.protocols])).toEqual([
      ["wss://omher.example/bridge", offer],
      ["wss://omher.example/bridge?scope=1", offer],
      ["wss://elsewhere.example/bridge", undefined],
      ["wss://omher.example/preview/5173/x/hmr", undefined],
    ]);
    expect(sockets.some((s) => String(s.url).includes(token))).toBe(false);
  });

  it("host strips unknown invoke headers", async () => {
    const calls = [];
    const internals = { transformCallback: () => 1, unregisterCallback: () => {}, invoke: async (cmd, args, opts) => { calls.push([cmd, opts]); return null; } };
    const { sockets } = page(WIRE + "\n" + read("host.js"), { __TAURI_INTERNALS__: internals, __OMHER_RELAY__: "ws://127.0.0.1:1/relay?token=h" }, "tauri://localhost/remote-host.html");
    const relay = sockets[0];
    relay.readyState = 1;
    const deliver = (m) => relay.onmessage({ data: JSON.stringify(m) });
    deliver({ t: "inv", p: 1, id: 1, cmd: "session_file_save", args: {}, headers: { "X-Session": "s1", "x-name": "n", authorization: "Bearer x", origin: "https://evil.example", "x-name2": "y" } });
    deliver({ t: "inv", p: 1, id: 2, cmd: "session_list", args: {}, headers: { cookie: "a=b" } });
    const t = Date.now();
    while (relay.sent.length < 2 && Date.now() - t < 2000) await new Promise((r) => setTimeout(r, 5));
    expect(calls).toEqual([["session_file_save", { headers: { "x-session": "s1", "x-name": "n" } }], ["session_list", undefined]]);
  });

  it("phone sends its token on its own API calls, from the page config or an older page's relay URL", async () => {
    for (const [win, token] of [
      [{ __OMHER_RELAY__: "wss://omher.example/relay", __OMHER_PHONE_TOKEN__: "t-config" }, "t-config"],
      [{ __OMHER_RELAY__: "wss://omher.example/relay?token=t-old" }, "t-old"],
    ]) {
      const calls = [];
      const fetch = async (url, init) => {
        calls.push([url, init.headers["X-Omher-Token"], init.body]);
        return { ok: true, status: 200, json: async () => ({ url: "/preview/5173/v1/", token: "v1" }) };
      };
      const { ctx } = page(WIRE + "\n" + read("phone.js"), win, "https://omher.example/", { fetch });
      ctx.invoke = (cmd, args) => ctx.window.__TAURI_INTERNALS__.invoke(cmd, args);
      await vm.runInContext('invoke("preview_proxy_start", { port: 5173 })', ctx);
      await vm.runInContext('invoke("preview_proxy_stop", { port: 5173 })', ctx);
      expect(calls).toEqual([
        ["/api/preview/session", token, JSON.stringify({ port: 5173 })],
        ["/api/preview/stop", token, JSON.stringify({ port: 5173, tokens: ["v1"] })],
      ]);
    }
  });
});

describe("notification actions", () => {
  function worker(response, pages = []) {
    const events = {};
    const clients = { openWindow: vi.fn(), matchAll: async () => pages, claim: vi.fn() };
    const self = { location: { origin: "https://omher.example" }, clients, addEventListener: (k, fn) => (events[k] = fn) };
    const fetch = vi.fn(async () => response);
    const caches = { keys: vi.fn(async () => ["other"]), delete: vi.fn() };
    new Function("self", "fetch", "caches", fs.readFileSync(path.join(HERE, "pwa/sw.js"), "utf8"))(self, fetch, caches);
    function run(name, e) {
      let pending;
      events[name]({ ...e, waitUntil: (p) => { pending = p; } });
      return pending;
    }
    const click = (data, action) => run("notificationclick", { notification: { data, close() {} }, action });
    return { run, click, fetch, clients, caches };
  }

  const note = { url: "/?omherBot=kam", promptKey: "example", bot: "kam", actionToken: "example" };
  it.each([
    [{ bot: "kam", session: "a/b ?한국" }, { omherBot: "kam", omherFolder: "a/b ?한국", omherAnswer: "unknown" }, "once"],
    [{ session: "abcdef2345" }, { omherSession: "abcdef2345" }],
    [{ url: "/?omherPage=accounts" }, { omherPage: "accounts" }],
  ])("keeps the notification target for an offline retry (%j)", async (data, target, action) => {
    const location = new URL("https://omher.example/?omherBot=old");
    const listeners = {};
    const page = { url: location.href, focus: vi.fn(), postMessage: (data) => listeners.message?.({ data }) };
    const w = worker(null, [page]);
    w.fetch.mockRejectedValue(new TypeError("offline"));
    let response;
    w.run("fetch", {
      request: { url: page.url, mode: "navigate", headers: new Headers() },
      respondWith: p => { response = p; },
    });
    const html = await (await response).text();
    const serviceWorker = { addEventListener: (type, f) => { listeners[type] = f; } };
    const history = { replaceState: (_, _title, url) => { location.href = new URL(url, location).href; } };
    for (const [, script] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) {
      vm.runInNewContext(script, { navigator: { serviceWorker }, location, history, URL, URLSearchParams });
    }
    w.fetch.mockClear();
    await w.click({ ...data, click: "local", promptKey: "private", actionToken: "secret" }, action);
    expect(page.focus).toHaveBeenCalledOnce();
    expect(w.clients.openWindow).not.toHaveBeenCalled();
    expect(w.fetch).toHaveBeenCalledTimes(action ? 1 : 0);
    expect(Object.fromEntries(location.searchParams)).toEqual(target);
    // A click without a launch target cannot replace a pending destination.
    await w.click({ click: "local-only" });
    expect(Object.fromEntries(location.searchParams)).toEqual(target);
  });

  it.each([["html", () => new Response("<html>")], ["empty", () => new Response(null, { status: 204 })],
    ["refused", () => Response.json({ ok: false })], ["stale", () => Response.json({ error: "stale_prompt" }, { status: 409 })]])(
    "opens the app for an unconfirmed action (%s)", async (_, response) => {
      const w = worker(response());
      await w.click(note, "once");
      expect(w.clients.openWindow).toHaveBeenCalledOnce();
      expect(w.clients.openWindow).toHaveBeenCalledWith(expect.stringContaining("omherBot=kam"));
      expect(w.fetch).toHaveBeenCalledOnce();
    },
  );

  it("accepts a confirmed answer without opening the app or following redirects", async () => {
    const w = worker(Response.json({ ok: true }));
    await w.click(note, "deny");
    expect(w.fetch.mock.calls[0][1].redirect).toBe("error");
    expect(w.clients.openWindow).not.toHaveBeenCalled();
  });

  it("does not route an answer or focus to a preview or an unrelated window", async () => {
    const unrelated = { url: "https://omher.example/preview/1234/other/", focus: vi.fn(), postMessage: vi.fn() };
    const main = { url: "https://omher.example/", focus: vi.fn(), postMessage: vi.fn() };
    const w = worker(null, [unrelated, main]);
    await w.click({ ...note, session: "folder-one" });
    expect(unrelated.focus).not.toHaveBeenCalled();
    expect(unrelated.postMessage).not.toHaveBeenCalled();
    expect(main.postMessage).toHaveBeenCalledWith(expect.objectContaining({ bot: "kam", session: "folder-one" }));
    expect(main.focus).toHaveBeenCalledOnce();
  });

  it("rejects ambiguous network paths and preserves unrelated caches on activation", async () => {
    const w = worker();
    await w.click({ url: "https://omher.example//another.example/path" });
    expect(w.clients.openWindow).toHaveBeenCalledWith("/");
    await w.run("activate");
    expect(w.clients.claim).toHaveBeenCalledOnce();
    expect(w.caches.delete).not.toHaveBeenCalled();
  });
});
