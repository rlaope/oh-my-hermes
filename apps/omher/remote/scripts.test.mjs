// host.js and phone.js run as written, each after wire.js, in a stand-in `window` (node:vm), against a
// relay in this process. Rust is replaced by a fake `__TAURI_INTERNALS__` on the host side.
import nodeCrypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import vm from "node:vm";
import { afterEach, describe, expect, it } from "vitest";
import { createRelay } from "./relay.mjs";
import { parseResume } from "../src/app/resume";
import { parseKept } from "../src/sessions/kept";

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
async function relayAt(port = 0, opts = {}, chatOwner = () => "local") {
  const relay = createRelay({ phoneToken: PHONE, hostToken: HOST, ...opts });
  const sockets = new Set();
  const server = http.createServer((_q, r) => { r.writeHead(404); r.end(); });
  server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
  server.on("upgrade", (req, sock) => relay.handleUpgrade(req, sock, chatOwner()));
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
// What Rust was sent for `cmd`, and the host callback behind one of its channels.
const rustArgs = (tauri, cmd) => tauri.calls.find(([c]) => c === cmd)[1];
const rustChannel = (tauri, cmd, key) => tauri.callbacks.get(Number(rustArgs(tauri, cmd)[key].slice(12)));
const bytes = (n, fill = 0) => ({ message: new Uint8Array(n).fill(fill).buffer, index: 0 });
const CONV = "0b5c3f7e-1d2a-4c8e-9f00-123456789abc";
// The host script as the server's window runs it: on the host page, served by the app's protocol.
const HOST_PAGE = "tauri://localhost/remote-host.html";
const hostWith = (port, internals, href = HOST_PAGE) => run(HOST_JS, { __OMHER_RELAY__: relayUrl(port, HOST), __TAURI_INTERNALS__: internals }, href);

// A host spoken to directly, to control exactly when it answers.
async function rawHost(port, reply) {
  const ws = new WebSocket(relayUrl(port, HOST) + "&role=host");
  ws.inbox = [];
  ws.onmessage = (e) => { const m = JSON.parse(e.data); ws.inbox.push(m); const ok = reply?.(m); if (ok !== undefined) ws.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok })); };
  await new Promise((r) => (ws.onopen = r));
  cleanup.push(() => ws.close());
  return ws;
}

describe("phone.js", () => {
  it("runs an invoke on the host and gets its reply, bytes included", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "bytes" ? new Uint8Array([1, 2, 3]).buffer : 42));
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    expect(await T.invoke("answer", {})).toBe(42);
    const bytes = await T.invoke("bytes", {});
    expect([...new Uint8Array(bytes)]).toEqual([1, 2, 3]);
  });

  it("refuses what it sent to a replaced host, subscribes again on the new one, and unlistens with the new id", async () => {
    const { port } = await relayAt();
    await rawHost(port, (m) => (m.cmd === "plugin:event|listen" ? 101 : undefined)); // never answers "slow"
    const T = phone(port).__TAURI_INTERNALS__;
    const handler = T.transformCallback(() => {});
    const key = await T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
    const slow = T.invoke("slow", {}).then(() => "answered", (e) => "refused: " + e);

    const h2 = await rawHost(port, (m) => (m.cmd === "plugin:event|listen" ? 202 : m.cmd === "plugin:event|unlisten" ? null : undefined));
    expect(await Promise.race([slow, sleep(3000).then(() => "stuck")])).toBe("refused: no host");
    expect(await until(() => h2.inbox.some((m) => m.cmd === "plugin:event|listen"))).toBe(true);
    const relisten = h2.inbox.filter((m) => m.cmd === "plugin:event|listen");
    expect(relisten.map((m) => m.args)).toEqual([{ event: "demo", target: { kind: "Any" }, handler }]);

    await T.invoke("plugin:event|unlisten", { event: "demo", eventId: key });
    // The host can have seen listen before the phone receives the new id.
    expect(await until(() => h2.inbox.some((m) => m.cmd === "plugin:event|unlisten"))).toBe(true);
    expect(h2.inbox.filter((m) => m.cmd === "plugin:event|unlisten").map((m) => m.args)).toEqual([{ event: "demo", eventId: 202 }]);
  });

  for (const action of ["listen", "unlisten"]) {
    it(`bounds an unanswered event ${action} and releases the phone's connection`, async () => {
      const { port } = await relayAt();
      const host = await rawHost(port, (m) => {
        if (m.cmd === "plugin:event|" + action) return undefined;
        return m.cmd === "plugin:event|listen" ? 323 : null;
      });
      const deadlines = new Map();
      let active = true;
      cleanup.push(() => { active = false; });
      const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
        setTimeout(fn, ms) {
          if (ms !== 20_000) return setTimeout(() => { if (active) fn(); }, ms);
          const handle = {};
          deadlines.set(handle, fn);
          return handle;
        },
        clearTimeout(handle) {
          if (!deadlines.delete(handle)) clearTimeout(handle);
        },
      });
      const T = win.__TAURI_INTERNALS__;
      const handler = T.transformCallback(() => {});
      const listen = T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
      const pending = action === "listen" ? listen : T.invoke("plugin:event|unlisten", { event: "demo", eventId: await listen });
      const finished = pending.then(() => "answered", (err) => String(err));
      expect(await until(() => host.inbox.some(m => m.cmd === "plugin:event|" + action))).toBe(true);
      expect(deadlines.size).toBe(1);
      [...deadlines.values()][0]();
      expect(await finished).toBe("event subscription timed out");
      expect(await until(() => host.inbox.some(m => m.t === "gone"))).toBe(true);
    });
  }

  it("removing a replaying event listener cannot unlisten on a later host", async () => {
    const { port } = await relayAt();
    await rawHost(port, m => m.cmd === "plugin:event|listen" ? (m.args.event === "demo" ? 5 : 6) : null);
    const T = phone(port).__TAURI_INTERNALS__;
    const handler = T.transformCallback(() => {});
    const key = await T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
    await T.invoke("plugin:event|listen", { event: "witness", target: { kind: "Any" }, handler: T.transformCallback(() => {}) });
    const h2 = await rawHost(port, () => undefined);
    const old = () => h2.inbox.find(m => m.cmd === "plugin:event|listen");
    expect(await until(() => !!old())).toBe(true);
    await T.invoke("plugin:event|unlisten", { event: "demo", eventId: key });
    const third = await rawHost(port, m => m.cmd === "plugin:event|listen" ? 441 : null);
    expect(await until(() => third.inbox.some(m => m.cmd === "plugin:event|listen" && m.args.event === "witness"))).toBe(true);
    await T.invoke("plugin:event|unlisten", { event: "demo", eventId: key });
    await T.invoke("barrier");
    expect(third.inbox.filter(m => m.cmd?.startsWith("plugin:event|")).map(m => [m.cmd, m.args.event])).toEqual([["plugin:event|listen", "witness"]]);
  });

  it("only sends the new listener id for a delayed resubscription, even after a repeated cleanup", async () => {
    const { port } = await relayAt();
    await rawHost(port, (m) => m.cmd === "plugin:event|listen" ? 11 : null);
    const T = phone(port).__TAURI_INTERNALS__;
    const handler = T.transformCallback(() => {});
    const key = await T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
    const h = await rawHost(port, (m) => m.cmd === "plugin:event|listen" ? undefined : null);
    const registration = () => h.inbox.find((m) => m.cmd === "plugin:event|listen");
    expect(await until(() => !!registration())).toBe(true);
    const remove = () => T.invoke("plugin:event|unlisten", { event: "demo", eventId: key });
    await remove();
    await remove();
    const { p, id } = registration();
    h.send(JSON.stringify({ t: "res", p, id, ok: 22 }));
    const ids = () => h.inbox.filter((m) => m.cmd === "plugin:event|unlisten").map(m => m.args.eventId);
    expect(await until(() => ids().includes(22))).toBe(true);
    await remove();
    await T.invoke("barrier");
    expect(ids()).toEqual([22]);
  });

  it("once receives the stable phone key even when the host assigns a different id", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => cmd === "plugin:event|listen" ? 987 : null);
    hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const received = [];
    const handler = T.transformCallback((message) => {
      received.push(message);
      win.__TAURI_EVENT_PLUGIN_INTERNALS__.unregisterListener("done", message.id);
      void T.invoke("plugin:event|unlisten", { event: "done", eventId: message.id });
    });
    const key = await T.invoke("plugin:event|listen", { event: "done", target: { kind: "Any" }, handler });
    const fn = tauri.callbacks.get(rustArgs(tauri, "plugin:event|listen").handler);
    fn({ event: "done", id: 987, payload: "first" });
    fn({ event: "done", id: 987, payload: "extra" });
    expect(await until(() => tauri.calls.some(([cmd]) => cmd === "plugin:event|unlisten"))).toBe(true);
    await T.invoke("barrier");
    expect(received).toEqual([{ event: "done", id: key, payload: "first" }]);
    expect(tauri.calls.filter(([cmd]) => cmd === "plugin:event|unlisten")).toEqual([
      ["plugin:event|unlisten", { event: "done", eventId: 987 }],
    ]);
  });

  it("a local listener key cannot remove another phone's server listener", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => cmd === "plugin:event|listen" ? 83 : null);
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const handler = T.transformCallback(() => {});
    const key = await T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
    const other = new WebSocket(relayUrl(port, PHONE) + "&role=phone");
    const seen = [];
    other.onmessage = (e) => seen.push(JSON.parse(e.data));
    cleanup.push(() => other.close());
    const host = () => seen.find(m => m.t === "host" && m.up);
    expect(await until(() => !!host())).toBe(true);
    other.send(JSON.stringify({ t: "inv", id: 8, gen: host().gen, cmd: "plugin:event|unlisten", args: { event: "demo", eventId: 83 } }));
    const reply = () => seen.find(m => m.t === "res" && m.id === 8);
    expect(await until(() => !!reply())).toBe(true);
    expect(reply().err).toBeTruthy();
    expect(tauri.calls.some(([cmd]) => cmd === "plugin:event|unlisten")).toBe(false);
    await T.invoke("plugin:event|unlisten", { event: "demo", eventId: key });
    expect(tauri.calls.filter(([cmd]) => cmd === "plugin:event|unlisten")).toEqual([
      ["plugin:event|unlisten", { event: "demo", eventId: 83 }],
    ]);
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
    const tauri = fakeTauri((cmd) => (cmd === "never" ? new Promise(() => {}) : null));
    hostWith(port, tauri.internals);
    const events = [];
    const T = run(PHONE_JS, {
      __OMHER_RELAY__: relayUrl(port, PHONE),
      dispatchEvent: (event) => events.push(event.type),
    }, undefined, { CustomEvent }).__TAURI_INTERNALS__;
    expect(await T.invoke("first", {})).toBeNull();
    const pending = T.invoke("never", {}).then(() => "answered", (e) => "refused: " + e);
    expect(await until(() => tauri.calls.some(([c]) => c === "never"))).toBe(true);
    await relay.stop();
    expect(await Promise.race([pending, sleep(3000).then(() => "stuck")])).toBe("refused: relay disconnected");
    await expect(T.invoke("bridge_status", {})).rejects.toBe("relay disconnected");
    const whileDown = await T.invoke("while-down", {}).then(() => "answered", (e) => "refused: " + e);
    expect(whileDown).toMatch(/^refused: /);

    await relayAt(port);
    expect(await until(() => events.includes("omher-relay-restored"))).toBe(true);
    expect(await T.invoke("after", {})).toBeNull();
    expect(tauri.calls.map(([cmd]) => cmd)).toEqual(["first", "never", "after"]);
  }, 15000);
});

describe("phone.js commands answered on the phone", () => {
  it("puts this phone's sessions back stopped, so a reload starts no second copy of what the server still runs", async () => {
    const { port } = await relayAt();
    const store = new Map([["omher.resume", JSON.stringify({ v: 1, sessions: [{ id: "s1", running: true }, { id: "s2", running: false }] })]]);
    const localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
    run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, { localStorage });
    expect(JSON.parse(store.get("omher.resume")).sessions.map((s) => s.running)).toEqual([false, false]);

    const other = new Map([["omher.resume", JSON.stringify({ v: 2, sessions: [{ running: true }] })]]);
    run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, { localStorage: { getItem: (k) => other.get(k) ?? null, setItem: (k, v) => other.set(k, v) }, console: { warn: () => {} } });
    expect(JSON.parse(other.get("omher.resume")).sessions[0].running).toBe(true); // another version: left alone
  });

  it("turns the server's terminals into running, kept rows: this phone's own row for one it had, a new row for the rest", async () => {
    const { port } = await relayAt();
    const SHELL_LINK = "abcd2345wx";
    const server = [
      { id: 1, agent: "shell", cwd: "/w", link: SHELL_LINK, shell: "zsh", startedAt: 5, listed: true },
      { id: 2, agent: "claude", cwd: "/w", link: "srvlink234", conv: CONV, startedAt: 6, listed: true },
      { id: 3, agent: "codex", cwd: "/x", link: "other23456", startedAt: 7, listed: true },
    ];
    const saved = {
      v: 1, at: 1, bot: null, view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {},
      sessions: [
        { id: "s1", linkId: SHELL_LINK, agent: "shell", cwd: "/w", startedAt: 1, view: "terminal", running: false, title: "mine" },
        { id: "s4", linkId: "ownlink234", agent: "claude", cwd: "/w", startedAt: 2, view: "terminal", running: true, agentSession: CONV },
        { id: "s7", linkId: "gone234567", agent: "shell", cwd: "/w", startedAt: 3, view: "terminal", running: true },
      ],
    };
    const store = new Map([["omher.resume", JSON.stringify(saved)]]);
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_SESSIONS__: server }, undefined, { localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) } });
    // read as the page reads it at boot
    const snap = parseResume(store.get("omher.resume"));
    const rows = snap.sessions.map((s) => [s.id, s.agent, s.linkId, s.running, s.view]);
    expect(rows).toEqual([
      ["s1", "shell", SHELL_LINK, true, "terminal"], // same link: this phone's row, its name kept
      ["s4", "claude", "srvlink234", true, "terminal"], // same Claude Code conversation: no second row
      ["s7", "shell", "gone234567", false, "terminal"], // no longer on the server: stopped
      ["s8", "codex", "other23456", true, "terminal"], // another phone's: a new row, numbered after this phone's own
    ]);
    expect(snap.sessions[0].title).toBe("mine");
    expect(snap.sessions[3]).toMatchObject({ cwd: "/x", startedAt: 7, open: "terminal" });
    expect(parseKept(win.__OMHER_KEPT__).sort()).toEqual([SHELL_LINK, "other23456", "srvlink234"].sort());

    // a phone that never opened omher gets the server's terminals all the same
    const empty = new Map();
    const fresh = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_SESSIONS__: server.slice(2) }, undefined, { localStorage: { getItem: (k) => empty.get(k) ?? null, setItem: (k, v) => empty.set(k, v) } });
    expect(parseResume(empty.get("omher.resume")).sessions.map((s) => [s.id, s.linkId, s.running])).toEqual([["s1", "other23456", true]]);
    expect(fresh.__OMHER_KEPT__).toEqual(["other23456"]);
  });

  it.each([false, true])("keeps exact terminal links ahead of shared conversations (reversed: %s)", async reversed => {
    const { port } = await relayAt();
    const sessions = ["oldlink234", "srvlink234"].map((linkId, i) => ({
      id: `s${i + 1}`, linkId, agent: "claude", agentSession: CONV, cwd: "/w", startedAt: 1,
      view: "terminal", running: true, title: i ? "selected" : "older",
    }));
    const server = ["other23456", "srvlink234"].map((link, i) => ({
      id: i + 1, agent: "claude", cwd: "/w", link, conv: CONV, listed: true,
    }));
    const restore = (saved, live) => {
      const store = new Map([["omher.resume", JSON.stringify({ v: 1, sessions: saved, session: "s2" })]]);
      run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_SESSIONS__: live }, undefined,
        { localStorage: { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) } });
      return JSON.parse(store.get("omher.resume")).sessions;
    };
    const live = reversed ? server.slice().reverse() : server;
    expect(restore(sessions, live)).toMatchObject([
      { id: "s1", linkId: "other23456", running: true },
      { id: "s2", linkId: "srvlink234", title: "selected", running: true },
    ]);
    // Neither two old rows nor two live processes identify a unique continuation.
    expect(restore(sessions, [server[0]])).toMatchObject([
      { id: "s1", running: false }, { id: "s2", running: false }, { id: "s3", linkId: "other23456", running: true },
    ]);
    expect(restore(sessions.slice(0, 1), live)).toMatchObject([
      { id: "s1", running: false }, ...live.map(t => ({ linkId: t.link, running: true })),
    ]);
  });

  it("answers bridge_url, dialogs and window_close itself and refuses what would act on the server's desktop, sending none of them", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => "ran on the server");
    hostWith(port, tauri.internals);
    const opened = [];
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_BRIDGE__: "wss://omher.example/bridge?token=t", open: (...a) => opened.push(a) });
    const T = win.__TAURI_INTERNALS__;
    expect(await T.invoke("echo", {})).toBe("ran on the server"); // the relay is up

    expect(await T.invoke("bridge_url")).toBe("wss://omher.example/bridge?token=t");
    expect(await T.invoke("plugin:dialog|open", { options: { directory: false } })).toBeNull(); // files: not offered; folders: the picker (browser test)
    expect(await T.invoke("plugin:dialog|message", { message: "?" })).toBeNull();
    expect(await T.invoke("window_close")).toBeNull();
    expect(await T.invoke("window_prefs", { hide: false, open: "", report: "", quit: "" })).toBeNull(); // the server's tray stays as it is
    expect(await T.invoke("session_close_all")).toBeNull(); // the server's terminals keep running
    expect(await T.invoke("chat_close_all")).toBeNull();
    for (const cmd of ["term_share_prune", "term_history_prune", "session_files_prune"]) expect(await T.invoke(cmd, { keep: [] })).toBeNull();
    expect(await T.invoke("plugin:notification|is_permission_granted")).toBe(false);
    // this build's own releases are not the desktop omher's: no update is offered from that channel
    expect(await T.invoke("plugin:updater|check", { timeout: 30_000 })).toBeNull();
    expect(await T.invoke("update_mode")).toBe("manual");
    expect(await T.invoke("update_failed")).toBeNull();
    expect(await T.invoke("update_held")).toBeNull();
    expect(await T.invoke("session_end_saved", { n: 1 })).toBeNull();
    expect(await T.invoke("open_external", { url: "https://example.com/a" })).toBeNull();
    expect(opened).toEqual([["https://example.com/a", "_blank", "noopener"]]);
    for (const cmd of ["plugin:process|restart", "plugin:process|exit", "update_download", "update_cancel", "update_install", "update_at_quit", "open_media", "term_path_open", "session_reveal", "session_open_terminal", "open_hermes_auth", "open_hermes_sign_in", "forward_open"]) {
      await expect(T.invoke(cmd, {})).rejects.toMatch(/not available from a phone$/);
    }
    expect(tauri.calls.map(([c]) => c)).toEqual(["echo"]);
  });

  it("points remote_check's link at /bridge by its port, after running it on the server", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "remote_check" ? { check: 7, url: "ws://127.0.0.1:41234/?token=remote" } : null));
    hostWith(port, tauri.internals);
    const T = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_BRIDGE__: "wss://omher.example/bridge?token=t" }).__TAURI_INTERNALS__;
    const r = await T.invoke("remote_check", { host: "box", port: null });
    expect(r).toEqual({ check: 7, url: "wss://omher.example/bridge?token=t&link=41234" });
    expect(tauri.calls.map(([c, a]) => [c, a])).toEqual([["remote_check", { host: "box", port: null }]]);
  });

  it("checks /api/update on the phone when the server enables the omher update channel", async () => {
    const { port } = await relayAt();
    const calls = [];
    const fakeFetch = async (url, init) => {
      calls.push([url, init?.headers]);
      return { ok: true, json: async () => ({ update: { version: "0.2.0" } }) };
    };
    const T = run(
      PHONE_JS,
      { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_UPDATE_CHANNEL__: true },
      undefined,
      { fetch: fakeFetch },
    ).__TAURI_INTERNALS__;
    expect(await T.invoke("update_mode")).toBe("manual");
    expect(await T.invoke("plugin:updater|check", { timeout: 30_000 })).toEqual({ version: "0.2.0", rid: 0 });
    expect(calls).toEqual([["/api/update", { "X-Omher-Token": PHONE }]]);
  });

  it("updates an existing row's agentSession when the server reports a newer conversation id for the same link", async () => {
    const { port } = await relayAt();
    const NEW_CONV = "22222222-2222-4222-8222-222222222222";
    const store = new Map([
      [
        "omher.resume",
        JSON.stringify({
          v: 1,
          at: 1,
          bot: null,
          view: "terminal",
          session: "s1",
          panelOpen: false,
          panelTab: "details",
          runsFull: false,
          runId: null,
          drafts: {},
          sessions: [{ id: "s1", agent: "claude", cwd: "/w", startedAt: 1, linkId: "abcd2345wx", agentSession: CONV, running: true, view: "terminal", open: "terminal" }],
        }),
      ],
    ]);
    run(
      PHONE_JS,
      {
        __OMHER_RELAY__: relayUrl(port, PHONE),
        __OMHER_REMOTE_SESSIONS__: [{ id: 4, agent: "claude", cwd: "/w", link: "abcd2345wx", conv: NEW_CONV, listed: true }],
      },
      undefined,
      { localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) } },
    );
    const snap = parseResume(store.get("omher.resume"));
    expect(snap.sessions[0].agentSession).toBe(NEW_CONV);
  });

  it("stops pointerdown and mousedown propagation on the folder picker scrim and keeps the sheet out of the safe areas", async () => {
    const { port } = await relayAt();
    const mkEl = (tag) => {
      const listeners = new Map();
      const el = {
        tagName: tag.toUpperCase(),
        dataset: {},
        children: [],
        textContent: "",
        disabled: false,
        checked: false,
        style: {},
        set innerHTML(html) { this._html = html; },
        get innerHTML() { return this._html || ""; },
        attachShadow() {
          const scrim = mkEl("div");
          const sheet = mkEl("div");
          const choose = mkEl("button");
          const list = mkEl("ul");
          const note = mkEl("div");
          const path = mkEl("div");
          const up = mkEl("button");
          const home = mkEl("button");
          const hidden = mkEl("input");
          const title = mkEl("h2");
          scrim._sheet = sheet;
          const map = { "#t": title, ".path": path, ".up": up, ".home": home, ".hidden": hidden, ul: list, ".note": note, ".cancel": mkEl("button"), ".choose": choose, ".scrim": scrim, ".sheet": sheet };
          this._shadow = {
            set innerHTML(html) { this._html = html; },
            get innerHTML() { return this._html || ""; },
            querySelector: (sel) => map[sel] ?? null,
          };
          return this._shadow;
        },
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        dispatch(type, ev) {
          for (const fn of listeners.get(type) ?? []) fn(ev);
        },
        append(...nodes) { this.children.push(...nodes); },
        replaceChildren(...nodes) { this.children = [...nodes]; },
        remove() {},
        focus() {},
      };
      return el;
    };
    const body = mkEl("body");
    const doc = {
      body,
      createElement: (tag) => mkEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    const fakeFetch = async () => ({ ok: true, json: async () => ({ path: "/w", parent: "/", home: "/w", dirs: [] }) });
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
      document: doc,
      fetch: fakeFetch,
      URLSearchParams,
    });
    const pending = win.__TAURI_INTERNALS__.invoke("plugin:dialog|open", { options: { directory: true, multiple: false, defaultPath: "/w" } });
    await sleep(30);
    const host = body.children.find((c) => "omherPicker" in c.dataset);
    expect(host).toBeDefined();
    expect(host._shadow._html).toContain("env(safe-area-inset-bottom");
    const scrim = host._shadow.querySelector(".scrim");
    for (const type of ["mousedown", "pointerdown"]) {
      let stopped = false;
      scrim.dispatch(type, { stopPropagation() { stopped = true; } });
      expect(stopped, type).toBe(true);
    }
    host._shadow.querySelector(".choose").onclick();
    expect(await pending).toBe("/w");
  });

  it("draws the folder picker in the app's tokens, with no colour, blur or grab bar of its own", async () => {
    const { port } = await relayAt();
    const mkEl = (tag) => {
      const el = {
        tagName: tag.toUpperCase(),
        dataset: {},
        children: [],
        textContent: "",
        disabled: false,
        checked: false,
        style: {},
        attachShadow() {
          const empty = mkEl("div");
          const map = { "#t": mkEl("h2"), ".path": mkEl("div"), ".up": mkEl("button"), ".home": mkEl("button"), ".hidden": mkEl("input"), ul: mkEl("ul"), ".note": mkEl("div"), ".cancel": mkEl("button"), ".choose": mkEl("button"), ".scrim": empty, ".sheet": empty };
          this._shadow = {
            set innerHTML(html) { this._html = html; },
            get innerHTML() { return this._html || ""; },
            querySelector: (sel) => map[sel] ?? null,
          };
          return this._shadow;
        },
        addEventListener() {},
        append(...nodes) { this.children.push(...nodes); },
        replaceChildren(...nodes) { this.children = [...nodes]; },
        remove() {},
        focus() {},
      };
      return el;
    };
    const body = mkEl("body");
    const doc = {
      documentElement: { dataset: { theme: "dark" } },
      body,
      createElement: (tag) => mkEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    const fakeFetch = async () => ({ ok: true, json: async () => ({ path: "/w", parent: "/", home: "/w", dirs: [] }) });
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
      document: doc,
      fetch: fakeFetch,
      URLSearchParams,
    });
    const pending = win.__TAURI_INTERNALS__.invoke("plugin:dialog|open", { options: { directory: true, multiple: false, defaultPath: "/w" } });
    await sleep(30);
    const host = body.children.find((c) => "omherPicker" in c.dataset);
    expect(host).toBeDefined();
    // e2e/narrow-port.spec.ts checks the drawn result against the app in both themes
    const css = host._shadow._html;
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(/i);
    expect(css).not.toContain("backdrop-filter");
    expect(css).not.toContain('class="grab"');
    expect(css).toContain("background: var(--scrim)");
    expect(css).toContain("background: var(--pop)");
    expect(css).toContain("min-height: 44px");
    host._shadow.querySelector(".cancel").onclick();
    expect(await pending).toBeNull();
  });

  describe("folder picker", () => {
    const mkPickerDoc = (lang) => {
      const mkEl = (tag) => {
        const listeners = new Map();
        const el = {
          tagName: tag.toUpperCase(),
          dataset: {},
          children: [],
          textContent: "",
          disabled: false,
          checked: false,
          style: {},
          attachShadow() {
            const map = {
              "#t": mkEl("h2"),
              ".path": mkEl("div"),
              ".up": mkEl("button"),
              ".home": mkEl("button"),
              ".hidden": mkEl("input"),
              ".hidden-label": mkEl("span"),
              ul: mkEl("ul"),
              ".note": mkEl("div"),
              ".cancel": mkEl("button"),
              ".choose": mkEl("button"),
              ".scrim": mkEl("div"),
              ".sheet": mkEl("div"),
            };
            this._shadow = {
              set innerHTML(html) {
                this._html = html;
                const upM = /<button class="up"[^>]*>([^<]*)<\/button>/.exec(html);
                const homeM = /<button class="home"[^>]*>([^<]*)<\/button>/.exec(html);
                const hiddenM = /<input class="hidden"[^>]*>\s*([^<]*)<\/label>/.exec(html);
                const cancelM = /<button class="cancel"[^>]*>([^<]*)<\/button>/.exec(html);
                const chooseM = /<button class="primary choose"[^>]*>([^<]*)<\/button>/.exec(html);
                if (upM) map[".up"].textContent = upM[1].trim();
                if (homeM) map[".home"].textContent = homeM[1].trim();
                if (hiddenM) map[".hidden-label"].textContent = hiddenM[1].trim();
                if (cancelM) map[".cancel"].textContent = cancelM[1].trim();
                if (chooseM) map[".choose"].textContent = chooseM[1].trim();
              },
              get innerHTML() { return this._html || ""; },
              querySelector: (sel) => map[sel] ?? null,
            };
            return this._shadow;
          },
          addEventListener(type, fn) {
            if (!listeners.has(type)) listeners.set(type, []);
            listeners.get(type).push(fn);
          },
          append(...nodes) { this.children.push(...nodes); },
          replaceChildren(...nodes) { this.children = [...nodes]; },
          remove() {},
          focus() {},
        };
        return el;
      };
      const body = mkEl("body");
      return {
        body,
        doc: {
          documentElement: { lang, dataset: { theme: "dark" } },
          body,
          createElement: (tag) => mkEl(tag),
          addEventListener() {},
          removeEventListener() {},
        },
      };
    };

    async function openPicker(lang = "en", saved = null) {
      const { port } = await relayAt();
      const { doc, body } = mkPickerDoc(lang);
      let focused = 0;
      doc.activeElement = { focus() { focused++; } };
      const requests = [];
      const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
        document: doc,
        localStorage: { getItem: (key) => key === "omher.lang" ? saved : null, setItem() {} },
        URLSearchParams,
        fetch: (url) => new Promise((resolve) => {
          const query = new URL(url, "https://omher.example").searchParams;
          requests.push({
            path: query.get("path"), hidden: query.get("hidden"),
            reply(value, ok = true) {
              resolve({ ok, json: async () => value });
              return new Promise(setImmediate);
            },
          });
        }),
      });
      const invoke = win.__TAURI_INTERNALS__.invoke;
      const result = invoke("plugin:dialog|open", { options: { directory: true, multiple: false, defaultPath: "/w" } });
      const root = body.children.find((c) => "omherPicker" in c.dataset)._shadow;
      return { invoke, result, requests, focused: () => focused, $: root.querySelector };
    }

    const korean = ["서버 폴더 선택", "상위", "홈", "숨김 폴더", "취소", "이 폴더 선택",
      "폴더를 불러오는 중…", "하위 폴더가 없어요.", "폴더를 읽을 수 없어요."];
    const koreanRefusals = ["앱 다시 시작 기능은 모바일에서 지원하지 않아요.", "시스템 터미널 열기 기능은 모바일에서 지원하지 않아요."];
    it.each([
      ["fr", null, ["Choose a folder on the server", "Up", "Home", "Hidden folders", "Cancel", "Choose this folder",
        "Loading folders…", "No folders here.", "the folder could not be read"],
        ["Restarting the app is not available from a phone", "Opening the system terminal is not available from a phone"]],
      ["ko", null, korean, koreanRefusals],
      ["", "ko", korean, koreanRefusals],
      ["ja-JP", "ko", ["サーバー上のフォルダを選択", "上へ", "ホーム", "隠しフォルダ", "キャンセル", "このフォルダを選択",
        "フォルダを読み込み中…", "サブフォルダはありません。", "フォルダを読み込めません。"],
        ["モバイルではアプリの再起動に対応していません。", "モバイルではシステムターミナルの起動に対応していません。"]],
      ["zh-CN", null, ["选择服务器上的文件夹", "上一级", "主目录", "隐藏文件夹", "取消", "选择此文件夹",
        "正在加载文件夹…", "没有子文件夹。", "无法读取文件夹。"],
        ["移动设备不支持重启应用。", "移动设备不支持打开系统终端。"]],
    ])("uses the page language %s or saved language %s", async (lang, saved, labels, [restart, terminal]) => {
      const { $, requests, result, invoke } = await openPicker(lang, saved);
      const text = ["#t", ".up", ".home", ".hidden-label", ".cancel", ".choose", ".note"].map((s) => $(s).textContent);
      await requests[0].reply({ path: "/w", parent: "/", dirs: [] });
      const empty = $(".note").textContent;
      $(".home").onclick();
      await requests[1].reply({}, false);
      expect([...text, empty, $(".note").textContent]).toEqual(labels);
      $(".cancel").onclick();
      expect(await result).toBeNull();
      await expect(invoke("plugin:process|restart")).rejects.toBe(restart);
      await expect(invoke("session_open_terminal")).rejects.toBe(terminal);
    });

    it("only chooses the child once its listing arrives, even with repeated taps", async () => {
      const { $, requests, result, focused } = await openPicker();
      const choose = $(".choose");
      const initiallyDisabled = choose.disabled;
      await requests[0].reply({ path: "/w", parent: "/", dirs: ["child"] });
      expect(choose.disabled).toBe(false);
      $("ul").children[0].children[0].onclick();
      expect(requests[1].path).toBe("/w/child");
      const pendingDisabled = choose.disabled;
      choose.onclick();
      choose.onclick();
      await requests[1].reply({ path: "/w/child", parent: "/w", dirs: [] });
      expect(choose.disabled).toBe(false);
      choose.onclick();
      choose.onclick();
      expect(await result).toBe("/w/child");
      expect([initiallyDisabled, pendingDisabled]).toEqual([true, true]);
      expect(focused()).toBe(1);
    });

    it("keeps Choose disabled when an older response beats the last folder tapped", async () => {
      const { $, requests, result } = await openPicker();
      await requests[0].reply({ path: "/w", parent: "/", dirs: ["one", "two"] });
      for (const row of $("ul").children) row.children[0].onclick();
      expect(requests.map((r) => r.path)).toEqual(["/w", "/w/one", "/w/two"]);
      await requests[1].reply({ path: "/w/one", parent: "/w", dirs: [] });
      expect($(".choose").disabled).toBe(true);
      $(".choose").onclick();
      await requests[2].reply({ path: "/w/two", parent: "/w", dirs: [] });
      expect($(".path").textContent).toBe("/w/two");
      $(".choose").onclick();
      expect(await result).toBe("/w/two");
    });

    it("keeps a failed navigation unselectable until a successful retry", async () => {
      const { $, requests, result } = await openPicker();
      await requests[0].reply({ path: "/w", parent: "/", dirs: [] });
      $(".up").onclick();
      await requests[1].reply({ error: "not allowed" }, false);
      expect($(".note").textContent).toBe("not allowed");
      $(".choose").onclick();
      expect($(".choose").disabled).toBe(true);
      $(".home").onclick();
      await requests[2].reply({ path: "/home", parent: "/", dirs: [] });
      $(".choose").onclick();
      expect(await result).toBe("/home");
    });

    it("refreshes the requested folder when hidden folders change mid-navigation", async () => {
      const { $, requests, result } = await openPicker();
      await requests[0].reply({ path: "/w", parent: "/", dirs: ["child"] });
      $("ul").children[0].children[0].onclick();
      $(".hidden").checked = true;
      $(".hidden").onchange();
      expect(requests[2]).toMatchObject({ path: "/w/child", hidden: "1" });
      await requests[2].reply({ path: "/w/child", parent: "/w", dirs: [".config"] });
      await requests[1].reply({}, false);
      expect($("ul").children[0].children[0].textContent).toBe(".config");
      expect($(".note").textContent).toBe("");
      $(".choose").onclick();
      expect(await result).toBe("/w/child");
    });

    it("does not start a fallback over a newer navigation", async () => {
      const { $, requests, result } = await openPicker();
      $(".home").onclick();
      await requests[0].reply({}, false);
      expect(requests).toHaveLength(2);
      $(".cancel").onclick();
      await requests[1].reply({ path: "/home", parent: "/", dirs: [] });
      expect(await result).toBeNull();
      expect($(".path").textContent).toBe("");
      expect(requests).toHaveLength(2);
    });

    it("does not read home after cancelling the first request", async () => {
      const { $, requests, result } = await openPicker();
      $(".cancel").onclick();
      await requests[0].reply({}, false);
      expect(await result).toBeNull();
      expect(requests).toHaveLength(1);
    });

    it.each([
      ["ja", "アクセスが拒否されました。"],
      ["zh", "无权访问此文件夹。"],
    ])("translates server errors for %s and rejects an incomplete listing", async (saved, denied) => {
      const { $, requests, result } = await openPicker("", saved);
      await requests[0].reply({ path: "/w", parent: "/", dirs: [] });
      $(".up").onclick();
      await requests[1].reply({ error: "not allowed" }, false);
      expect($(".note").textContent).toBe(denied);
      $(".home").onclick();
      await requests[2].reply({ path: "/broken", parent: "/" });
      $(".choose").onclick();
      $(".cancel").onclick();
      expect(await result).toBeNull();
    });

    it("reports a failed home fallback in the saved language", async () => {
      const { $, requests, result } = await openPicker("", "ko");
      await requests[0].reply({}, false);
      await requests[1].reply({}, false);
      expect(requests).toHaveLength(2);
      expect($(".note").textContent).toBe("폴더를 읽을 수 없어요.");
      expect($(".choose").disabled).toBe(true);
      $(".cancel").onclick();
      expect(await result).toBeNull();
    });

    it("falls back to home once when the initial folder cannot be read", async () => {
      const { $, requests, result } = await openPicker();
      await requests[0].reply({}, false);
      expect(requests.map((r) => r.path)).toEqual(["/w", ""]);
      await requests[1].reply({ path: "/home", parent: "/", dirs: [] });
      $(".choose").onclick();
      expect(await result).toBe("/home");
    });
  });
});

describe("host.js", () => {
  it("credits a terminal's output as it arrives, with its phone or without, and drops the phone's own credit", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: 9, cwd: "/tmp" } : null));
    hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const got = [];
    const data = T.transformCallback((m) => got.push(m));
    const exit = T.transformCallback(() => {});
    await T.invoke("shell_start", { cwd: "/tmp", onData: "__CHANNEL__:" + data, onExit: "__CHANNEL__:" + exit });
    const out = rustChannel(tauri, "shell_start", "onData");
    const acks = () => tauri.calls.filter(([c]) => c === "session_ack").map(([, a]) => a);

    out(bytes(10)); // its phone is here and gets it; the host has credited it already
    expect(await until(() => got.length === 1)).toBe(true);
    expect(acks()).toEqual([{ id: 9, bytes: 10 }]);
    await T.invoke("session_ack", { id: 9, bytes: 10 }); // the page's own credit would count twice: dropped
    expect(acks()).toEqual([{ id: 9, bytes: 10 }]);

    await stopPhone(win);
    out(bytes(1000));
    out(bytes(24));
    expect(acks()).toEqual([{ id: 9, bytes: 10 }, { id: 9, bytes: 1000 }, { id: 9, bytes: 24 }]);
    out({ end: true, index: 3 });
    expect(tauri.calls.filter(([c, a]) => c === "unregisterCallback" && a === Number(rustArgs(tauri, "shell_start").onData.slice(12)))).toHaveLength(1);
  });

  it("passes pasted strings starting with the channel prefix unchanged in session_write and term_history_save without growing callbacks", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: 9, cwd: "/tmp" } : null));
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    await T.invoke("shell_start", { cwd: "/tmp", onData: "__CHANNEL__:" + T.transformCallback(() => {}), onExit: "__CHANNEL__:" + T.transformCallback(() => {}) });
    const made = tauri.callbacks.size;
    const typed = ["__CHANNEL__:7", "__CHANNEL__:7\nrm -rf build\n", "__CHANNEL__:x"];
    for (const data of typed) await T.invoke("session_write", { id: 9, data });
    for (const text of typed) await T.invoke("term_history_save", { key: "k", text, since: 0 });
    expect(tauri.calls.filter(([c]) => c === "session_write").map(([, a]) => a.data)).toEqual(typed);
    expect(tauri.calls.filter(([c]) => c === "term_history_save").map(([, a]) => a.text)).toEqual(typed);
    expect(tauri.callbacks.size).toBe(made);
  });

  it("keeps a string under a nested onEvent key inside a data argument as data", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => null);
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const made = tauri.callbacks.size;
    const nested = { onEvent: "__CHANNEL__:7", deep: { onEvent: "__CHANNEL__:+3", onData: "__CHANNEL__:x" }, list: [{ onEvent: "__CHANNEL__:9" }] };
    await T.invoke("custom_agent_bot_preview", { label: "x", program: "p", args: ["__CHANNEL__:7"], nested, install: "" });
    expect(rustArgs(tauri, "custom_agent_bot_preview").args).toEqual(["__CHANNEL__:7"]);
    expect(rustArgs(tauri, "custom_agent_bot_preview").nested).toEqual(nested);
    expect(tauri.callbacks.size).toBe(made);
  });

  it("delivers real channel messages through all three top-level channel slots", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => null);
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const events = [], data = [], exits = [];
    await T.invoke("peers_watch", { onEvent: "__CHANNEL__:" + T.transformCallback((m) => events.push(m)) });
    await T.invoke("app_three_slots", {
      onEvent: "__CHANNEL__:" + T.transformCallback((m) => events.push(m)),
      onData: "__CHANNEL__:" + T.transformCallback((m) => data.push(m)),
      onExit: "__CHANNEL__:" + T.transformCallback((m) => exits.push(m)),
      note: "__CHANNEL__:7",
    });
    expect(rustArgs(tauri, "app_three_slots").note).toBe("__CHANNEL__:7");
    rustChannel(tauri, "peers_watch", "onEvent")({ index: 0, message: "peer-up" });
    rustChannel(tauri, "app_three_slots", "onEvent")({ index: 0, message: "ev" });
    rustChannel(tauri, "app_three_slots", "onData")({ index: 0, message: " chunk" });
    rustChannel(tauri, "app_three_slots", "onExit")({ index: 0, message: 0 });
    expect(await until(() => events.length === 2 && data.length === 1 && exits.length === 1)).toBe(true);
    expect(events.map((m) => m.message)).toEqual(["peer-up", "ev"]);
    expect(data[0].message).toBe(" chunk");
    expect(exits[0].message).toBe(0);
  });

  it("refuses malformed values in onEvent, onData, and onExit for app commands without invoking Rust or leaking callbacks", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => "ran");
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const badValues = ["__CHANNEL__:+3", "__CHANNEL__:x", "__CHANNEL__:9007199254740992", 3, null, {}];
    let freshCb = 500;
    for (const slot of ["onEvent", "onData", "onExit"]) {
      for (const bad of badValues) {
        const before = tauri.callbacks.size;
        await expect(T.invoke("peers_watch", { [slot]: bad }), `${slot}=${String(bad)}`).rejects.toBeDefined();
        expect(tauri.calls).toEqual([]);
        expect(tauri.callbacks.size).toBe(before);
      }
      // C3: a valid slot paired with a malformed sibling slot must not allocate a callback before refusal.
      const other = slot === "onEvent" ? "onData" : "onEvent";
      const before = tauri.callbacks.size;
      await expect(T.invoke("peers_watch", { [other]: "__CHANNEL__:" + freshCb++, [slot]: "__CHANNEL__:+3" })).rejects.toBeDefined();
      expect(tauri.calls).toEqual([]);
      expect(tauri.callbacks.size).toBe(before);
    }
  });

  it("refuses malformed onData or onExit across all terminal start commands before starting a terminal or invoking Rust", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => ({ id: 77, cwd: "/tmp" }));
    const hostWin = hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const termCmds = ["gh_login_start", "session_start", "shell_start", "rterm_start", "kept_attach"];
    let freshCb = 700;
    for (const cmd of termCmds) {
      for (const bad of ["__CHANNEL__:+3", "__CHANNEL__:x", 3, null, undefined]) {
        const before = tauri.callbacks.size;
        await expect(T.invoke(cmd, { link: "unlisted23", onData: bad, onExit: "__CHANNEL__:" + freshCb++ }), `${cmd} onData=${String(bad)}`).rejects.toBeDefined();
        await expect(T.invoke(cmd, { link: "unlisted23", onData: "__CHANNEL__:" + freshCb++, onExit: bad }), `${cmd} onExit=${String(bad)}`).rejects.toBeDefined();
        expect(tauri.calls).toEqual([]);
        expect(tauri.callbacks.size).toBe(before);
        expect(hostWin.__OMHER_RELAY_HOST__.terms.size).toBe(0);
      }
      const before = tauri.callbacks.size;
      await expect(T.invoke(cmd, { link: "unlisted23", onData: "__CHANNEL__:" + freshCb++, onExit: "__CHANNEL__:" + freshCb++, onEvent: "__CHANNEL__:+3" })).rejects.toBeDefined();
      expect(tauri.calls).toEqual([]);
      expect(tauri.callbacks.size).toBe(before);
      expect(hostWin.__OMHER_RELAY_HOST__.terms.size).toBe(0);
    }
  });

  it("maps plugin: channel tokens recursively in handler and nested slots, including __CHANNEL__:+3, through that phone's table", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(() => "ok");
    const hostWin = hostWith(port, tauri.internals);
    // Phone A claims early host callback ids (including 3) so phone B cannot address them.
    const seenA = [];
    const A = phone(port).__TAURI_INTERNALS__;
    for (let i = 0; i < 4; i++) {
      await A.invoke("peers_watch", { onEvent: "__CHANNEL__:" + A.transformCallback((m) => seenA.push(m)) });
    }
    expect(tauri.callbacks.has(3)).toBe(true);
    const phoneACbs = new Set(tauri.calls.map(([, a]) => Number(a.onEvent.slice(12))));
    expect(phoneACbs.has(3)).toBe(true);

    const seenB = [];
    const B = phone(port).__TAURI_INTERNALS__;
    // Register callbacks 1, 2, 3 on phone B so callback id 3 on phone B belongs to B.
    const b1 = B.transformCallback((m) => seenB.push(["b1", m]));
    const b2 = B.transformCallback((m) => seenB.push(["b2", m]));
    const b3 = B.transformCallback((m) => seenB.push(["b3", m]));
    expect(b3).toBe(3);

    await B.invoke("plugin:menu|new", {
      handler: "__CHANNEL__:" + b1,
      items: [{ id: "i1", handler: "__CHANNEL__:+3", nested: { ch: "__CHANNEL__:" + b2 } }],
    });
    const sent = rustArgs(tauri, "plugin:menu|new");
    expect(sent.handler).toMatch(/^__CHANNEL__:(\d+)$/);
    expect(sent.items[0].handler).toMatch(/^__CHANNEL__:(\d+)$/);
    expect(sent.items[0].nested.ch).toMatch(/^__CHANNEL__:(\d+)$/);
    const ids = [sent.handler, sent.items[0].handler, sent.items[0].nested.ch].map((v) => Number(v.slice(12)));
    const hostEntries = [...hostWin.__OMHER_RELAY_HOST__.phones.values()];
    const phoneBTable = new Set(hostEntries[1].cbs.values());
    for (const id of ids) {
      expect(phoneBTable.has(id)).toBe(true);
      expect(phoneACbs.has(id)).toBe(false);
    }
    tauri.callbacks.get(ids[1])({ index: 0, message: "from-plus-three" });
    expect(await until(() => seenB.length === 1)).toBe(true);
    expect(seenB[0]).toEqual(["b3", { index: 0, message: "from-plus-three" }]);
    expect(seenA).toEqual([]);
  });

  it("allows remote_attach with a null channel slot when a reconnecting phone dropped one channel", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "session_start" ? 21 : null));
    const hostWin = hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const exits = [];
    const dataCb = T.transformCallback(() => {});
    const exitCb = T.transformCallback((m) => exits.push(m));
    await T.invoke("session_start", { agent: "claude", cwd: "/w", onData: "__CHANNEL__:" + dataCb, onExit: "__CHANNEL__:" + exitCb });
    const boot = [...hostWin.__OMHER_RELAY_HOST__.terms.values()][0];
    expect(boot.id).toBe(21);
    const [listed] = await T.invoke("remote_sessions", {});

    // Direct remote_attach call carrying null in onExit succeeds while terminal is active.
    const B = phone(port).__TAURI_INTERNALS__;
    const bData = [];
    const attached = await B.invoke("remote_attach", {
      link: listed.link,
      onData: "__CHANNEL__:" + B.transformCallback((m) => bData.push(m)),
      onExit: null,
    });
    expect(attached.id).toBe(21);
    rustChannel(tauri, "session_start", "onData")(bytes(3, 7));
    expect(await until(() => bData.length === 1)).toBe(true);
    expect([...new Uint8Array(bData[0].message)]).toEqual([7, 7, 7]);

    // Unregister dataCb so phone.js rejoin() sends onData: null in remote_attach.
    T.unregisterCallback(dataCb);
    const exitOnly = () => [...boot.subs].find((s) => s.data === null && s.exit === exitCb);
    expect(await until(() => Boolean(exitOnly()))).toBe(true);
    const previous = exitOnly();
    win.__drop();
    expect(await until(() => !boot.subs.has(previous) && Boolean(exitOnly()))).toBe(true);
    rustChannel(tauri, "session_start", "onExit")({ message: 0, index: 0 });
    expect(await until(() => exits.length === 1)).toBe(true);
    expect(exits[0]).toEqual({ message: 0, index: 0 });
  });

  it("pins Rust command Channel parameter names to host.js CHANNEL_ARGS with zero JavaScriptChannelId or command rename options", () => {
    const walkRs = (dir) => {
      const out = [];
      for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = new URL(ent.name + (ent.isDirectory() ? "/" : ""), dir);
        if (ent.isDirectory()) out.push(...walkRs(full));
        else if (ent.isFile() && ent.name.endsWith(".rs")) out.push(full);
      }
      return out;
    };
    const stripRust = (src) => {
      let out = "", i = 0;
      while (i < src.length) {
        if (src[i] === "/" && src[i + 1] === "/") {
          while (i < src.length && src[i] !== "\n") { out += " "; i++; }
        } else if (src[i] === "/" && src[i + 1] === "*") {
          let depth = 1;
          out += "  ";
          i += 2;
          while (i < src.length && depth > 0) {
            if (src[i] === "/" && src[i + 1] === "*") { depth++; out += "  "; i += 2; }
            else if (src[i] === "*" && src[i + 1] === "/") { depth--; out += "  "; i += 2; }
            else { out += src[i] === "\n" ? "\n" : " "; i++; }
          }
        } else if (src[i] === "'") {
          const ch = /^'(?:\\.|[^'\\\n])'/.exec(src.slice(i));
          if (ch) { out += " ".repeat(ch[0].length); i += ch[0].length; continue; }
          out += src[i++];
        } else if (src[i] === "r" && (src[i + 1] === '"' || src[i + 1] === "#")) {
          let hashes = 0, j = i + 1;
          while (src[j] === "#") { hashes++; j++; }
          if (src[j] === '"') {
            const close = '"' + "#".repeat(hashes);
            const end = src.indexOf(close, j + 1);
            const stop = end === -1 ? src.length : end + close.length;
            for (let k = i; k < stop; k++) out += src[k] === "\n" ? "\n" : " ";
            i = stop;
            continue;
          }
          out += src[i++];
        } else if (src[i] === '"') {
          out += " ";
          i++;
          while (i < src.length && src[i] !== '"') {
            if (src[i] === "\\") { out += "  "; i += 2; continue; }
            out += src[i] === "\n" ? "\n" : " ";
            i++;
          }
          if (i < src.length) { out += " "; i++; }
        } else {
          out += src[i++];
        }
      }
      return out;
    };

    const channelParams = new Set();
    const renames = [];
    const jsChannelIds = [];
    let commands = 0;
    for (const file of walkRs(new URL("../src-tauri/src/", import.meta.url))) {
      const raw = fs.readFileSync(file, "utf8");
      if (/\bJavaScriptChannelId\b/.test(raw)) jsChannelIds.push(file.pathname);
      const clean = stripRust(raw);
      const attrRe = /#\[\s*(?:tauri::)?command\b([^\]]*)\]/g;
      let m;
      while ((m = attrRe.exec(clean)) !== null) {
        commands++;
        if (/\brename(?:_all)?\b/.test(m[1])) renames.push(`${file.pathname}:${m[1].trim()}`);
        let pos = m.index + m[0].length;
        while (pos < clean.length) {
          while (pos < clean.length && /\s/.test(clean[pos])) pos++;
          if (clean.startsWith("#[", pos)) {
            let d = 1;
            pos += 2;
            while (pos < clean.length && d > 0) {
              if (clean[pos] === "[") d++;
              else if (clean[pos] === "]") d--;
              pos++;
            }
            continue;
          }
          break;
        }
        const fnMatch = /^(?:pub(?:\s*\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z0-9_]+)\s*(?:<[^>]*>)?\s*\(/.exec(clean.slice(pos));
        expect(fnMatch, `unparsed #[tauri::command] in ${file.pathname}`).not.toBeNull();
        let p = pos + fnMatch[0].length, depth = 1;
        const start = p;
        while (p < clean.length && depth > 0) {
          if (clean[p] === "(") depth++;
          else if (clean[p] === ")") depth--;
          p++;
        }
        const paramStr = clean.slice(start, p - 1);
        const params = [];
        let cur = "", angle = 0, paren = 0, brack = 0;
        for (const ch of paramStr) {
          if (ch === "<") angle++;
          else if (ch === ">") angle = Math.max(0, angle - 1);
          else if (ch === "(") paren++;
          else if (ch === ")") paren = Math.max(0, paren - 1);
          else if (ch === "[") brack++;
          else if (ch === "]") brack = Math.max(0, brack - 1);
          else if (ch === "," && angle === 0 && paren === 0 && brack === 0) {
            if (cur.trim()) params.push(cur.trim());
            cur = "";
            continue;
          }
          cur += ch;
        }
        if (cur.trim()) params.push(cur.trim());
        for (const param of params) {
          if (/\brename(?:_all)?\b/.test(param)) renames.push(`${file.pathname}:${fnMatch[1]}:${param}`);
          const stripped = param.replace(/^(?:#\[[^\]]*\]\s*)+/, "");
          const colon = stripped.search(/(?<!:):(?!:)/);
          if (colon === -1) continue;
          const pat = stripped.slice(0, colon).trim().replace(/^mut\s+/, "");
          const ty = stripped.slice(colon + 1).trim();
          if (/\bChannel\b/.test(ty)) {
            const camel = pat.replace(/^_+/, "").replace(/_+([a-zA-Z0-9])/g, (_, c) => c.toUpperCase());
            channelParams.add(camel);
          }
        }
      }
    }

    const hostSrc = read("host.js");
    const hostSlotsMatch = /const CHANNEL_ARGS = \[([^\]]+)\];/.exec(hostSrc);
    expect(hostSlotsMatch).not.toBeNull();
    const hostSlots = [...hostSlotsMatch[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]);
    expect(hostSlots).toEqual(["onEvent", "onData", "onExit"]);
    expect(commands).toBeGreaterThan(100);
    expect(jsChannelIds).toEqual([]);
    expect(renames).toEqual([]);
    expect([...channelParams].sort()).toEqual([...hostSlots].sort());
  });

  it("shows a first prompt only after its start reply, then rejoins from the first byte it missed", async () => {
    const { port } = await relayAt();
    let accept;
    const tauri = fakeTauri(cmd => cmd === "session_start" ? new Promise(resolve => { accept = resolve; }) : null);
    hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const seen = [];
    const sequence = [];
    const data = T.transformCallback(m => {
      seen.push([m.index, m.message.byteLength, new Uint8Array(m.message)[0]]);
      sequence.push("data");
    });
    const starting = T.invoke("session_start", {
      agent: "claude", cwd: "/w",
      onData: "__CHANNEL__:" + data, onExit: "__CHANNEL__:" + T.transformCallback(() => {}),
    }).then(id => { sequence.push("started"); return id; });
    expect(await until(() => !!accept)).toBe(true);
    const out = rustChannel(tauri, "session_start", "onData");
    out(bytes(180 * 1024, 65));
    out(bytes(180 * 1024, 66));
    // The host can answer more calls while the program is returning its id.
    expect(await T.invoke("remote_sessions", {})).toEqual([]);
    const before = [...sequence];
    accept(43);
    expect(await starting).toBe(43);
    expect(await until(() => seen.length === 2)).toBe(true);
    expect(before).toEqual([]);
    expect(sequence).toEqual(["started", "data", "data"]);
    expect(seen).toEqual([[0, 180 * 1024, 65], [1, 180 * 1024, 66]]);
    expect(tauri.calls.filter(([c]) => c === "session_ack").map(([, a]) => a)).toEqual([{ id: 43, bytes: 360 * 1024 }]);
    win.__drop();
    out(bytes(3, 67));
    expect(await until(() => seen.length === 3)).toBe(true);
    expect(seen[2]).toEqual([2, 3, 67]);
    await T.invoke("session_resize", { id: 43, localChannel: data, rows: 34, cols: 50 });
    expect(rustArgs(tauri, "session_resize")).toMatchObject({ id: 43, rows: 34, cols: 50 });
    expect(tauri.calls.filter(([c]) => c === "session_start")).toHaveLength(1);
  });

  for (const action of ["start", "attach", "disconnect"]) {
    it(`keeps a second terminal's ${action} in order behind unacknowledged output`, async () => {
      const { port } = await relayAt(0, { outputHighBytes: 16, outputLowBytes: 4 });
      const tauri = fakeTauri(cmd => cmd === "session_start" ? 11 : cmd === "shell_start" ? { id: 12, cwd: "/w" } : null);
      hostWith(port, tauri.internals);
      const channels = api => ({
        onData: "__CHANNEL__:" + api.transformCallback(() => {}),
        onExit: "__CHANNEL__:" + api.transformCallback(() => {}),
      });
      const link = "bcde2345wx";
      if (action === "attach") {
        const owner = phone(port).__TAURI_INTERNALS__;
        await owner.invoke("shell_start", { link, cwd: "/w", ...channels(owner) });
      }
      let release, drop;
      class SlowPhone extends WebSocket {
        constructor(url) {
          super(url);
          drop = () => this.close();
          cleanup.push(drop);
        }
        send(frame) {
          if (!release && JSON.parse(frame).t === "pty-ack") release = () => super.send(frame);
          else super.send(frame);
        }
      }
      const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, "https://omher.example/", { WebSocket: SlowPhone });
      const api = win.__TAURI_INTERNALS__;
      await api.invoke("session_start", { agent: "claude", cwd: "/w", ...channels(api) });
      rustChannel(tauri, "session_start", "onData")(bytes(16, 65));
      expect(await until(() => !!release)).toBe(true);
      const second = action === "attach" ? api.invoke("remote_attach", { link, ...channels(api) })
        : api.invoke("shell_start", { cwd: "/w", panel: "panel1", ...channels(api) });
      let settled = false;
      second.then(() => { settled = true; }, () => { settled = true; });
      // An unrelated round trip still completes while this terminal waits for its channels.
      await api.invoke("remote_sessions", {});
      expect(tauri.calls.filter(([cmd]) => cmd === "shell_start")).toHaveLength(1);
      const early = settled;
      if (action === "disconnect") {
        win.__stop();
        drop();
        await expect(second).rejects.toMatchObject({ code: "start_unconfirmed", sent: true });
        return;
      }
      release();
      const { id } = await second;
      await api.invoke("session_write", { id, data: "first" });
      await api.invoke("session_resize", { id, cols: 40, rows: 31 });
      await api.invoke("session_close", { id });
      expect(early).toBe(false);
      expect(tauri.calls.filter(([cmd]) => ["session_write", "session_resize", "session_close"].includes(cmd))).toEqual([
        ["session_write", { id: 12, data: "first" }],
        ["session_resize", { id: 12, cols: 40, rows: 31 }],
        ["session_close", { id: 12 }],
      ]);
    });
  }

  it("accepts the first ordinary write and resize as soon as a live start resolves, including early output", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(cmd => {
      if (cmd !== "shell_start") return null;
      rustChannel(tauri, cmd, "onData")(bytes(3, 65));
      return { id: 17, cwd: "/w" };
    });
    hostWith(port, tauri.internals);
    const api = phone(port).__TAURI_INTERNALS__;
    const order = [];
    const { id } = await api.invoke("shell_start", {
      cwd: "/w", link: "e2ereloada", cols: 80, rows: 24,
      onData: "__CHANNEL__:" + api.transformCallback(m => order.push(m.message.byteLength)),
      onExit: "__CHANNEL__:" + api.transformCallback(() => {}),
    });
    order.push("started");
    await Promise.all([
      api.invoke("session_resize", { id, cols: 38, rows: 22 }),
      api.invoke("session_write", { id, data: "first" }),
    ]);
    expect(order).toEqual(["started", 3]);
    expect(tauri.calls.filter(([cmd]) => cmd === "session_write")).toEqual([["session_write", { id, data: "first" }]]);
    expect(rustArgs(tauri, "session_resize")).toMatchObject({ id, cols: 38, rows: 22 });

    const list = await api.invoke("remote_sessions", {});
    const b = phone(port, { __OMHER_REMOTE_SESSIONS__: list }).__TAURI_INTERNALS__;
    const seen = [];
    const attached = await b.invoke("kept_attach", {
      link: list[0].link,
      onData: "__CHANNEL__:" + b.transformCallback(m => seen.push(m.message.byteLength)),
      onExit: "__CHANNEL__:" + b.transformCallback(() => {}),
    });
    expect(attached.id).toBe(id);
    await b.invoke("session_write", { id, data: "second" });
    expect(seen).toEqual([3]);
    expect(tauri.calls.filter(([cmd]) => cmd === "session_write").map(([, args]) => args.data)).toEqual(["first", "second"]);
  });

  it("holds early output and exit in order even for a program that ends before its id arrives", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(cmd => {
      if (cmd !== "session_start") return null;
      const out = rustChannel(tauri, cmd, "onData");
      const end = rustChannel(tauri, cmd, "onExit");
      out(bytes(5, 65));
      out({ end: true, index: 1 });
      end({ message: 42, index: 0 });
      end({ end: true, index: 1 });
      return 13;
    });
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const order = [];
    const data = T.transformCallback(m => order.push(["data", m.index, m.end || m.message.byteLength]));
    const exit = T.transformCallback(m => order.push(["exit", m.index, m.end || m.message]));
    const id = await T.invoke("session_start", {
      agent: "claude", cwd: "/w", onData: "__CHANNEL__:" + data, onExit: "__CHANNEL__:" + exit,
    });
    order.push(["started", id]);
    expect(await until(() => order.length === 5)).toBe(true);
    expect(order).toEqual([["started", 13], ["data", 0, 5], ["data", 1, true], ["exit", 0, 42], ["exit", 1, true]]);
    expect(await T.invoke("remote_sessions", {})).toEqual([]);
  });

  it("reports an unconfirmed start without relaunching it or retaining abandoned callbacks", async () => {
    const { port } = await relayAt();
    let accept;
    const tauri = fakeTauri(cmd => cmd === "session_start" ? new Promise(resolve => { accept = resolve; }) : null);
    const host = hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const seen = [];
    const ch = () => "__CHANNEL__:" + T.transformCallback(m => seen.push(m));
    const reply = T.invoke("session_start", { agent: "claude", cwd: "/w", onData: ch(), onExit: ch() }).catch(e => e);
    expect(await until(() => !!accept)).toBe(true);
    win.__drop();
    const result = await reply;
    rustChannel(tauri, "session_start", "onData")(bytes(3, 65));
    accept(73);
    const terms = host.__OMHER_RELAY_HOST__.terms;
    // The host learns that the viewer left on a separate socket.
    expect(await until(() => terms.get(73)?.subs.size === 0)).toBe(true);
    expect(result).toMatchObject({ code: "start_unconfirmed", sent: true });
    expect(seen).toEqual([]);
    const check = phone(port).__TAURI_INTERNALS__;
    expect(await check.invoke("remote_sessions", {})).toMatchObject([{ id: 73, agent: "claude" }]);
    expect(tauri.calls.filter(([c]) => c === "session_start")).toHaveLength(1);
  });

  it("lets every phone watch a server terminal: the same output to each, the kept output first to a late one, and the end to all", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "session_start" ? 4 : null));
    hostWith(port, tauri.internals);
    const A = phone(port).__TAURI_INTERNALS__;
    const seenA = [];
    const exitsA = [];
    await A.invoke("session_start", { agent: "claude", cwd: "/w", sessionId: CONV, cols: 100, rows: 30, onData: "__CHANNEL__:" + A.transformCallback((m) => seenA.push(m)), onExit: "__CHANNEL__:" + A.transformCallback((m) => exitsA.push(m)) });
    const out = rustChannel(tauri, "session_start", "onData");
    // more than the 256 KiB kept: a late phone gets the newest bytes, not the oldest
    out(bytes(200 * 1024, 1));
    out(bytes(100 * 1024, 2));
    out(bytes(3, 3));

    const [term] = await A.invoke("remote_sessions", {});
    expect(term).toMatchObject({ id: 4, agent: "claude", cwd: "/w", conv: CONV, cols: 100, rows: 30, listed: true });
    expect(term.link).toMatch(/^[a-z2-7]{10}$/);
    await A.invoke("session_resize", { id: 4, cols: 60, rows: 20 });

    // B joins as the page joins a kept row, after a page load that listed the terminal
    const B = phone(port, { __OMHER_REMOTE_SESSIONS__: [term] }).__TAURI_INTERNALS__;
    const seenB = [];
    const exitsB = [];
    const attached = await B.invoke("kept_attach", { link: term.link, remote: false, onData: "__CHANNEL__:" + B.transformCallback((m) => seenB.push(m)), onExit: "__CHANNEL__:" + B.transformCallback((m) => exitsB.push(m)) });
    expect(attached).toMatchObject({ id: 4, cols: 60, rows: 20 });
    expect(tauri.calls.map(([c]) => c)).not.toContain("kept_attach");
    expect(await until(() => seenB.length === 1)).toBe(true);
    const replay = new Uint8Array(seenB[0].message);
    expect(seenB[0].index).toBe(0);
    expect(replay.length).toBe(100 * 1024 + 3);
    expect([replay[0], replay.at(-1)]).toEqual([2, 3]);

    out(bytes(5, 9));
    expect(await until(() => seenA.length === 4 && seenB.length === 2)).toBe(true);
    expect([...new Uint8Array(seenA[3].message)]).toEqual([9, 9, 9, 9, 9]);
    expect([...new Uint8Array(seenB[1].message)]).toEqual([9, 9, 9, 9, 9]);
    expect(seenA.map((m) => m.index)).toEqual([0, 1, 2, 3]); // each phone's channel counts from 0 in order
    expect(seenB.map((m) => m.index)).toEqual([0, 1]);

    rustChannel(tauri, "session_start", "onExit")({ message: 0, index: 0 });
    out({ end: true, index: 4 });
    expect(await until(() => exitsA.length === 1 && exitsB.length === 1 && seenB.length === 3)).toBe(true);
    expect([exitsA[0], exitsB[0]]).toEqual([{ message: 0, index: 0 }, { message: 0, index: 0 }]);
    expect(seenB[2]).toEqual({ end: true, index: 2 });
    expect(await A.invoke("remote_sessions", {})).toEqual([]);
    await expect(B.invoke("kept_attach", { link: term.link, onData: "__CHANNEL__:1", onExit: "__CHANNEL__:2" })).rejects.toBe("no terminal was kept for that row");
  });

  it("lists TERMINALS rows only, with their own link, and stops sending to a phone that left", async () => {
    const { port } = await relayAt();
    let next = 1;
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: next++, cwd: "/home/u" } : null));
    const hostWin = hostWith(port, tauri.internals);
    const win = phone(port);
    const T = win.__TAURI_INTERNALS__;
    const ch = () => "__CHANNEL__:" + T.transformCallback(() => {});
    await T.invoke("shell_start", { cwd: null, shellId: "zsh", link: "abcd2345wx", onData: ch(), onExit: ch() });
    await T.invoke("shell_start", { cwd: null, panel: "panel1", onData: ch(), onExit: ch() }); // a bottom-panel pane
    const list = await T.invoke("remote_sessions", {});
    expect(list.map((t) => [t.id, t.agent, t.cwd, t.link, t.shell])).toEqual([[1, "shell", "/home/u", "abcd2345wx", "zsh"]]);

    const watcher = phone(port, { __OMHER_REMOTE_SESSIONS__: list });
    const W = watcher.__TAURI_INTERNALS__;
    await W.invoke("kept_attach", { link: "abcd2345wx", onData: "__CHANNEL__:" + W.transformCallback(() => {}), onExit: "__CHANNEL__:" + W.transformCallback(() => {}) });
    const watchers = () => hostWin.__OMHER_RELAY_HOST__.terms.get(1).subs.size;
    expect(watchers()).toBe(2);
    await stopPhone(watcher);
    await stopPhone(win);
    expect(watchers()).toBe(0);
    rustChannel(tauri, "shell_start", "onData")(bytes(7));
    expect(tauri.calls.filter(([c]) => c === "session_ack").map(([, a]) => a)).toEqual([{ id: 1, bytes: 7 }]);
  });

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

  it("releases a listener that Rust answered after its phone left, and sends no reply", async () => {
    const { port } = await relayAt();
    let release;
    const gate = new Promise((r) => (release = r));
    const tauri = fakeTauri(async (cmd) => (cmd === "plugin:event|listen" ? (await gate, 777) : null));
    hostWith(port, tauri.internals);
    await sleep(300);
    const ph = new WebSocket(relayUrl(port, PHONE) + "&role=phone");
    ph.inbox = [];
    ph.onmessage = (e) => ph.inbox.push(JSON.parse(e.data));
    await new Promise((r) => (ph.onopen = r));
    await until(() => ph.inbox.some((m) => m.t === "host" && m.up));
    const gen = ph.inbox.find((m) => m.t === "host").gen;
    ph.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "plugin:event|listen", args: { event: "late", target: { kind: "Any" }, handler: 5 } }));
    await until(() => tauri.calls.some(([c]) => c === "plugin:event|listen"));
    ph.close();
    await sleep(200);
    release();
    expect(await until(() => tauri.calls.some(([c]) => c === "plugin:event|unlisten"))).toBe(true);
    expect(tauri.calls.filter(([c]) => c === "plugin:event|unlisten").map(([, a]) => a)).toEqual([{ event: "late", eventId: 777 }]);
  });

  it.each(["success", "error"])("does not hand a reply that outlived a relay restart to the new phone with the same number (%s)", async (outcome) => {
    const joined = [];
    const opts = { log: (event, id) => { if (event === "phone up") joined.push(id); } };
    const relay = await relayAt(0, opts);
    const port = relay.port;
    let release;
    const gate = new Promise((r) => (release = r));
    const tauri = fakeTauri(async (cmd) => {
      if (cmd !== "slow") return "fresh";
      await gate;
      if (outcome === "error") throw new Error("old error");
      return "old reply";
    });
    hostWith(port, tauri.internals);
    const first = phone(port);
    first.__TAURI_INTERNALS__.invoke("slow", {}).catch(() => {});
    expect(await until(() => tauri.calls.some(([c]) => c === "slow"))).toBe(true);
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
    ph.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "fresh", args: {} })); // the same request id as the old one
    expect(await until(() => tauri.calls.some(([c]) => c === "fresh"))).toBe(true);
    expect(joined).toEqual([1, 1]);
    release();
    // A round trip through the same ordered socket bounds delivery of the released reply.
    ph.send(JSON.stringify({ t: "inv", id: 2, gen, cmd: "barrier", args: {} }));
    expect(await until(() => ph.inbox.some((m) => m.t === "res" && m.id === 2))).toBe(true);
    expect(ph.inbox.filter((m) => m.t === "res").map((m) => [m.id, m.ok])).toEqual([[1, "fresh"], [2, "fresh"]]);
    ph.close();
  });

  it.each(["phone disconnect", "relay restart"])("rejoins owned and attached terminals after %s with no byte twice and indexes in order", async (outage) => {
    const relay = await relayAt();
    const { port } = relay;
    let acknowledge;
    const late = new Promise((resolve) => { acknowledge = resolve; });
    const tauri = fakeTauri((cmd, args) => {
      if (cmd === "session_write" && args.data === "before") return late;
      return cmd === "session_start" ? 4 : cmd === "shell_start" ? { id: 9, cwd: "/w" } : null;
    });
    const { terms } = hostWith(port, tauri.internals).__OMHER_RELAY_HOST__;
    const B = phone(port).__TAURI_INTERNALS__;
    const ch = (T, fn = () => {}) => "__CHANNEL__:" + T.transformCallback(fn);
    await B.invoke("session_start", { agent: "claude", cwd: "/w", onData: ch(B), onExit: ch(B) });
    const agent = rustChannel(tauri, "session_start", "onData");
    agent(bytes(3, 1));
    const list = await B.invoke("remote_sessions", {});

    const warnings = [];
    const win = run(PHONE_JS, {
      __OMHER_RELAY__: relayUrl(port, PHONE),
      __OMHER_REMOTE_SESSIONS__: list,
      dispatchEvent: (e) => { if (e.type === "omher-input-unknown") warnings.push(e.detail); },
    }, undefined, { CustomEvent });
    const A = win.__TAURI_INTERNALS__;
    const seen = { agent: [], shell: [] };
    await A.invoke("kept_attach", { link: list[0].link, onData: ch(A, (m) => seen.agent.push(m)), onExit: ch(A) });
    const channel = A.transformCallback((m) => seen.shell.push(m));
    await A.invoke("shell_start", { cwd: "/w", link: "abcd2345wx", onData: "__CHANNEL__:" + channel, onExit: ch(A) });
    const shell = rustChannel(tauri, "shell_start", "onData");
    agent(bytes(2, 2));
    shell(bytes(4, 5));
    expect(await until(() => seen.agent.length === 2 && seen.shell.length === 1)).toBe(true);

    // Rust received this input, but its acknowledgement will miss the connection.
    const pending = Promise.allSettled([A.invoke("session_write", { id: 9, localChannel: channel, data: "before" })]);
    expect(await until(() => tauri.calls.some(([cmd]) => cmd === "session_write"))).toBe(true);
    if (outage === "relay restart") await relay.stop();
    else win.__drop();
    expect((await pending)[0].status).toBe("rejected");
    expect(await until(() => terms.get(9)?.subs.size === 0)).toBe(true);
    agent(bytes(2, 3)); // while it is away
    shell(bytes(1, 6));
    if (outage === "relay restart") await relayAt(port);
    expect(await until(() => seen.agent.length === 3 && seen.shell.length === 2, 5000)).toBe(true);
    acknowledge(null);
    agent(bytes(1, 4));
    shell(bytes(2, 7));
    expect(await until(() => seen.agent.length === 4 && seen.shell.length === 3)).toBe(true);
    // The write reply also gives preceding output a round trip before we count it.
    await A.invoke("session_write", { id: 9, data: "x" });
    const flat = (ms) => ms.flatMap((m) => [...new Uint8Array(m.message)]);
    expect(seen.agent.map((m) => m.index)).toEqual([0, 1, 2, 3]);
    expect(flat(seen.agent)).toEqual([1, 1, 1, 2, 2, 3, 3, 4]);
    expect(seen.shell.map((m) => m.index)).toEqual([0, 1, 2]);
    expect(flat(seen.shell)).toEqual([5, 5, 5, 5, 6, 7, 7]);
    expect(warnings).toEqual([{ id: 9, channel }]);
    expect(tauri.calls.filter(([c]) => c === "session_write").map(([, args]) => args))
      .toEqual([{ id: 9, data: "before" }, { id: 9, data: "x" }]);
    expect(tauri.calls.filter(([c]) => c === "shell_start" || c === "session_start").map(([c]) => c))
      .toEqual(["session_start", "shell_start"]);
  }, 10000);

  it("gives a phone that came back what the ring still holds when it dropped the bytes the phone reached", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: 2, cwd: "/w" } : null));
    const { terms } = hostWith(port, tauri.internals).__OMHER_RELAY_HOST__;
    const win = phone(port);
    const A = win.__TAURI_INTERNALS__;
    const seen = [];
    await A.invoke("shell_start", { cwd: "/w", link: "abcd2345wx", onData: "__CHANNEL__:" + A.transformCallback((m) => seen.push(m)), onExit: "__CHANNEL__:" + A.transformCallback(() => {}) });
    const out = rustChannel(tauri, "shell_start", "onData");
    out(bytes(10, 1));
    expect(await until(() => seen.length === 1)).toBe(true);
    win.__drop();
    expect(await until(() => terms.get(2)?.subs.size === 0)).toBe(true);
    for (const fill of [2, 3, 4]) out(bytes(100 * 1024, fill)); // the ring keeps the newest 256 KiB: 3 and 4
    expect(await until(() => seen.length === 2, 4000)).toBe(true);
    const replay = new Uint8Array(seen[1].message);
    expect(seen[1].index).toBe(1);
    expect(replay.length).toBe(200 * 1024);
    expect([replay[0], replay.at(-1)]).toEqual([3, 4]);
  }, 10000);

  it("gives a phone that came back the end of a terminal that ended while it was away, its last output and exit code included", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "session_start" ? 6 : null));
    const { terms } = hostWith(port, tauri.internals).__OMHER_RELAY_HOST__;
    const win = phone(port);
    const A = win.__TAURI_INTERNALS__;
    const data = [];
    const exits = [];
    await A.invoke("session_start", { agent: "claude", cwd: "/w", onData: "__CHANNEL__:" + A.transformCallback((m) => data.push(m)), onExit: "__CHANNEL__:" + A.transformCallback((m) => exits.push(m)) });
    const out = rustChannel(tauri, "session_start", "onData");
    out(bytes(2, 1));
    expect(await until(() => data.length === 1)).toBe(true);
    win.__drop();
    expect(await until(() => terms.get(6)?.subs.size === 0)).toBe(true);
    out(bytes(3, 2));
    rustChannel(tauri, "session_start", "onExit")({ message: 0, index: 0 });
    rustChannel(tauri, "session_start", "onExit")({ end: true, index: 1 });
    out({ end: true, index: 2 });
    expect(await until(() => data.length === 3 && exits.length === 2, 4000)).toBe(true);
    expect(data.slice(1).map((m) => (m.end ? "end" : [...new Uint8Array(m.message)]))).toEqual([[2, 2, 2], "end"]);
    expect(data.map((m) => m.index)).toEqual([0, 1, 2]);
    expect(exits).toEqual([{ message: 0, index: 0 }, { end: true, index: 1 }]);
  }, 10000);

  it("ends a terminal on a phone that came back to a host without it, with no exit code", async () => {
    const { port } = await relayAt();
    let next = 1;
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: next++, cwd: "/w" } : null));
    const hostWin = hostWith(port, tauri.internals);
    const win = phone(port);
    const A = win.__TAURI_INTERNALS__;
    const data = [];
    const exits = [];
    await A.invoke("shell_start", { cwd: "/w", onData: "__CHANNEL__:" + A.transformCallback((m) => data.push(m)), onExit: "__CHANNEL__:" + A.transformCallback((m) => exits.push(m)) });
    win.__drop();
    const terms = hostWin.__OMHER_RELAY_HOST__.terms;
    expect(await until(() => terms.get(1)?.subs.size === 0)).toBe(true);
    // It ends, and eight newer terminals end after it: the host keeps only the newest eight that ended.
    const B = phone(port).__TAURI_INTERNALS__;
    for (let i = 0; i < 8; i++) await B.invoke("shell_start", { cwd: "/w", onData: "__CHANNEL__:" + B.transformCallback(() => {}), onExit: "__CHANNEL__:" + B.transformCallback(() => {}) });
    for (const [, args] of tauri.calls.filter(([c]) => c === "shell_start")) {
      tauri.callbacks.get(Number(args.onExit.slice(12)))({ message: 0, index: 0 });
      tauri.callbacks.get(Number(args.onData.slice(12)))({ end: true, index: 0 });
    }
    expect([...terms.keys()].sort((x, y) => x - y)).toEqual([2, 3, 4, 5, 6, 7, 8, 9]);
    expect(await until(() => data.length === 1 && exits.length === 2, 4000)).toBe(true);
    expect(data).toEqual([{ end: true, index: 0 }]);
    expect(exits).toEqual([{ message: null, index: 0 }, { end: true, index: 1 }]);
  }, 10000);

  it("refreshes conversation ids on *_conversation calls and remote_sessions without overwriting shell rows", async () => {
    const { port } = await relayAt();
    const CONV2 = "22222222-2222-4222-8222-222222222222";
    const CONV3 = "33333333-3333-4333-8333-333333333333";
    const CODEX1 = "44444444-4444-4444-8444-444444444444";
    let claudeConv = CONV2;
    let failCodex = false;
    const tauri = fakeTauri((cmd, args) => {
      if (cmd === "session_start") return args.agent === "claude" ? 10 : 11;
      if (cmd === "shell_start") return { id: 12, cwd: "/w" };
      if (cmd === "claude_conversation") return args.id === 10 || args.id === 12 ? claudeConv : null;
      if (cmd === "codex_conversation") {
        if (failCodex) throw new Error("lookup failed");
        return args.id === 11 ? CODEX1 : null;
      }
      return null;
    });
    const hostWin = hostWith(port, tauri.internals);
    const A = phone(port).__TAURI_INTERNALS__;
    await A.invoke("session_start", { agent: "claude", cwd: "/w", link: "claudelink", sessionId: CONV, onData: "__CHANNEL__:" + A.transformCallback(() => {}), onExit: "__CHANNEL__:" + A.transformCallback(() => {}) });
    await A.invoke("session_start", { agent: "codex", cwd: "/w", link: "codexlink2", sessionId: CODEX1, onData: "__CHANNEL__:" + A.transformCallback(() => {}), onExit: "__CHANNEL__:" + A.transformCallback(() => {}) });
    await A.invoke("shell_start", { cwd: "/w", link: "shelllink2", onData: "__CHANNEL__:" + A.transformCallback(() => {}), onExit: "__CHANNEL__:" + A.transformCallback(() => {}) });

    // A phone polling claude_conversation updates the claude row, but never a shell row.
    expect(await A.invoke("claude_conversation", { id: 10 })).toBe(CONV2);
    expect(await A.invoke("claude_conversation", { id: 12 })).toBe(CONV2);
    expect(hostWin.__OMHER_RELAY_HOST__.terms.get(10).info.conv).toBe(CONV2);
    expect(hostWin.__OMHER_RELAY_HOST__.terms.get(12).info.conv).toBeUndefined();

    // remote_sessions queries active agent terminals and keeps existing conv when a lookup fails.
    claudeConv = CONV3;
    failCodex = true;
    const listed = await A.invoke("remote_sessions", {});
    const byId = Object.fromEntries(listed.map((t) => [t.id, t]));
    expect(byId[10].conv).toBe(CONV3);
    expect(byId[11].conv).toBe(CODEX1);
    expect(byId[12].conv).toBeUndefined();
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
const PHONE_LOCAL = vm.runInNewContext(`${WIRE}\nOmherWire.PHONE_LOCAL`, {});

describe("commands a phone may not run on the server (RS-1)", () => {
  it("host.js refuses each one from a phone, and one that is not a string, but runs the web server's own", async () => {
    const r = await bareRelay();
    const tauri = fakeTauri((cmd) => (cmd === "bridge_url" ? "ws://127.0.0.1:9/?token=b" : "ran"));
    hostWith(r.port, tauri.internals);
    expect(await until(r.joined)).toBe(true);
    const asked = [...PHONE_LOCAL, ["bridge_url"], 7];
    asked.forEach((cmd, i) => r.send({ t: "inv", p: 1, id: 100 + i, cmd, args: {} }));
    r.send({ t: "inv", p: 1, id: 1, cmd: "echo", args: {} });
    r.send({ t: "inv", p: 0, id: 2, cmd: "bridge_url", args: {} });
    expect(await until(() => r.got.filter((m) => m.t === "res").length === asked.length + 2)).toBe(true);
    const res = (id) => r.got.find((m) => m.t === "res" && m.id === id);
    expect(res(100).err).toBe("bridge_url is not available from a phone");
    for (let i = 0; i < asked.length; i++) expect(res(100 + i).err, String(asked[i])).toMatch(/is not available from a phone$/);
    expect(res(1).ok).toBe("ran");
    expect(res(2).ok).toBe("ws://127.0.0.1:9/?token=b");
    expect(tauri.calls.map(([c]) => c)).toEqual(["echo", "bridge_url"]);
  });

  it("phone.js answers every command of wire.js's table itself, and its LOCAL is that table", async () => {
    const phoneSrc = PHONE_JS.replace(/\r\n/g, "\n");
    const local = phoneSrc.slice(phoneSrc.indexOf("const LOCAL = {"), phoneSrc.indexOf("\n  };\n", phoneSrc.indexOf("const LOCAL = {")));
    const keys = [...local.matchAll(/^    "?([a-z_:|]+)"?: /gm)].map((m) => m[1]);
    expect([...keys].sort()).toEqual([...PHONE_LOCAL].sort());

    const { port } = await relayAt();
    const tauri = fakeTauri(() => "ran on the server");
    hostWith(port, tauri.internals);
    const T = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE), __OMHER_REMOTE_BRIDGE__: "wss://omher.example/bridge?token=t", open: () => {} }).__TAURI_INTERNALS__;
    expect(await T.invoke("echo", {})).toBe("ran on the server");
    for (const cmd of PHONE_LOCAL) {
      const said = await T.invoke(cmd, { options: {}, url: "https://example.com/", keep: [] }).then(() => "answered", (e) => String(e));
      // its own answer or its own refusal, never the fallback for a command phone.js has no answer for
      expect(said, cmd).not.toBe(`${cmd} is not available from a phone`);
    }
    await expect(T.invoke(["bridge_url"], {})).rejects.toMatch(/not available from a phone$/);
    expect(tauri.calls.map(([c]) => c)).toEqual(["echo"]);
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

describe("remote phone/host hardening regressions", () => {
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

  it("phone.js unregisters a server event listener if unlisten arrives before listen resolves", async () => {
    const { port } = await relayAt();
    let releaseListen;
    const tauri = fakeTauri((cmd) => {
      if (cmd === "plugin:event|listen") return new Promise((r) => { releaseListen = () => r(77); });
      return null;
    });
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const handler = T.transformCallback(() => {});
    const listenP = T.invoke("plugin:event|listen", { event: "demo", target: { kind: "Any" }, handler });
    expect(await until(() => typeof releaseListen === "function")).toBe(true);
    // key is 1 (first subscription); unlisten before Rust resolves eventId
    await T.invoke("plugin:event|unlisten", { event: "demo", eventId: 1 });
    releaseListen();
    await listenP;
    expect(await until(() => tauri.calls.some(([c, a]) => c === "plugin:event|unlisten" && a.eventId === 77))).toBe(true);
  });

  it("phone.js pickFolder ignores stale directory listings and restores focus on close", async () => {
    const { port } = await relayAt();
    let focusedOpener = 0;
    const opener = { focus() { focusedOpener++; } };
    const mkEl = (tag) => {
      const el = {
        tagName: tag.toUpperCase(),
        dataset: {},
        children: [],
        textContent: "",
        disabled: false,
        checked: false,
        attachShadow() {
          const map = {
            "#t": mkEl("h2"), ".path": mkEl("div"), ".up": mkEl("button"), ".home": mkEl("button"),
            ".hidden": mkEl("input"), ".cancel": mkEl("button"), ".choose": mkEl("button"),
            ".note": mkEl("div"), ".scrim": mkEl("div"), "ul": mkEl("ul"),
          };
          this._shadow = {
            set innerHTML(v) { this._html = v; },
            get innerHTML() { return this._html || ""; },
            querySelector: (sel) => map[sel] ?? null,
          };
          return this._shadow;
        },
        addEventListener() {},
        append(...nodes) { this.children.push(...nodes); },
        replaceChildren(...nodes) { this.children = [...nodes]; },
        remove() {},
        focus() {},
      };
      return el;
    };
    const body = mkEl("body");
    const doc = {
      activeElement: opener,
      documentElement: { lang: "ko", dataset: { theme: "dark" } },
      body,
      createElement: (tag) => mkEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    let resolveSlow;
    let calls = 0;
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
      document: doc,
      fetch: async (url) => {
        calls++;
        if (calls === 1) {
          await new Promise((r) => { resolveSlow = r; });
          return { ok: true, json: async () => ({ path: "/slow-stale", parent: "/", home: "/home", dirs: ["old"] }) };
        }
        return { ok: true, json: async () => ({ path: "/fast-home", parent: "/", home: "/fast-home", dirs: ["fresh"] }) };
      },
      URLSearchParams,
    });
    const pickP = win.__TAURI_INTERNALS__.invoke("plugin:dialog|open", { options: { directory: true, multiple: false, defaultPath: "/slow-stale" } });
    expect(await until(() => typeof resolveSlow === "function")).toBe(true);
    const hostEl = body.children.find((c) => "omherPicker" in c.dataset);
    hostEl._shadow.querySelector(".home").onclick();
    expect(await until(() => hostEl._shadow.querySelector(".path").textContent === "/fast-home")).toBe(true);
    resolveSlow();
    await sleep(30);
    expect(hostEl._shadow.querySelector(".path").textContent).toBe("/fast-home");
    hostEl._shadow.querySelector(".cancel").onclick();
    await pickP;
    expect(focusedOpener).toBe(1);
  });

  it("host.js keeps delivering terminal exit callbacks when only the data callback is unregistered", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri((cmd) => (cmd === "session_start" ? 12 : null));
    hostWith(port, tauri.internals);
    const T = phone(port).__TAURI_INTERNALS__;
    const exits = [];
    const dataCb = T.transformCallback(() => {});
    const exitCb = T.transformCallback((m) => exits.push(m));
    await T.invoke("session_start", { agent: "claude", cwd: "/w", onData: "__CHANNEL__:" + dataCb, onExit: "__CHANNEL__:" + exitCb });
    T.unregisterCallback(dataCb);
    await sleep(60);
    rustChannel(tauri, "session_start", "onExit")({ message: 0, index: 0 });
    expect(await until(() => exits.length === 1)).toBe(true);
    expect(exits[0]).toEqual({ message: 0, index: 0 });
  });

  it("host.js wires omo_conversation alongside claude/codex/agy and install-service.sh unsets remote tokens", () => {
    expect(read("host.js")).toContain('omo: "omo_conversation"');
    const install = read("install-service.sh");
    expect(install).toContain("unset OMHER_PHONE_TOKEN OMHER_HOST_TOKEN");
  });

  it("phone.js decompresses deflate-raw cb frames in exact arrival order alongside uncompressed frames and sends pty-ack", async () => {
    const { port } = await relayAt(0, { outputHighBytes: 4096, outputLowBytes: 1024, compressMinBytes: 256 });
    const tauri = fakeTauri((cmd) => (cmd === "shell_start" ? { id: 15, cwd: "/w" } : null));
    hostWith(port, tauri.internals);
    const win = run(PHONE_JS, { __OMHER_RELAY__: relayUrl(port, PHONE) }, undefined, {
      DecompressionStream,
      ReadableStream,
      Response,
    });
    const T = win.__TAURI_INTERNALS__;
    const seen = [];
    const dataCb = T.transformCallback((m) => seen.push(m));
    const exitCb = T.transformCallback(() => {});
    await T.invoke("shell_start", { cwd: "/w", link: "abcd2345wx", onData: "__CHANNEL__:" + dataCb, onExit: "__CHANNEL__:" + exitCb });
    const out = rustChannel(tauri, "shell_start", "onData");

    // Mix large compressible chunks and tiny uncompressed chunks to verify strict index ordering
    out({ message: new Uint8Array(3000).fill(65).buffer, index: 0 });
    out({ message: new Uint8Array(12).fill(66).buffer, index: 1 });
    out({ message: new Uint8Array(3000).fill(67).buffer, index: 2 });
    out({ message: new Uint8Array(16).fill(68).buffer, index: 3 });
    out({ message: new Uint8Array(3000).fill(69).buffer, index: 4 });

    expect(await until(() => seen.length === 5, 5000)).toBe(true);
    expect(seen.map((m) => m.index)).toEqual([0, 1, 2, 3, 4]);
    expect(new Uint8Array(seen[0].message)[0]).toBe(65);
    expect(new Uint8Array(seen[1].message)[0]).toBe(66);
    expect(new Uint8Array(seen[2].message)[0]).toBe(67);
    expect(new Uint8Array(seen[3].message)[0]).toBe(68);
    expect(new Uint8Array(seen[4].message)[0]).toBe(69);
  });
});

describe("private chat recovery", () => {
  async function runningChat(scope, clock = {}) {
    const { port } = await relayAt(0, {}, scope);
    const tauri = fakeTauri(cmd => cmd === "chat_start" ? 14 : null);
    const alarms = [];
    run(HOST_JS, { __OMHER_RELAY__: relayUrl(port, HOST), __TAURI_INTERNALS__: tauri.internals }, HOST_PAGE, {
      setTimeout(fn, ms) {
        if (ms === 90_000) { alarms.push(fn); return; }
        const t = setTimeout(fn, ms);
        cleanup.push(() => clearTimeout(t));
        return t;
      },
      ...clock,
    });
    const win = phone(port);
    const api = win.__TAURI_INTERNALS__;
    const seen = [];
    const cb = api.transformCallback(m => seen.push(m));
    const args = { agent: "claude", onEvent: "__CHANNEL__:" + cb };
    const id = await api.invoke("chat_start", args);
    const emit = rustChannel(tauri, "chat_start", "onEvent");
    const calls = cmd => tauri.calls.filter(([name]) => name === cmd);
    const drop = async () => {
      win.__drop();
      expect(await until(() => alarms.length)).toBeTruthy();
    };
    return { api, args, calls, drop, emit, id, seen, alarms };
  }

  it("caps detached processes even if none produced output, and keeps the most recent ones", async () => {
    const { port } = await relayAt();
    let next = 0;
    const tauri = fakeTauri(cmd => cmd === "chat_start" ? ++next : null);
    const alarms = [];
    run(HOST_JS, { __OMHER_RELAY__: relayUrl(port, HOST), __TAURI_INTERNALS__: tauri.internals }, HOST_PAGE, {
      setTimeout(fn, ms) {
        if (ms === 90_000) { alarms.push(fn); return; }
        const t = setTimeout(fn, ms);
        cleanup.push(() => clearTimeout(t));
        return t;
      },
    });
    const win = phone(port);
    const api = win.__TAURI_INTERNALS__;
    for (let i = 0; i < 17; i++) {
      await api.invoke("chat_start", { agent: "claude", onEvent: "__CHANNEL__:" + api.transformCallback(() => {}) });
    }
    const closed = () => tauri.calls.filter(([cmd]) => cmd === "chat_close").map(([, args]) => args.id);
    expect(closed()).toEqual([]);
    win.__stop();
    expect(await until(() => alarms.length >= 16)).toBeTruthy();
    expect(closed()).toEqual([1]);
    for (const expire of alarms) expire();
    expect(closed()).toEqual(Array.from({ length: 17 }, (_, i) => i + 1));
  });

  const part = index => ({ index, message: { event: "delta", text: "part" + index } });
  const loss = [{ index: 0, message: { event: "exit", kind: "relay_lost" } }, { index: 1, end: true }];

  it("orders IPC, delivers a missed end once, and ignores a detached generation's timer", async () => {
    const { seen, emit, calls, drop, alarms } = await runningChat();
    emit(part(1));
    await drop();
    emit(part(0));
    emit(part(1));
    expect(await until(() => seen.length === 2)).toBeTruthy();
    alarms[0]();
    emit({ index: 3, end: true });
    const stop = { index: 2, message: { event: "exit", kind: "ok" } };
    emit(stop);
    expect(await until(() => seen.length === 4)).toBeTruthy();
    expect(seen).toEqual([part(0), part(1), stop, { index: 3, end: true }]);
    expect(calls("chat_close")).toHaveLength(0);
    expect(calls("unregisterCallback")).toHaveLength(1);
  });

  it.each(["overflow", "ipc gap", "expiry", "delayed timer", "account change"])("ends visibly on %s and disposes once", async why => {
    let owner = "viewer-a", now = 0;
    const { api, id, seen, emit, drop, calls, alarms } = await runningChat(() => owner, { performance: { now: () => now } });
    if (why !== "ipc gap") await drop();
    if (why === "account change") owner = "viewer-b";
    if (why === "expiry") alarms[0]();
    if (why === "delayed timer") now = 90_000;
    if (why === "overflow" || why === "ipc gap") {
      const first = why === "ipc gap" ? 1 : 0;
      for (let i = first; i < first + 1025; ++i) emit(part(i));
    }
    expect(await until(() => seen.length >= 2)).toBeTruthy();
    expect(seen).toEqual(loss);
    if (why === "account change") {
      expect(calls("chat_close")).toHaveLength(0);
      alarms[0]();
    }
    for (const alarm of alarms) alarm();
    await expect(api.invoke("chat_input", { id, input: { kind: "interrupt" } })).rejects.toBeDefined();
    expect(calls("chat_input")).toHaveLength(0);
    expect(calls("chat_close")).toEqual([["chat_close", { id: 14 }]]);
    expect(calls("unregisterCallback")).toHaveLength(1);
  });

  it("keeps the chat and replays only the missed events after the same page rejoins", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(cmd => cmd === "chat_start" ? 14 : null);
    hostWith(port, tauri.internals);
    const a = phone(port);
    const api = a.__TAURI_INTERNALS__;
    const seen = [];
    const id = await api.invoke("chat_start", { agent: "claude", cwd: "/w", onEvent: "__CHANNEL__:" + api.transformCallback(m => seen.push(m)) });
    const frame = index => ({ index, message: { event: "delta", text: "part" + index } });
    const emit = rustChannel(tauri, "chat_start", "onEvent");
    emit(frame(0));
    expect(await until(() => seen.length)).toBeTruthy();
    a.__drop();
    emit(frame(1));
    expect(await until(() => seen.length >= 2)).toBeTruthy();
    expect(seen).toEqual([frame(0),frame(1)]);
    const other = phone(port).__TAURI_INTERNALS__;
    await expect(other.invoke("chat_input", { id, input: { kind: "interrupt" } })).rejects.toBeDefined();
    await expect(other.invoke("remote_chat_attach", { id, onEvent: "__CHANNEL__:9", key: "a".repeat(32), next: 0 })).rejects.toBeDefined();
    await api.invoke("chat_input", { id, input: { kind: "interrupt" } });
    expect(tauri.calls.filter(([cmd]) => cmd === "chat_input")).toEqual([["chat_input", { id: 14, input: { kind: "interrupt" } }]]);
    expect(tauri.calls.filter(([cmd]) => cmd === "chat_start")).toHaveLength(1);
    expect(tauri.calls.some(([cmd]) => cmd === "remote_chat_attach")).toBe(false);
    expect(Object.keys(rustArgs(tauri, "chat_start")).sort()).toEqual(["agent","cwd","onEvent"]);
    await api.invoke("chat_close", { id });
    expect(tauri.calls.filter(([cmd]) => cmd === "chat_close")).toEqual([["chat_close", { id: 14 }]]);
  });

  it("releases a child returned after the creator has already gone", async () => {
    const { port } = await relayAt();
    let reply;
    const tauri = fakeTauri(cmd => cmd === "chat_start" ? new Promise(r => { reply = r; }) : null);
    hostWith(port, tauri.internals);
    const a = phone(port);
    const api = a.__TAURI_INTERNALS__;
    const start = api.invoke("chat_start", { agent: "claude", onEvent: "__CHANNEL__:" + api.transformCallback(() => {}) }).catch(e => e);
    expect(await until(() => !!reply)).toBeTruthy();
    a.__stop();
    await start;
    expect(await until(() => tauri.calls.some(([cmd]) => cmd === "unregisterCallback"))).toBeTruthy();
    reply(13);
    expect(await until(() => tauri.calls.some(([cmd]) => cmd === "chat_close"))).toBeTruthy();
    expect(rustArgs(tauri, "chat_close")).toEqual({id: 13});
  });
});

describe("terminal identity across viewers", () => {
  it("a shielded write never applies to a prompt another viewer has already changed", async () => {
    const { port } = await relayAt();
    const tauri = fakeTauri(cmd => cmd === "session_start" ? 11 : null);
    hostWith(port, tauri.internals);
    const a = phone(port).__TAURI_INTERNALS__;
    const channels = api => ({
      onData: "__CHANNEL__:" + api.transformCallback(() => {}),
      onExit: "__CHANNEL__:" + api.transformCallback(() => {}),
    });
    await a.invoke("session_start", { cwd: "/w", agent: "claude", ...channels(a) });
    const terms = await a.invoke("remote_sessions", {});
    const b = phone(port, { __OMHER_REMOTE_SESSIONS__: terms }).__TAURI_INTERNALS__;
    await b.invoke("kept_attach", { link: terms[0].link, ...channels(b) });
    const write = (api, data, shield = false) => api.invoke("session_write", { id: 11, data, shield });
    await write(a, "first", true);
    await expect(write(b, "\r", true)).rejects.toBeDefined();
    await write(b, "\x03");
    await expect(write(a, "withhold", true)).rejects.toBeDefined();
    expect(tauri.calls.filter(([cmd]) => cmd === "session_write").map(([, args]) => args.data)).toEqual(["first", "\x03"]);
    const out = rustChannel(tauri, "session_start", "onData");
    out(bytes(1, 1));
    await a.invoke("remote_sessions", {});
    await write(a, "next", true);
    await b.invoke("remote_sessions", {});
    out(bytes(1, 1));
    await Promise.all([a.invoke("remote_sessions", {}), b.invoke("remote_sessions", {})]);
    const choices = await Promise.allSettled([write(a, "\r", true), write(b, "\r", true)]);
    expect(choices.map(c => c.status).sort()).toEqual(["fulfilled", "rejected"]);
    expect(tauri.calls.filter(([cmd]) => cmd === "session_write").map(([, args]) => args.data)).toEqual(["first", "\x03", "next", "\r"]);
    const update = async (...parts) => {
      for (const part of parts) out({ message: new TextEncoder().encode(part).buffer, index: 0 });
      await Promise.all([a.invoke("remote_sessions", {}), b.invoke("remote_sessions", {})]);
    };
    await update("\x1b]0;waiting\x07");
    await expect(write(b, "\r", true)).rejects.toBeDefined();
    await update("\x1b]2;", "응답 중", "\x1b", "\\", "\x1b]0;waiting\x07");
    await expect(write(a, "\x1b", true)).rejects.toBeDefined();
    await update("\x1b]2;next\x07\x1b[3;2H❯");
    await write(a, "\r", true);
    await expect(write(b, "\r", true)).rejects.toBeDefined();
    expect(tauri.calls.filter(([cmd]) => cmd === "session_write").map(([, args]) => args.data)).toEqual(["first", "\x03", "next", "\r", "\r"]);
  });

  it("a shielded write cannot race past output still queued for its viewer", async () => {
    const { port } = await relayAt(0, { outputHighBytes: 2, outputLowBytes: 1, stallRecoveryMs: 2000 });
    const tauri = fakeTauri(cmd => cmd === "session_start" ? 15 : null);
    hostWith(port, tauri.internals);
    const a = phone(port).__TAURI_INTERNALS__;
    const seen = [];
    await a.invoke("session_start", { cwd: "/w", agent: "claude",
      onData: "__CHANNEL__:" + a.transformCallback(m => seen.push(m)), onExit: "__CHANNEL__:" + a.transformCallback(() => {}) });
    const out = rustChannel(tauri, "session_start", "onData");
    const ack = [];
    out(bytes(2, 1));
    out(bytes(1, 2));
    await a.invoke("remote_sessions", {});
    expect(seen).toHaveLength(1);
    ack.push(a.invoke("session_write", { id: 15, data: "withhold", shield: true }));
    await expect(ack[0]).rejects.toBeDefined();
    expect(tauri.calls.some(([cmd]) => cmd === "session_write")).toBe(false);
  });
});

// Drive a page across connection epochs without a wall clock. The attach reply,
// terminal metadata and last replayed byte can each be the last thing to arrive.
describe("terminal reattachment on a phone", () => {
  function viewer() {
    const sent = [], restored = [], seen = [], warnings = [];
    let socket;
    const win = run(PHONE_JS, {
      __OMHER_RELAY__: "ws://localhost/relay",
      dispatchEvent(event) {
        if (event.type === "omher-terminal-restored") restored.push({ ...event.detail, seen: seen.length });
        if (event.type === "omher-input-unknown" || event.type === "omher-output-gap") warnings.push([event.type, event.detail]);
      },
    }, undefined, {
      CustomEvent,
      WebSocket: class {
        constructor() { socket = this; }
        readyState = 1;
        addEventListener() {}
        send(data) { sent.push(JSON.parse(data)); }
      },
    });
    const api = win.__TAURI_INTERNALS__;
    const frame = msg => socket.onmessage({ data: JSON.stringify(msg) });
    const channel = api.transformCallback(m => seen.push(m));
    const term = { t: "term", id: 21, boot: "a", data: channel, exit: api.transformCallback(() => {}), at: 0, next: 0, exitNext: 0 };
    frame({ t: "host", up: true, gen: 1 });
    frame(term);
    const rejoin = gen => {
      frame({ t: "host", up: false });
      frame({ t: "host", up: true, gen });
      const invoke = sent.at(-1);
      expect(invoke.cmd).toBe("remote_attach");
      return { t: "res", id: invoke.id, ok: { id: term.id } };
    };
    return { api, frame, term, channel, rejoin, sent, restored, warnings };
  }

  it("reports each affected channel once without exposing or replaying its input", async () => {
    const { api, frame, term, sent, warnings } = viewer();
    const second = { ...term, id: 22, data: api.transformCallback(() => {}), exit: api.transformCallback(() => {}) };
    frame(second);
    const writes = [term, second, term].map(({ id, data }) =>
      api.invoke("session_write", { id, localChannel: data, data: "example" }));
    expect(sent.filter(m => m.cmd === "session_write").map(m => m.args)).toEqual([21, 22, 21].map(id => ({ id, data: "example" })));
    frame({ t: "host", up: false });
    expect((await Promise.allSettled(writes)).map(r => r.status)).toEqual(["rejected", "rejected", "rejected"]);
    frame({ t: "host", up: true, gen: 2 });
    frame({ ...term, at: 12 });
    frame({ ...second, at: 24 });
    expect(sent.filter(m => m.cmd === "session_write")).toHaveLength(3);
    expect(warnings).toEqual([
      ["omher-input-unknown", { id: term.id, channel: term.data }],
      ["omher-input-unknown", { id: second.id, channel: second.data }],
      ["omher-output-gap", { id: term.id, channel: term.data }],
      ["omher-output-gap", { id: second.id, channel: second.data }],
    ]);
  });

  for (const last of ["reply", "output", "metadata"]) {
    it("signals once after the specific channel catches up, last is " + last, async () => {
      const { api, frame, term, channel, rejoin, restored } = viewer();
      expect(restored).toEqual([]);
      const reply = rejoin(2);
      const data = index => frame({ t: "cb", cb: channel, msg: { index, message: { __b64: "YQ==" } } });
      if (last !== "reply") frame(reply);
      await Promise.resolve();
      if (last !== "metadata") frame({ ...term, through: 1 });
      if (last === "reply") data(0);
      expect(restored).toEqual([]);
      await expect(api.invoke("session_resize", { id: term.id, localChannel: channel, cols: 40, rows: 8 })).rejects.toBeDefined();
      if (last === "reply") frame(reply);
      if (last === "output") data(0);
      if (last === "metadata") frame(term);
      await Promise.resolve();
      data(1);
      expect(restored).toEqual([{ id: term.id, channel, seen: last === "metadata" ? 0 : 1 }]);
    });
  }

  it("does not revive an ended terminal or an attach reply from an earlier connection", async () => {
    const { frame, term, rejoin, restored } = viewer();
    const old = rejoin(2);
    frame(old);
    const current = rejoin(3);
    frame(term);
    await Promise.resolve();
    frame({ t: "cb", cb: term.exit, msg: { index: 0, message: 0 } });
    frame(current);
    await Promise.resolve();
    expect(restored).toEqual([]);
  });

  it("keeps local channel identities off the wire and rejects an old panel after numeric id reuse", async () => {
    const { api, frame, term, channel, rejoin, sent } = viewer();
    rejoin(2);
    const other = api.transformCallback(() => {});
    frame({ ...term, boot: "b", data: other, exit: api.transformCallback(() => {}) });
    for (const [cmd, payload] of [["session_write", { data: "ok" }], ["session_resize", { cols: 65, rows: 9 }], ["session_close", {}]]) {
      const args = { id: term.id, ...payload };
      const count = sent.length;
      const previous = api.invoke(cmd, { ...args, localChannel: channel });
      // Resolve an incorrectly transmitted call so a missing guard fails immediately.
      if (sent.length !== count) frame({ t: "res", id: sent.at(-1).id, ok: null });
      await expect(previous).rejects.toBeDefined();
      expect(sent).toHaveLength(count);
      const current = api.invoke(cmd, { ...args, localChannel: other });
      expect(sent.at(-1)).toMatchObject({ cmd });
      expect(sent.at(-1).args).toEqual(args);
      frame({ t: "res", id: sent.at(-1).id, ok: null });
      await current;
    }
  });
});
