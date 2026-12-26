// host.js and phone.js run as written, each after wire.js, in a stand-in `window` (node:vm), against a
// relay in this process. Rust is replaced by a fake `__TAURI_INTERNALS__` on the host side.
import nodeCrypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import vm from "node:vm";
import { afterEach, describe, expect, it } from "vitest";
import { createRelay } from "./relay.mjs";
import { REFUSED_COMMANDS } from "./refused.fixture.mjs";

const read = (f) => fs.readFileSync(new URL("./" + f, import.meta.url), "utf8");
const WIRE = read("wire.js");
const HOST_JS = WIRE + "\n" + read("host.js");
const PHONE_JS = WIRE + "\n" + read("phone.js");
const PHONE = "p".repeat(32);
const HOST = "h".repeat(32);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (cond, ms = 3000) => {
  const t = Date.now();
  while (!cond() && Date.now() - t < ms) await sleep(20);
  return cond();
};

let cleanup = [];
afterEach(async () => {
  for (const c of cleanup.reverse()) await c();
  cleanup = [];
});

// A relay on its own port. `stop()` closes it with every connection; `start()` opens a fresh relay on
// the same port (phone numbers restart at 1, as after a restart).
async function relayAt(port = 0, opts = {}) {
  const relay = createRelay({ phoneToken: PHONE, hostToken: HOST, ...opts });
  const sockets = new Set();
  const server = http.createServer((_q, r) => { r.writeHead(404); r.end(); });
  server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
  server.on("upgrade", (req, sock) => relay.handleUpgrade(req, sock));
  await new Promise((r) => server.listen(port, "127.0.0.1", r));
  const stop = () => new Promise((r) => { relay.close(); for (const s of sockets) s.destroy(); server.close(r); });
  cleanup.push(stop);
  return { port: server.address().port, stop };
}
const relayUrl = (port, token) => `ws://127.0.0.1:${port}/?token=${token}`;

// Runs a script in a fresh stand-in window at `href`. Sockets it opens are closed after the test, and
// it does not reconnect after that.
function run(source, win, href = "https://omher.example/", globals = {}) {
  const sockets = [];
  let done = false;
  class TrackedWebSocket extends WebSocket {
    constructor(url) {
      super(url);
      if (done) this.close();
      sockets.push(this);
    }
  }
  const stop = () => { done = true; for (const s of sockets) s.close(); };
  cleanup.push(stop);
  win.__stop = stop;
  // Drops its relay socket the way a phone losing signal does; it connects again a second later.
  win.__drop = () => { for (const s of sockets) s.close(); };
  const timers = (fn, ms) => setTimeout(() => { if (!done) fn(); }, ms);
  const location = new URL(href);
  const storage = { getItem: () => null, setItem: () => {} };
  const ctx = vm.createContext({ window: win, location, localStorage: storage, WebSocket: TrackedWebSocket, setTimeout: timers, crypto, btoa, atob, ArrayBuffer, Uint8Array, Headers, URL, Promise, JSON, Map, Set, console, ...globals });
  vm.runInContext(source, ctx);
  return win;
}
const phone = (port, extra = {}) => run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), ...extra });
// Makes a phone run by phone() leave for good, and waits until the host has heard so.
async function stopPhone(win) {
  win.__stop();
  await sleep(300);
}

// A fake Rust side: records invokes; `answer(cmd, args)` decides each result. `callbacks` keeps every
// callback made, so a test can send what Rust would send down a channel.
function fakeTauri(answer = () => null) {
  const calls = [];
  const callbacks = new Map();
  let nextCb = 1;
  return {
    calls,
    callbacks,
    internals: {
      transformCallback: (fn) => { const id = nextCb++; callbacks.set(id, fn); return id; },
      unregisterCallback: (id) => calls.push(["unregisterCallback", id]),
      invoke: async (cmd, args) => { calls.push([cmd, args]); return answer(cmd, args); },
    },
  };
}
// The host script as the server's window runs it: on the host page, served by the app's protocol.
const HOST_PAGE = "tauri://localhost/remote-host.html";
const hostWith = (port, internals, href = HOST_PAGE) => run(HOST_JS, { __OMHER_RELAY__: relayUrl(port, HOST), __TAURI_INTERNALS__: internals }, href);

describe("host.js attaches the SSH links", () => {
  const link = (id, port, state = "connected") => ({ id, label: "Mac mini", host: "mini", state, ...(state === "connected" ? { url: `ws://127.0.0.1:${port}/?token=far` } : {}) });

  // The host script with a stand-in bridge on `bridge_url`; the relay's socket is a real one. `answer` replies to an op.
  async function hostAt(answer = () => ({ ok: true, result: {} })) {
    const { port } = await relayAt();
    const asked = [];
    const open = [];
    const heard = [];
    class Bridge {
      constructor(url) {
        if (!url.startsWith("ws://127.0.0.1:1/")) return new WebSocket(url);
        open.push(this);
        setTimeout(() => this.onopen?.(), 0);
      }
      send(raw) {
        const f = JSON.parse(raw);
        asked.push(f);
        setTimeout(() => this.onmessage?.({ data: JSON.stringify({ id: f.id, ...answer(f, asked.length) }) }), 0);
      }
    }
    const tauri = fakeTauri((cmd) => (cmd === "bridge_url" ? "ws://127.0.0.1:1/?token=own" : null));
    const quick = (fn, ms) => setTimeout(fn, ms >= 3000 ? 30 : ms); // the waits before a new try
    const win = run(HOST_JS, { __OMHER_RELAY__: relayUrl(port, HOST), __TAURI_INTERNALS__: tauri.internals }, HOST_PAGE, { WebSocket: Bridge, setTimeout: quick });
    const ph = new WebSocket(relayUrl(port, PHONE));
    cleanup.push(() => ph.close());
    ph.onmessage = (e) => heard.push(e.data);
    return { win, asked, open, heard, tauri };
  }

  it("attaches a link that is up, once per address, and lets a removed one go", async () => {
    const h = await hostAt();
    h.win.__OMHER_PEERS__(link("mac", 5, "connecting"));
    await sleep(60);
    expect(h.open).toHaveLength(0); // nothing to attach: no connection
    h.win.__OMHER_PEERS__(link("mac", 5));
    h.win.__OMHER_PEERS__(link("mac", 5));
    expect(await until(() => h.asked.length)).toBe(1);
    expect(h.asked[0]).toMatchObject({ op: "peers.attach", peer: "mac", label: "Mac mini", host: "mini", url: "ws://127.0.0.1:5/?token=far" });
    h.win.__OMHER_PEERS__(link("mac", 5, "reconnecting"));
    h.win.__OMHER_PEERS__(link("mac", 6)); // the link came back on another port
    expect(await until(() => h.asked.length === 2)).toBe(true);
    expect(h.asked[1].url).toContain(":6/");
    h.win.__OMHER_PEERS__(link("mac", 6, "removed"));
    expect(await until(() => h.asked.length === 3)).toBe(true);
    expect(h.asked[2]).toMatchObject({ op: "peers.detach", peer: "mac" });
    expect(h.heard.join("")).not.toContain("far"); // no phone hears of it
  });

  it("tries a failed attach again and attaches again on a bridge that started again", async () => {
    const h = await hostAt((_f, n) => (n === 1 ? { ok: false, error: { code: "peer_unreachable" } } : { ok: true, result: {} }));
    h.win.__OMHER_PEERS__(link("mac", 5));
    expect(await until(() => h.asked.length === 2)).toBe(true);
    await sleep(80);
    expect(h.asked).toHaveLength(2);
    h.open[0].onclose();
    expect(await until(() => h.open.length === 2 && h.asked.length === 3)).toBe(true);
    expect(h.tauri.calls.filter(([cmd]) => cmd === "bridge_url")).toHaveLength(2);
    expect(h.tauri.calls.some(([cmd]) => cmd.startsWith("peers_"))).toBe(false);
  });
});

describe("phone.js", () => {
  it("runs an invoke on the host and gets its reply, bytes included", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "reading_positions_load" ? new Uint8Array([1, 2, 3]).buffer : 42));
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    expect(await T.invoke("bridge_status", {})).toBe(42);
    const bytes = await T.invoke("reading_positions_load", {});
    expect([...new Uint8Array(bytes)]).toEqual([1, 2, 3]);
  });

  it("distinguishes a lost relay from a confirmed absent host before the first ready status", async () => {
    const relay = await relayAt();
    const events = [];
    const T = run(PHONE_JS, {
      __OMHER_RELAY__: relayUrl(relay.port, PHONE),
      dispatchEvent: (event) => events.push(event.type),
    }, undefined, { CustomEvent }).__TAURI_INTERNALS__;
    const status = () => T.invoke("bridge_status", {});
    await expect(status()).rejects.toBe("no host");
    events.length = 0;
    await relay.stop();
    expect(await until(() => events.includes("omher-relay-down"))).toBe(true);
    await expect(status()).rejects.toBe("relay disconnected");
    events.length = 0;
    await relayAt(relay.port);
    expect(await until(() => events.includes("omher-relay-down"))).toBe(true);
    await expect(status()).rejects.toBe("no host");
    hostWith(relay.port, fakeTauri(() => ({ state: "ready" })).internals);
    expect(await until(() => events.includes("omher-relay-restored"))).toBe(true);
    await expect(status()).resolves.toEqual({ state: "ready" });
  }, 15000);

  it("refuses everything pending when the relay goes, and sends nothing it refused once it is back", async () => {
    const relay = await relayAt();
    const port = relay.port;
    const tauri = fakeTauri((cmd) => (cmd === "reading_positions_load" ? new Promise(() => {}) : null));
    hostWith(port, tauri.internals);
    const events = [];
    const T = run(PHONE_JS, {
      __OMHER_RELAY__: relayUrl(port, PHONE),
      dispatchEvent: (event) => events.push(event.type),
    }, undefined, { CustomEvent }).__TAURI_INTERNALS__;
    expect(await T.invoke("bridge_status", {})).toBeNull();
    const pending = T.invoke("reading_positions_load", {}).then(() => "answered", (e) => "refused: " + e);
    expect(await until(() => tauri.calls.some(([c]) => c === "reading_positions_load"))).toBe(true);
    await relay.stop();
    expect(await Promise.race([pending, sleep(3000).then(() => "stuck")])).toBe("refused: relay disconnected");
    await expect(T.invoke("bridge_status", {})).rejects.toBe("relay disconnected");
    const whileDown = await T.invoke("bridge_status", {}).then(() => "answered", (e) => "refused: " + e);
    expect(whileDown).toMatch(/^refused: /);

    await relayAt(port);
    expect(await until(() => events.includes("omher-relay-restored"))).toBe(true);
    expect(await T.invoke("reading_positions_save", {})).toBeNull();
    expect(tauri.calls.map(([cmd]) => cmd)).toEqual(["bridge_status", "reading_positions_load", "reading_positions_save"]);
  }, 15000);
});

describe("host.js", () => {
  it("joins the relay only from the host page, not from about:blank or another page of the window", async () => {
    const r = await relayAt();
    const seen = [];
    const probe = new WebSocket(relayUrl(r.port, PHONE) + "&role=phone");
    probe.onmessage = (e) => seen.push(JSON.parse(e.data));
    await new Promise((res) => (probe.onopen = res));
    cleanup.push(() => probe.close());
    hostWith(r.port, fakeTauri().internals, "about:blank");
    hostWith(r.port, fakeTauri().internals, "tauri://localhost/index.html");
    await sleep(500);
    expect(seen.filter((m) => m.t === "host" && m.up)).toEqual([]);
    hostWith(r.port, fakeTauri().internals);
    expect(await until(() => seen.some((m) => m.t === "host" && m.up))).toBe(true);
  });

  it("makes no callback in the app's window for a phone, and forgets a phone that left", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => null);
    const host = hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const channel = "__CHANNEL__:" + T.transformCallback(() => {});
    await T.invoke("reading_positions_load", { onEvent: channel });
    expect(tauri.calls).toEqual([["reading_positions_load", { onEvent: channel }]]); // the phone's words, not a channel
    expect(tauri.callbacks.size).toBe(0);
    win.__stop();
    expect(await until(() => host.__OMHER_RELAY_HOST__.phones.size === 0)).toBe(true);
  });

  it.each(["success", "error"])("does not hand a reply that outlived a relay restart to the new phone with the same number (%s)", async (outcome) => {
    const joined = [];
    const opts = { log: (event, id) => { if (event === "phone up") joined.push(id); } };
    const relay = await relayAt(0, opts);
    const port = relay.port;
    let release;
    const gate = new Promise((r) => (release = r));
    const tauri = fakeTauri(async (cmd) => {
      if (cmd !== "reading_positions_load") return "fresh";
      await gate;
      if (outcome === "error") throw new Error("old error");
      return "old reply";
    });
    hostWith(port, tauri.internals);
    const first = phone(port);
    first.__TAURI_INTERNALS__.invoke("reading_positions_load", {}).catch(() => {});
    expect(await until(() => tauri.calls.some(([c]) => c === "reading_positions_load"))).toBe(true);
    await relay.stop();
    first.__stop(); // Do not let the original phone reclaim number 1 on reconnect.

    // A new relay numbers phones from 1 again; this phone gets the number the first one had.
    await relayAt(port, opts);
    const ph = new WebSocket(relayUrl(port, PHONE) + "&role=phone");
    ph.inbox = [];
    ph.onmessage = (e) => ph.inbox.push(JSON.parse(e.data));
    await new Promise((r) => (ph.onopen = r));
    expect(await until(() => ph.inbox.some((m) => m.t === "host" && m.up))).toBe(true);
    const gen = ph.inbox.find((m) => m.t === "host" && m.up).gen;
    ph.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "bridge_status", args: {} })); // the same request id as the old one
    expect(await until(() => tauri.calls.some(([c]) => c === "bridge_status"))).toBe(true);
    expect(joined).toEqual([1, 1]);
    release();
    // A round trip through the same ordered socket bounds delivery of the released reply.
    ph.send(JSON.stringify({ t: "inv", id: 2, gen, cmd: "reading_positions_save", args: {} }));
    expect(await until(() => ph.inbox.some((m) => m.t === "res" && m.id === 2))).toBe(true);
    expect(ph.inbox.filter((m) => m.t === "res").map((m) => [m.id, m.ok])).toEqual([[1, "fresh"], [2, "fresh"]]);
    ph.close();
  });
});

// A stand-in relay that hands the host whatever a test sends, refusing nothing, so host.js's own refusal is what
// is seen. Host frames are masked and small; frames to it go unmasked, as a server sends them.
async function bareRelay() {
  const got = [];
  let sock = null;
  const server = http.createServer();
  server.on("upgrade", (req, s) => {
    const accept = nodeCrypto.createHash("sha1").update(req.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
    s.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    sock = s;
    let buf = Buffer.alloc(0);
    s.on("data", (d) => {
      buf = Buffer.concat([buf, d]);
      for (;;) {
        if (buf.length < 2) return;
        let len = buf[1] & 127, off = 2;
        if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); off = 4; }
        if (buf.length < off + 4 + len) return;
        const m = buf.subarray(off, off + 4);
        const body = Buffer.from(buf.subarray(off + 4, off + 4 + len).map((b, i) => b ^ m[i & 3]));
        if ((buf[0] & 15) === 1) got.push(JSON.parse(body.toString()));
        buf = buf.subarray(off + 4 + len);
      }
    });
    s.on("error", () => {});
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  cleanup.push(() => new Promise((r) => { sock?.destroy(); server.close(r); }));
  const send = (o) => {
    const body = Buffer.from(JSON.stringify(o));
    const h = body.length < 126 ? Buffer.from([0x81, body.length]) : Buffer.from([0x81, 126, body.length >> 8, body.length & 255]);
    sock.write(Buffer.concat([h, body]));
  };
  return { port: server.address().port, got, send, joined: () => sock !== null };
}

describe("what a phone may run on the server (rule 113)", () => {
  const allow = JSON.parse(read("phone-allow.json"));
  const named = (groups) => Array.from(groups).flatMap((g) => g.names);
  const wire = vm.runInNewContext(`${WIRE}\nOmherWire`, {});

  it("wire.js names the same commands as phone-allow.json, and every group says why", () => {
    expect([...wire.PHONE_COMMANDS]).toEqual(named(allow.commands));
    expect([...wire.SERVER_COMMANDS]).toEqual(named(allow.server));
    for (const g of [...allow.server, ...allow.commands, ...allow.ops]) expect(g.why.length, g.names.join()).toBeGreaterThan(20);
    const ops = named(allow.ops);
    expect(new Set(ops).size).toBe(ops.length);
    expect(allow.ops.filter((g) => g.slot).map((g) => g.slot)).toEqual(["login_and_code"]); // the one place for that op
  });

  it("host.js runs only those from a phone and only the web server's own from phone 0", async () => {
    const r = await bareRelay();
    const tauri = fakeTauri(() => "ran");
    hostWith(r.port, tauri.internals);
    expect(await until(r.joined)).toBe(true);
    const asked = [...REFUSED_COMMANDS, "bridge_url", "a_command_added_tomorrow", ["bridge_status"], 7, null];
    asked.forEach((cmd, i) => r.send({ t: "inv", p: 1, id: 100 + i, cmd, args: {} }));
    ["remote_sessions", "session_write", "bridge_status"].forEach((cmd, i) => r.send({ t: "inv", p: 0, id: 300 + i, cmd, args: {} }));
    r.send({ t: "inv", p: 1, id: 1, cmd: "bridge_status", args: {} });
    r.send({ t: "inv", p: 0, id: 2, cmd: "bridge_url", args: {} });
    expect(await until(() => r.got.filter((m) => m.t === "res").length === asked.length + 5)).toBe(true);
    const res = (id) => r.got.find((m) => m.t === "res" && m.id === id);
    for (let i = 0; i < asked.length; i++) expect(res(100 + i).err, String(asked[i])).toMatch(/is not available from a phone$/);
    for (let i = 0; i < 3; i++) expect(res(300 + i).err).toMatch(/is not available from a phone$/);
    expect(res(1).ok).toBe("ran");
    expect(res(2).ok).toBe("ran");
    expect(tauri.calls.map(([c]) => c)).toEqual(["bridge_status", "bridge_url"]);
  });

  it("phone.js answers its own few, refuses the rest and sends the server neither", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => "ran on the server");
    hostWith(port, tauri.internals);
    const T = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_BRIDGE__: "wss://omher.example/bridge" }).__TAURI_INTERNALS__;
    expect(await T.invoke("bridge_status", {})).toBe("ran on the server");
    expect(await T.invoke("bridge_url")).toBe("wss://omher.example/bridge");
    expect(await T.invoke("plugin:dialog|open", { options: { directory: true } })).toBeNull();
    expect(await T.invoke("plugin:dialog|message", { message: "?" })).toBeNull();
    expect(await T.invoke("plugin:notification|is_permission_granted")).toBe(false);
    expect(await T.invoke("plugin:event|listen", { event: "x", handler: 1 })).toEqual(expect.any(Number));
    for (const cmd of [...REFUSED_COMMANDS.filter((c) => !c.startsWith("plugin:event") && c !== "plugin:dialog|open"), ["bridge_status"]]) {
      await expect(T.invoke(cmd, {}), String(cmd)).rejects.toMatch(/not available from a phone$/);
    }
    expect(tauri.calls.map(([c]) => c)).toEqual(["bridge_status"]);
  });

  it("leaves the page's saved state to the page: nothing of a terminal is put into it", () => {
    for (const f of ["phone.js", "host.js", "wire.js"]) expect(read(f), f).not.toMatch(/omher\.resume|session_start|shell_start|remote_attach|__OMHER_REMOTE_SESSIONS__/);
  });

  it("open_external blocks javascript: and data: URLs and opens only http/https/mailto", async () => {
    const { port } = await relayAt();
    const opened = [];
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), open: (...a) => opened.push(a) }, "https://omher.example/");
    const T = win.__TAURI_INTERNALS__;
    await T.invoke("open_external", { url: "javascript:alert(1)" });
    await T.invoke("open_external", { url: "data:text/html,<script>alert(1)</script>" });
    await T.invoke("open_external", { url: "" });
    for (const url of ["https://name@example.com", "https://:pass@example.com/", "/relative", "//example.com", "http:example.com", "mailto://user@example.com", "https://ex\nample.com"]) {
      await T.invoke("open_external", { url });
    }
    await T.invoke("open_external", { url: "https://example.com/ok" });
    await T.invoke("open_external", { url: "mailto:test@example.com" });
    expect(opened).toEqual([
      ["https://example.com/ok", "_blank", "noopener"],
      ["mailto:test@example.com", "_blank", "noopener"],
    ]);
  });
});

describe("reloading a phone's page for a deploy (NET-10)", () => {
  // A service worker container: `controller` as the page found it at load; `change()` fires controllerchange.
  const worker = (controller) => {
    const fns = [];
    return { controller, addEventListener: (t, fn) => t === "controllerchange" && fns.push(fn), change: () => fns.forEach((f) => f()) };
  };
  const tab = () => {
    const m = new Map();
    return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) };
  };
  const page = (port, build, sw, session, reloads) =>
    run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_BUILD__: build }, "https://omher.example/", {
      navigator: { serviceWorker: sw },
      sessionStorage: session,
      location: { href: "https://omher.example/", reload: () => reloads.push(build) },
    });

  it("does not reload a page whose worker was installed for the first time while it was open", async () => {
    const { port } = await relayAt(0, { buildId: "b1" });
    const reloads = [];
    const sw = worker(null);
    page(port, "b1", sw, tab(), reloads);
    await sleep(200);
    sw.change(); // clients.claim() of the first worker
    await sleep(50);
    expect(reloads).toEqual([]);
  });

  it("reloads once per deploy when the relay names the new build first and the new worker takes over after", async () => {
    const { port } = await relayAt(0, { buildId: "b2" });
    const reloads = [];
    const session = tab();
    page(port, "b1", worker({}), session, reloads); // the old page, its worker in control
    expect(await until(() => reloads.length === 1)).toBe(true);
    const sw = worker({});
    page(port, "b2", sw, session, reloads); // the page that reload brought
    await sleep(200);
    sw.change(); // the new deploy's worker takes it over
    await sleep(50);
    expect(reloads).toEqual(["b1"]);
  });

  it("reloads once per deploy when the new worker takes over first", async () => {
    const { port: oldPort } = await relayAt(0, { buildId: "b1" });
    const reloads = [];
    const session = tab();
    const sw = worker({});
    page(oldPort, "b1", sw, session, reloads);
    await sleep(200);
    sw.change();
    expect(await until(() => reloads.length === 1)).toBe(true);
    const { port } = await relayAt(0, { buildId: "b2" });
    page(port, "b2", worker({}), session, reloads);
    await sleep(300);
    expect(reloads).toEqual(["b1"]);
  });
});

it("install-service.sh unsets the remote tokens before it starts the app", () => {
  expect(read("install-service.sh")).toContain("unset OMHER_PHONE_TOKEN OMHER_HOST_TOKEN");
});
