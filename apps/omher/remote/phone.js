// The phone's stand-in for Tauri in remote web mode. The web server puts wire.js and this file at the
// top of the page, with `window.__OMHER_RELAY__` set to the relay URL and `window.__OMHER_PHONE_TOKEN__` to
// the phone token (an older page carries the token in the relay URL instead).
// It defines `__TAURI_INTERNALS__` so the unchanged omher page runs every invoke on the server's app.
(() => {
  const RELAY = window.__OMHER_RELAY__;
  if (window.__TAURI_INTERNALS__ || !RELAY) return;
  const { enc, dec, connect, authProtocols, GONE, phoneMayRun, notFromPhone } = OmherWire;
  const TOKEN = window.__OMHER_PHONE_TOKEN__ || new URL(RELAY).searchParams.get("token") || "";
  // Keep the phone token encapsulated inside this closure rather than readable on `window`.
  try { delete window.__OMHER_PHONE_TOKEN__; } catch { window.__OMHER_PHONE_TOKEN__ = undefined; }
  // Sockets to this server's own /relay and /bridge (the page's bridge socket included, which omher opens
  // itself) carry the token as a subprotocol, never in their URL, where the tunnel's edge would log it.
  const RELAY_HOST = new URL(RELAY).host;
  const NativeWebSocket = globalThis.WebSocket;
  if (TOKEN && NativeWebSocket) {
    const auth = authProtocols(TOKEN);
    globalThis.WebSocket = class extends NativeWebSocket {
      constructor(url, protocols) {
        let u = null;
        try { u = new URL(String(url), typeof location !== "undefined" ? location.href : undefined); } catch { /* the browser refuses it */ }
        const own = protocols === undefined && u && u.host === RELAY_HOST && (u.pathname === "/relay" || u.pathname === "/bridge") && !u.searchParams.has("token");
        if (own) super(url, auth);
        else if (protocols === undefined) super(url);
        else super(url, protocols);
      }
    };
  }
  const relayAs = (role) => {
    const u = new URL(RELAY);
    u.searchParams.set("role", role);
    return u.href;
  };

  // The page puts back the sessions this phone had open and starts again those that were running
  // (bootResume, from the phone's own "omher.resume"). On the desktop they ended with the page; here
  // they may still run on the server, and starting them again would run a second copy (a second
  // Claude Code continuing the same conversation). The web server lists the server's terminals in the
  // page (`__OMHER_REMOTE_SESSIONS__`, from host.js), and they become this phone's TERMINALS rows,
  // running and kept (kept.ts): the page attaches each (`kept_attach`, joined below to the server's
  // terminal) instead of starting it. A row of this phone's that is the same terminal (same link, or
  // same agent conversation) becomes it; every other row comes back stopped.
  const SERVER_TERMS = Array.isArray(window.__OMHER_REMOTE_SESSIONS__) ? window.__OMHER_REMOTE_SESSIONS__ : [];
  const keptLinks = new Set();
  try {
    const raw = localStorage.getItem("omher.resume");
    const was = raw && JSON.parse(raw);
    if (!was || (was.v === 1 && Array.isArray(was.sessions))) {
      const snap = was || { v: 1, at: Date.now(), bot: null, view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {}, sessions: [] };
      const rows = snap.sessions.filter((s) => s && typeof s === "object");
      // Reserve exact links before matching conversations. Two live terminals
      // can share a conversation, and the server may list them in either order.
      const live = new Map();
      for (const t of SERVER_TERMS) {
        if (t && typeof t.link === "string" && t.link && typeof t.agent === "string") live.set(t.link, t);
      }
      const exact = new Map();
      const savedByConv = new Map();
      const liveByConv = new Map();
      const key = (agent, conv) => JSON.stringify([agent, conv]);
      // A repeated key is ambiguous. Keep both rows rather than guessing.
      const unique = (map, k, value) => map.set(k, map.has(k) ? null : value);
      let seq = 0;
      for (const s of rows) {
        seq = Math.max(seq, Number(/^s(\d+)$/.exec(s.id)?.[1]) || 0);
        s.running = false;
        if (s.view !== "terminal") continue;
        if (live.has(s.linkId)) exact.set(s.linkId, s);
        else if (s.agentSession) unique(savedByConv, key(s.agent, s.agentSession), s);
      }
      for (const t of live.values()) {
        if (!exact.has(t.link) && t.conv) unique(liveByConv, key(t.agent, t.conv), t);
      }
      for (const t of live.values()) {
        const k = t.conv && key(t.agent, t.conv);
        const same = exact.get(t.link) || (k && liveByConv.get(k) === t && savedByConv.get(k));
        const row = same || { id: "s" + ++seq, agent: t.agent, cwd: t.cwd || "~", startedAt: t.startedAt || Date.now(), view: "terminal", open: "terminal" };
        if (!same) rows.push(row);
        Object.assign(row, { linkId: t.link, running: true });
        if (t.agent === "@ssh" && t.on) row.on = t.on;
        if (t.shell && !row.shell) row.shell = t.shell;
        if (t.conv) row.agentSession = t.conv;
        keptLinks.add(t.link);
      }
      snap.sessions = rows;
      if (was || rows.length) localStorage.setItem("omher.resume", JSON.stringify(snap));
    } else {
      console.warn("omher remote: omher.resume is not version 1; its running sessions may start a second time");
    }
  } catch { /* no storage, or not JSON: nothing to put back */ }
  window.__OMHER_KEPT__ = [...keptLinks];

  const callbacks = new Map();
  const pending = new Map(); // request id -> { resolve, reject }
  // Live event subscriptions, keyed by the id the page holds (it never changes); `eventId` is the
  // current Rust listener id, which changes each time the subscription is made again.
  const subs = new Map();
  // "unknown": connected, host state not heard yet; "up"; "down".
  let state = "unknown";
  let hostGen = 0; // the host generation the relay announced; every request carries it
  const queue = []; // requests made while "unknown"
  let nextId = 1;
  let nextSub = 1;
  // The server-side callbacks are gone (relay or host went away): subscribe again on the next "up".
  let stale = false;
  // The server terminals this phone watches, as host.js reported them (`{t:"term"}`) and counted on
  // since: the output offset its data channel reached and the index each channel expects next. Its
  // channels live on here across a dropped relay socket, while host.js forgets them; on the next "up"
  // the phone joins each again from there. Keyed by "boot:id"; `byCb` finds one by either callback.
  const watching = new Map();
  const byCb = new Map();
  const unwatchCb = (cb) => {
    const w = byCb.get(cb);
    if (!w) return;
    byCb.delete(cb);
    if (w.data === cb) w.data = null;
    if (w.exit === cb) w.exit = null;
    if (w.data === null && w.exit === null) watching.delete(w.key);
  };
  // Page-local handles never alias a new process after a host restart. The key stays
  // in this tab's memory and is only sent when this tab rejoins a private chat.
  const chatChannels = new Map();
  const chatCallbacks = new Map();
  let nextChat = 0;
  const forgetChat = c => {
    c.closed = true;
    if (chatChannels.get(c.handle) === c) chatChannels.delete(c.handle);
    if (chatCallbacks.get(c.cb) === c) chatCallbacks.delete(c.cb);
  };
  const lostChat = c => {
    if (c.closed) return;
    forgetChat(c);
    const callback = callbacks.get(c.cb);
    if (!callback) return;
    callbacks.delete(c.cb);
    try {
      if (!c.exited) callback.fn({ index: c.next++, message: { event: "exit", kind: "relay_lost" } });
    } finally {
      callback.fn({ index: c.next, end: true });
    }
  };
  const chatMessage = (c, msg) => {
    if (c.closed || c.epoch !== connEpoch || msg?.index < c.next) return;
    if (msg?.index !== c.next || !callbacks.has(c.cb)) return lostChat(c);
    if ((msg.end && !c.exited) || (msg.message?.event === "exit" && msg.message.kind === "relay_lost")) return lostChat(c);
    if (msg.message?.event === "exit") c.exited = true;
    c.next++;
    if (!msg.end) return callbacks.get(c.cb)?.fn(msg);
    forgetChat(c);
    try {
      callbacks.get(c.cb)?.fn(msg);
    } finally {
      if (callbacks.has(c.cb)) window.__TAURI_INTERNALS__.unregisterCallback(c.cb);
    }
  };
  const resumeChat = c => {
    if (!c.key || !callbacks.has(c.cb)) return lostChat(c);
    const epoch = connEpoch;
    const args = { id: c.id, key: c.key, next: c.next, turn: ++c.turn, onEvent: "__CHANNEL__:" + c.cb };
    request("remote_chat_attach", args, undefined, c).catch(() => {
      if (epoch === connEpoch) lostChat(c);
    });
  };
  const receiveChat = (c, resume) => {
    if (c.closed || resume?.id !== c.id || !Array.isArray(resume.events) ||
        resume.next !== c.next + resume.events.length) return lostChat(c);
    c.epoch = connEpoch;
    for (const msg of resume.events) chatMessage(c, msg);
    if (!c.closed && c.next === resume.next) c.joined = true;
  };
  const termStarts = new Set(["session_start", "rterm_start", "shell_start", "gh_login_start", "kept_attach"]);
  const boundCommands = new Set(["session_write", "session_close", "session_resize"]);
  // A new shell can produce output before start resolves. Its first ordinary
  // input and fit are live at that point. A reconnect must first catch up.
  const ready = w => w.data !== null && byCb.get(w.data) === w && w.live && w.joined && w.epoch === connEpoch &&
    (w.restoring !== w.data || w.at >= w.through);
  const boundTerm = (id, channel) => {
    for (const w of watching.values()) {
      if (w.id === id && (channel === undefined || channel === w.data) && ready(w)) return w;
    }
  };
  const announce = (type, detail) => {
    if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent(type, { detail }));
    }
  };
  // A relay can be up before an individual terminal has delivered the tail of its output.
  const restored = w => {
    if (w.restoring !== w.data || !ready(w)) return;
    w.restoring = null;
    announce("omher-terminal-restored", { id: w.id, channel: w.data });
  };
  const lostHost = (next, message) => {
    state = next;
    stale = true;
    connEpoch++;
    decompressActive = false;
    ackPendingBytes = 0;
    ackScheduled = false;
    helloSentFor = null;
    deliverChain = Promise.resolve();
    for (const w of watching.values()) {
      w.joined = false;
      w.live = false;
      w.restoring = null;
    }
    for (const c of chatChannels.values()) c.joined = false;
    failAll(message);
    announce("omher-relay-down");
  };
  const rejoin = () => {
    for (const c of chatChannels.values()) resumeChat(c);
    const ch = (cb) => (cb === null ? null : "__CHANNEL__:" + cb);
    for (const w of watching.values()) {
      const expected = connEpoch;
      w.restoring = w.data;
      request("remote_attach", { id: w.id, boot: w.boot, onData: ch(w.data), onExit: ch(w.exit), at: w.at, next: w.next, exitNext: w.exitNext }).then((reply) => {
        if (expected !== connEpoch || watching.get(w.key) !== w) return;
        w.joined = reply?.id === w.id;
        restored(w);
      }, (e) => {
        // Any other refusal means the relay or the host went again: the next "up" tries again.
        if (expected !== connEpoch || e !== GONE || watching.get(w.key) !== w) return;
        // It ended while this phone was away and is no longer kept: end the page's channels, exit code unknown.
        const fire = (cb, msg) => callbacks.get(cb)?.fn(msg);
        if (w.data !== null) fire(w.data, { end: true, index: w.next });
        if (w.exit !== null) [{ message: null }, { end: true }].slice(w.exitNext).forEach((m, i) => fire(w.exit, { ...m, index: w.exitNext + i }));
        for (const cb of [w.data, w.exit]) unwatchCb(cb);
      });
    }
  };

  const discardStart = q => {
    for (const handle of q.start ?? []) {
      const match = /^__CHANNEL__:(\d+)$/.exec(handle);
      if (!match) continue;
      const cb = Number(match[1]);
      callbacks.delete(cb);
      unwatchCb(cb);
    }
  };
  const reject = (id, why) => {
    const q = pending.get(id);
    pending.delete(id);
    if (q?.timer && typeof clearTimeout === "function") clearTimeout(q.timer);
    if (q?.cmd === "chat_start") {
      forgetChat(q.chat);
      callbacks.delete(q.chat.cb);
    }
    if (q?.cmd === "chat_close") {
      forgetChat(q.chat);
      callbacks.delete(q.chat.cb);
    }
    if (q?.start) {
      discardStart(q);
      if (q.sent) return q.reject({ code: "start_unconfirmed", sent: true, message: why });
    }
    q?.reject(q.sent && q.cmd === "chat_input" ? { code: "disconnected", sent: true, message: why } : why);
  };
  const failAll = (why) => {
    queue.length = 0;
    const inputs = new Map();
    for (const [id, q] of pending) {
      if (q.sent && q.input) inputs.set(q.input.channel, q.input);
      reject(id, why);
    }
    for (const target of inputs.values()) announce("omher-input-unknown", target);
  };
  // Sends a request, or refuses it when the socket is not open after all.
  const transmit = (msg) => {
    const q = pending.get(msg.id);
    if (!q) return;
    if (box.ws?.readyState !== 1) return reject(msg.id, "relay disconnected");
    try {
      box.ws.send(JSON.stringify({ ...msg, gen: hostGen }));
      q.sent = true;
    } catch {
      reject(msg.id, "relay disconnected");
    }
  };
  const request = (cmd, args, headers, chat) => {
    // A numeric session id alone is meaningless on a new host. Never enqueue user input.
    let input;
    if (boundCommands.has(cmd)) {
      const term = boundTerm(args?.id, args?.localChannel);
      if (state !== "up" || !term || (args.shield && term.at < term.through)) return Promise.reject(GONE);
      if (cmd === "session_write") input = { id: term.id, channel: term.data };
      if (args.localChannel !== undefined) delete args.localChannel;
      if (cmd === "session_write" && args.shield) args = { ...args, boot: term.boot, at: term.at };
    }
    if (pending.size >= 1024) return Promise.reject("too many pending requests");
    if (cmd === "chat_start") {
      const match = /^__CHANNEL__:(\d+)$/.exec(args?.onEvent);
      if (!match || chatCallbacks.has(Number(match[1]))) return Promise.reject(GONE);
      chat = { cb: Number(match[1]), next: 0, turn: 0, epoch: connEpoch, joined: true };
      chatCallbacks.set(chat.cb, chat);
    } else if (cmd === "chat_input" || cmd === "chat_close") {
      chat = chatChannels.get(args?.id);
      if (!chat || chat.exited || chat.closed) return Promise.reject(GONE);
      if (!chat.joined || chat.epoch !== connEpoch) {
        if (cmd === "chat_close") {
          forgetChat(chat);
          callbacks.delete(chat.cb);
        }
        return Promise.reject(GONE);
      }
      args = { ...args, id: chat.id };
      if (cmd === "chat_close") chat.joined = false;
    }
    const id = nextId++;
    const msg = { t: "inv", id, cmd, args, headers };
    const fresh = termStarts.has(cmd) || (cmd === "remote_attach" && args?.id === undefined);
    const start = fresh ? [args?.onData, args?.onExit] : undefined;
    const done = new Promise((resolve, rej) => pending.set(id, { resolve, reject: rej, cmd, chat, input, start }));
    // Disconnecting releases listeners whose reply was lost. Never retry a
    // terminal write or let this deadline interrupt long calls like installation.
    const subscription = cmd === "plugin:event|listen" || cmd === "plugin:event|unlisten";
    if (subscription || boundCommands.has(cmd) || cmd === "remote_attach" || chat || start) {
      const q = pending.get(id);
      q.timer = setTimeout(() => {
        if (pending.get(id) !== q) return;
        lostHost("unknown", subscription ? "event subscription timed out" : "terminal reply timed out");
        try { box.ws?.close(); } catch { /* already closed */ }
      }, cmd === "chat_start" || termStarts.has(cmd) ? 90_000 : 20_000);
      q.timer?.unref?.();
    }
    if (state === "up") transmit(msg);
    else if (state === "unknown" && !stale && queue.length < 256) queue.push(msg);
    else if (state === "down") reject(id, "no host");
    else reject(id, stale ? "relay disconnected" : "too many pending requests");
    return done;
  };
  // Page keys live across host replacements. Never send a page key to Rust, even
  // if unlisten races a pending listen or arrives more than once.
  const subscribe = (sub, headers) => {
    const epoch = connEpoch;
    sub.epoch = epoch;
    sub.eventId = undefined;
    const { event, target, handler } = sub;
    return request("plugin:event|listen", plain({ event, target, handler }), headers).then((eventId) => {
      if (epoch !== connEpoch) throw GONE;
      if (subs.get(sub.key) === sub) {
        sub.eventId = eventId;
        sub.confirmed = true;
      } else {
        request("plugin:event|unlisten", { event, eventId }).catch(() => {});
      }
      return sub.key;
    });
  };
  const resubscribe = () => {
    for (const sub of subs.values()) {
      if (sub.confirmed) subscribe(sub).catch(() => {});
    }
  };

  const reloadPage = () => {
    if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function"
      && !window.dispatchEvent(new CustomEvent("omher-before-update", { cancelable: true }))) return false;
    try {
      location.reload();
      return true;
    } catch { return false; }
  };
  const claimReloadOnce = (key, mark) => {
    try {
      if (sessionStorage.getItem(key) === mark) return false;
      sessionStorage.setItem(key, mark);
      return sessionStorage.getItem(key) === mark;
    } catch {
      return false;
    }
  };
  // One reload per deploy, whichever sign of it comes first. The relay names the build it serves (the
  // web server's buildId covers this page and every script it carries, sw.js included), and a new
  // deploy's service worker takes this page over; both claim the same once-per-tab mark. A page with no
  // worker when it loaded is the first install's: its worker taking over changes nothing it runs.
  const reloadForBuild = (nextBuild) => {
    if (!nextBuild || !window.__OMHER_BUILD__ || nextBuild === window.__OMHER_BUILD__) return false;
    if (!claimReloadOnce("omher.reloaded", nextBuild)) return false;
    return reloadPage();
  };
  try {
    if (typeof navigator !== "undefined" && navigator.serviceWorker) {
      const hadWorker = !!navigator.serviceWorker.controller;
      let swReloading = false;
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        if (swReloading || !hadWorker) return;
        swReloading = true;
        // Marked with this page's build: a page the relay already reloaded into the new build finds it
        // claimed, and the page this reload brings is that build, which the relay then names as its own.
        if (!claimReloadOnce("omher.reloaded", window.__OMHER_BUILD__ || "sw")) return;
        reloadPage();
      });
    }
  } catch {}

  const canDecompress = typeof DecompressionStream === "function" && typeof ReadableStream === "function" && typeof Response === "function";
  let ackPendingBytes = 0;
  let ackScheduled = false;
  let helloSentFor = null;
  let deliverChain = Promise.resolve();
  let connEpoch = 0;

  const sendHello = () => {
    const ws = box.ws;
    if (!ws || ws.readyState !== 1 || helloSentFor === ws) return;
    helloSentFor = ws;
    const hello = { t: "hello", ptyAck: true };
    if (canDecompress) hello.compress = "deflate-raw";
    try { ws.send(JSON.stringify(hello)); } catch { /* socket closed mid-handshake */ }
  };

  const flushPtyAck = () => {
    ackScheduled = false;
    const bytes = ackPendingBytes;
    if (bytes <= 0) return;
    ackPendingBytes = 0;
    if (box.ws?.readyState === 1) {
      try { box.ws.send(JSON.stringify({ t: "pty-ack", bytes })); } catch { /* reconnect resets flow */ }
    }
  };

  const queuePtyAck = (bytes) => {
    if (!bytes || bytes <= 0) return;
    ackPendingBytes += bytes;
    if (ackPendingBytes >= 16384) {
      flushPtyAck();
      return;
    }
    if (!ackScheduled) {
      ackScheduled = true;
      setTimeout(flushPtyAck, 20);
    }
  };

  const inflateRawJson = async (b64str) => {
    const bin = atob(b64str);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(bytes);
        controller.close();
      },
    }).pipeThrough(new DecompressionStream("deflate-raw"));
    const text = await new Response(stream).text();
    return JSON.parse(text);
  };

  const deliverMessage = (m) => {
    if (m.t === "host") {
      sendHello();
      if (reloadForBuild(m.build)) return;
      if (m.up !== true) {
        lostHost("down", "no host");
        return;
      }
      if (state === "up" && m.gen !== hostGen) lostHost("down", "host changed");
      state = "up";
      hostGen = m.gen;
      for (const msg of queue.splice(0)) transmit(msg);
      if (stale) {
        stale = false;
        resubscribe();
        rejoin();
        announce("omher-relay-restored");
      }
    } else if (state !== "up") {
      return;
    } else if (m.t === "term") {
      if (!callbacks.has(m.data) && !callbacks.has(m.exit)) return;
      const key = m.boot + ":" + m.id;
      const w = watching.get(key) ?? { key, id: m.id, boot: m.boot, joined: true };
      if ([m.data, m.exit].some(cb => byCb.has(cb) && byCb.get(cb) !== w)) return;
      if (w.at !== undefined && m.at > w.at) announce("omher-output-gap", { id: w.id, channel: w.data });
      w.epoch = connEpoch;
      w.live = !m.ended;
      w.through = m.through ?? m.at;
      Object.assign(w, { data: callbacks.has(m.data) ? m.data : null, exit: callbacks.has(m.exit) ? m.exit : null, at: m.at, next: m.next, exitNext: m.exitNext });
      watching.set(key, w);
      for (const cb of [w.data, w.exit]) if (cb !== null) byCb.set(cb, w);
      restored(w);
    } else if (m.t === "res") {
      const q = pending.get(m.id);
      pending.delete(m.id);
      if (!q) return;
      if (q.timer && typeof clearTimeout === "function") clearTimeout(q.timer);
      const c = q.chat;
      if ("err" in m) {
        if (q.start) discardStart(q);
        if (q.cmd === "chat_start" || q.cmd === "chat_close") {
          forgetChat(c);
          callbacks.delete(c.cb);
        }
        return q.reject(dec(m.err));
      }
      let result = dec(m.ok);
      if (q.cmd === "chat_start") {
        if (!Number.isSafeInteger(result)) {
          lostChat(c);
          return q.reject(GONE);
        }
        c.handle = Math.max(nextChat, result);
        nextChat = c.handle + 1;
        c.id = result;
        c.key = m.resumeKey;
        if (!c.closed) chatChannels.set(c.handle, c);
        result = c.handle;
      } else if (q.cmd === "chat_close") {
        forgetChat(c);
        callbacks.delete(c.cb);
      } else if (q.cmd === "remote_chat_attach" && c) {
        receiveChat(c, result);
      }
      q.resolve(result);
    } else if (m.t === "cb") {
      const msg = dec(m.msg);
      const chat = chatCallbacks.get(m.cb);
      if (chat) return chatMessage(chat, msg);
      let consumedBytes = 0;
      const w = byCb.get(m.cb);
      if (w && Number.isSafeInteger(msg?.index)) {
        if (w.epoch !== connEpoch) return;
        if (msg.end || m.cb === w.exit) w.live = false;
        if (m.cb === w.data) {
          w.next = msg.index + 1;
          if (msg.message instanceof ArrayBuffer) {
            w.at += msg.message.byteLength;
            consumedBytes = msg.message.byteLength;
          } else if (typeof msg.message === "string") {
            consumedBytes = msg.message.length;
          }
        } else w.exitNext = msg.index + 1;
      } else if (msg?.message instanceof ArrayBuffer) {
        consumedBytes = msg.message.byteLength;
      }
      const c = callbacks.get(m.cb);
      if (c) {
        if (c.once) callbacks.delete(m.cb);
        const sub = c.subscription;
        if (!sub) c.fn(msg);
        else if (subs.get(sub.key) === sub && sub.epoch === connEpoch) {
          // Tauri once() removes the subscription via the id in its event.
          c.fn({ ...msg, id: sub.key });
        }
      }
      if (consumedBytes > 0) queuePtyAck(consumedBytes);
      if (w && m.cb === w.data) restored(w);
    }
  };

  // After this many relay sockets in a row end without one opening, the likely cause is an expired Access sign-in
  // (its 403 never reaches the page), so the page offers to sign in again; any message from the relay hides it.
  const SIGN_IN_AFTER = 5;
  let signInEl = null;
  const signInHint = (show) => {
    if (typeof document === "undefined" || !document.body) return;
    if (!show) { signInEl?.remove(); signInEl = null; return; }
    if (signInEl) return;
    signInEl = document.createElement("button");
    signInEl.type = "button";
    const [label, warning] = {
      en: ["Can't reach the server. Tap to sign in again.", "Reload to sign in again? You may lose unsaved work."],
      ko: ["서버에 연결할 수 없어요. 눌러서 다시 로그인하세요.", "다시 로그인하려고 새로고침할까요? 저장하지 않은 내용이 사라질 수 있어요."],
      ja: ["サーバーに接続できません。タップして再ログインしてください。", "再ログインするために再読み込みしますか？未保存の内容が失われる可能性があります。"],
      zh: ["无法连接到服务器。点按以重新登录。", "要刷新页面以重新登录吗？未保存的内容可能会丢失。"],
    }[langKey()];
    signInEl.textContent = label;
    signInEl.style.cssText = "position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:2147483647;padding:12px;border:0;border-radius:10px;font:14px system-ui,sans-serif;background:#c0392b;color:#fff";
    signInEl.onclick = () => {
      if (window.confirm(warning)) location.reload();
    };
    document.body.appendChild(signInEl);
  };

  let decompressActive = false;
  const box = connect(relayAs("phone"), {
    onMessage: (m) => {
      if (signInEl) signInHint(false);
      // Host loss fences the old stream, even if a decompressor is still working. All
      // output and regular replies retain their wire order within that stream.
      if (m.t === "host") return deliverMessage(m);
      if (state !== "up") return;
      const compressed = m.t === "cb" && m.z === 1 && typeof m.d === "string";
      // A start reply and the program's first output can arrive in one read. Settle
      // the caller's promise before dispatching that output or a fast exit.
      const starting = m.t === "res" && pending.get(m.id)?.start;
      if (!decompressActive && !compressed && !starting) return deliverMessage(m);
      decompressActive = true;
      const epoch = connEpoch;
      deliverChain = deliverChain.then(async () => {
        if (epoch !== connEpoch) return;
        const frame = compressed ? { t: "cb", cb: m.cb, msg: await inflateRawJson(m.d) } : m;
        if (epoch === connEpoch) deliverMessage(frame);
      }).catch(() => {
        if (epoch !== connEpoch) return;
        lostHost("unknown", "relay output interrupted");
        try { box.ws?.close(); } catch { /* already closing */ }
      });
    },
    onDown: (fails) => {
      if (fails >= SIGN_IN_AFTER) signInHint(true);
      lostHost("unknown", "relay disconnected");
    },
  });

  const langKey = () => {
    let l = "";
    try {
      if (typeof document !== "undefined") l = document.documentElement?.lang || "";
    } catch {}
    if (!l) {
      try {
        if (typeof localStorage !== "undefined") l = localStorage.getItem("omher.lang") || "";
      } catch {}
    }
    const base = String(l).toLowerCase().split(/[-_]/)[0];
    return Object.hasOwn(PICKER_TXT, base) ? base : "en";
  };
  const UNSUPPORTED = {
    en: (name) => `${name} is not available from a phone`,
    ko: (name) => `${name} 기능은 모바일에서 지원하지 않아요.`,
    ja: (name) => `モバイルでは${name}に対応していません。`,
    zh: (name) => `移动设备不支持${name}。`,
  };
  const PICKER_TXT = {
    en: {
      title: "Choose a folder on the server",
      up: "Up",
      home: "Home",
      hidden: "Hidden folders",
      cancel: "Cancel",
      choose: "Choose this folder",
      loading: "Loading folders…",
      empty: "No folders here.",
      readErr: "the folder could not be read",
      missing: "no such folder",
      denied: "not allowed",
      notFolder: "not a folder",
    },
    ko: {
      title: "서버 폴더 선택",
      up: "상위",
      home: "홈",
      hidden: "숨김 폴더",
      cancel: "취소",
      choose: "이 폴더 선택",
      loading: "폴더를 불러오는 중…",
      empty: "하위 폴더가 없어요.",
      readErr: "폴더를 읽을 수 없어요.",
      missing: "폴더가 없어요.",
      denied: "폴더에 접근할 권한이 없어요.",
      notFolder: "폴더가 아니에요.",
    },
    ja: {
      title: "サーバー上のフォルダを選択",
      up: "上へ",
      home: "ホーム",
      hidden: "隠しフォルダ",
      cancel: "キャンセル",
      choose: "このフォルダを選択",
      loading: "フォルダを読み込み中…",
      empty: "サブフォルダはありません。",
      readErr: "フォルダを読み込めません。",
      missing: "フォルダが見つかりません。",
      denied: "アクセスが拒否されました。",
      notFolder: "フォルダではありません。",
    },
    zh: {
      title: "选择服务器上的文件夹",
      up: "上一级",
      home: "主目录",
      hidden: "隐藏文件夹",
      cancel: "取消",
      choose: "选择此文件夹",
      loading: "正在加载文件夹…",
      empty: "没有子文件夹。",
      readErr: "无法读取文件夹。",
      missing: "找不到文件夹。",
      denied: "无权访问此文件夹。",
      notFolder: "这不是文件夹。",
    },
  };

  // port -> Set of the preview tokens this page holds, so stopping a preview ends only this viewer's.
  const previewTokens = new Map();
  const pushApi = async (pathname, method = "GET", body) => {
    const headers = { "X-Omher-Token": TOKEN };
    const init = { method, headers, credentials: "include", redirect: "error", cache: "no-store" };
    if (typeof AbortSignal !== "undefined" && AbortSignal.timeout) init.signal = AbortSignal.timeout(15000);
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const r = await fetch(pathname, init);
    const data = await r.json().catch(() => null);
    if (!r.ok || r.redirected || !data || typeof data !== "object" || Array.isArray(data)) {
      throw Object.assign(new Error("push_request_failed"), { status: r.status, code: data?.error });
    }
    const valid = pathname.endsWith("/health") ? data.health && Array.isArray(data.prefs?.webhooks)
      : pathname.endsWith("/prefs") ? data.kinds && Array.isArray(data.webhooks)
      : pathname.endsWith("/vapid") ? typeof data.publicKey === "string" && data.publicKey
      : data.ok === true;
    if (!valid) throw new Error("push_unconfirmed");
    return data;
  };
  const b64urlToU8 = (s) => {
    const pad = s.length % 4 === 0 ? "" : "=".repeat(4 - (s.length % 4));
    const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + pad);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  };
  let focusSequence = 0;
  const pushClientId = "ph-" + Math.random().toString(36).slice(2, 10);
  window.__OMHER_PUSH__ = {
    supported: () => typeof navigator !== "undefined" && "serviceWorker" in navigator && "PushManager" in window,
    async health() {
      const data = await pushApi("/api/push/health");
      if (this.supported()) {
        try {
          const reg = await navigator.serviceWorker.getRegistration();
          const sub = await reg?.pushManager?.getSubscription();
          data.health.local = !!sub;
          if (sub) {
            const status = await pushApi("/api/push/registered", "POST", sub.toJSON());
            data.health.registered = status.registered === true;
            data.health.details = status.details === true;
            data.health.deviceRevision = status.deviceRevision;
          }
        } catch { data.health.registered = false; }
      }
      return data;
    },
    prefs: () => pushApi("/api/push/prefs"),
    savePrefs: (patch) => pushApi("/api/push/prefs", "POST", patch),
    test: () => pushApi("/api/push/test", "POST", {}),
    focus: (state) => {
      const headers = { "X-Omher-Token": TOKEN, "Content-Type": "application/json" };
      return fetch("/api/push/focus", {
        method: "POST",
        headers,
        credentials: "include",
        keepalive: true,
        redirect: "error",
        body: JSON.stringify({ ...state, clientId: pushClientId, sequence: ++focusSequence }),
      }).catch(() => null);
    },
    async setDeviceDetails(details, deviceRevision) {
      const reg = await navigator.serviceWorker.getRegistration();
      const sub = await reg?.pushManager?.getSubscription();
      if (!sub || !deviceRevision) throw new Error("push_not_ready");
      return pushApi("/api/push/details", "POST", { ...sub.toJSON(), details, deviceRevision });
    },
    async subscribe(lang) {
      if (!this.supported()) throw new Error("push not supported");
      const { publicKey } = await pushApi("/api/push/vapid");
      const reg = await navigator.serviceWorker.getRegistration();
      if (!reg?.active || !reg.pushManager) throw new Error("push_not_ready");
      const appKey = b64urlToU8(publicKey);
      let sub = await reg.pushManager.getSubscription();
      if (!sub) {
        sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: appKey });
      }
      const sendSub = (s) => {
        const json = s.toJSON();
        return pushApi("/api/push/subscribe", "POST", { endpoint: json.endpoint, keys: json.keys, lang });
      };
      try {
        return await sendSub(sub);
      } catch (err) {
        if (err?.status === 409 && err?.code === "retired_endpoint") {
          if (!await sub.unsubscribe() && await reg.pushManager.getSubscription()) throw new Error("push_unconfirmed");
          sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: appKey });
          return sendSub(sub);
        }
        throw err;
      }
    },
    async unsubscribe() {
      if (!this.supported()) return { ok: true };
      const reg = await navigator.serviceWorker.getRegistration();
      const sub = await reg?.pushManager?.getSubscription();
      if (!sub) return { ok: true };
      const [server, local] = await Promise.allSettled([
        pushApi("/api/push/unsubscribe", "POST", { endpoint: sub.endpoint, retire: true }),
        sub.unsubscribe(),
      ]);
      if (server.status === "rejected") throw server.reason;
      if (local.status === "rejected" || (!local.value && await reg.pushManager.getSubscription())) throw new Error("push_unconfirmed");
      return server.value;
    },
  };
  const listDirs = async (dir, hidden) => {
    const q = new URLSearchParams({ path: dir || "" });
    if (hidden) q.set("hidden", "1");
    const r = await fetch("/api/dirs?" + q, { headers: { "X-Omher-Token": TOKEN }, redirect: "error" });
    const body = await r.json();
    if (!r.ok) throw new Error(body?.error);
    if (typeof body?.path !== "string" || !body.path || !Array.isArray(body.dirs) ||
        !body.dirs.every((name) => typeof name === "string" && name)) throw new Error("invalid folder listing");
    return body;
  };

  // A folder picker over the page, for the dialog plugin's `open` with `directory`: it browses the
  // server's folders and resolves the chosen path, or null when cancelled. In a shadow root, so the
  // page's styles and the picker's do not meet.
  const pickFolder = (start, title) =>
    new Promise((resolve) => {
      const txt = PICKER_TXT[langKey()];
      const host = document.createElement("div");
      host.dataset.omherPicker = "";
      const root = host.attachShadow({ mode: "open" });
      // The desktop's sheet (pages.css .pl-sheet) at a phone's size, in the app's own tokens: custom properties
      // reach into a shadow root, so the picker follows the theme and the colour set on <html> with no look of its own.
      root.innerHTML = `<style>
        :host { all: initial; color-scheme: inherit; }
        .scrim { position: fixed; inset: 0; z-index: 2147483647; display: grid; place-items: center; background: var(--scrim);
          box-sizing: border-box; padding: env(safe-area-inset-top, 0px) env(safe-area-inset-right, 0px)
            env(safe-area-inset-bottom, 0px) env(safe-area-inset-left, 0px);
          font: var(--fs-sm)/1.4 var(--font); color: var(--ink); }
        .sheet { box-sizing: border-box; width: min(480px, calc(100vw - 24px)); max-height: min(85dvh, 100%); display: flex; flex-direction: column; overflow-y: auto; overscroll-behavior: contain;
          gap: 12px; padding: 18px 16px max(16px, env(safe-area-inset-bottom, 0px)); background: var(--pop); color: var(--ink); border: 1px solid var(--line);
          border-radius: var(--r-6, 20px); box-shadow: var(--shadow-modal, var(--shadow-pop)); overflow-wrap: anywhere; word-break: keep-all; font-variant-numeric: tabular-nums; }
        h2 { margin: 0; font-size: var(--fs-md); font-weight: 650; color: var(--ink); }
        .path { font: var(--fs-xs)/1.4 var(--mono); word-break: break-all; color: var(--quiet); max-height: 15dvh; overflow-y: auto; flex-shrink: 0; }
        ul { list-style: none; margin: 0; padding: 0; overflow: auto; flex: 1 1 auto; min-height: 44px; border-top: 1px solid var(--line); }
        ul:empty { display: none; }
        @media (max-height: 440px) {
          .sheet { max-height: 100%; gap: 6px; padding-block: 8px; }
        }
        li button { all: unset; box-sizing: border-box; display: flex; align-items: center; width: 100%; min-height: 44px; padding: 0 8px;
          border-bottom: 1px solid var(--line-soft); color: var(--ink); cursor: pointer; }
        li button:active { background: var(--raise); }
        :focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
        .row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
        .row button { font: inherit; height: 44px; padding: 0 var(--ctl-x-lg); border: 0; border-radius: var(--r-2);
          background: none; box-shadow: inset 0 0 0 1px var(--line); color: var(--ink); cursor: pointer; }
        .row button:active:not(:disabled) { background: var(--raise); }
        .row button:disabled { color: var(--disabled-ink); cursor: default; }
        .row .primary { font-weight: 600; margin-left: auto; }
        .row .primary:not(:disabled) { background: var(--ink); box-shadow: none; color: var(--bg); }
        .note { color: var(--quiet); min-height: 1em; }
        .note[data-error] { color: var(--danger); }
        .note:empty { display: none; }
        label { display: flex; align-items: center; min-height: 44px; gap: 6px; color: var(--quiet); cursor: pointer; }
        .hidden { accent-color: var(--accent); width: 16px; height: 16px; margin: 0; cursor: pointer; }
      </style>
      <div class="scrim"><div class="sheet" role="dialog" aria-modal="true" aria-labelledby="t">
        <h2 id="t" tabindex="-1"></h2><div class="path" aria-live="polite"></div>
        <div class="row"><button class="up" type="button">${txt.up}</button><button class="home" type="button">${txt.home}</button>
          <label><input class="hidden" type="checkbox"> ${txt.hidden}</label></div>
        <ul></ul><div class="note" role="status"></div>
        <div class="row"><button class="cancel" type="button">${txt.cancel}</button><button class="primary choose" type="button">${txt.choose}</button></div>
      </div></div>`;
      const $ = (s) => root.querySelector(s);
      $("#t").textContent = title || txt.title;
      const opener = document.activeElement;
      const choose = $(".choose");
      const note = $(".note");
      // Only a fully rendered listing has a selectable path. Closing invalidates every pending read.
      let current;
      const finish = (value) => {
        if (!current) return;
        current = null;
        document.removeEventListener("keydown", onKey, true);
        host.remove();
        try { opener?.focus?.(); } catch {}
        resolve(value);
      };
      const onKey = (e) => {
        if (e.key === "Escape" && !e.isComposing) {
          e.stopPropagation();
          finish(null);
        }
        if (e.key !== "Tab" || e.altKey || e.ctrlKey || e.metaKey) return;
        const first = $(".up").disabled ? $(".home") : $(".up");
        const last = choose.disabled ? $(".cancel") : choose;
        const focused = root.activeElement;
        if (!focused || focused === $("#t") || focused === (e.shiftKey ? first : last)) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
        }
      };
      const show = async (dir, initial = false) => {
        if (current === null) return;
        const request = { dir };
        current = request;
        choose.disabled = true;
        delete note.dataset.error;
        note.textContent = txt.loading;
        try {
          const r = await listDirs(dir, $(".hidden").checked);
          if (current !== request) return;
          $(".path").textContent = r.path;
          $(".up").disabled = !r.parent;
          $(".up").onclick = () => r.parent && show(r.parent);
          const ul = $("ul");
          ul.replaceChildren(...r.dirs.map((name) => {
            const li = document.createElement("li");
            const b = document.createElement("button");
            b.type = "button";
            b.textContent = name;
            b.onclick = () => show(r.path.replace(/\/$/, "") + "/" + name);
            li.append(b);
            return li;
          }));
          note.textContent = r.dirs.length ? "" : txt.empty;
          request.path = r.path;
          choose.disabled = false;
          // Replacing a directory button can leave focus on the page behind the dialog.
          if (!root.activeElement) $("#t").focus({ preventScroll: true });
        } catch (e) {
          if (current !== request) return;
          if (initial && dir) return show("");
          note.dataset.error = "";
          switch (e?.message) {
            case "no such folder": note.textContent = txt.missing; break;
            case "not allowed": note.textContent = txt.denied; break;
            case "not a folder": note.textContent = txt.notFolder; break;
            default: note.textContent = txt.readErr;
          }
        }
      };
      $(".up").disabled = true;
      $(".home").onclick = () => show("");
      $(".hidden").onchange = () => current && show(current.path ?? current.dir);
      $(".cancel").onclick = () => finish(null);
      choose.onclick = () => current?.path && finish(current.path);
      const stop = (e) => e.stopPropagation();
      $(".scrim").addEventListener("mousedown", stop);
      $(".scrim").addEventListener("pointerdown", stop);
      $(".scrim").onclick = (e) => { if (e.target === $(".scrim")) finish(null); };
      document.addEventListener("keydown", onKey, true);
      document.body.append(host);
      show(start, true);
      $("#t").focus();
    });

  // Commands whose effect would land on the server's screen or the server's process, not the phone.
  // Each answers here instead of running on the server; wire.js's PHONE_LOCAL lists them for the relay and
  // host.js, which refuse them from a phone. See OMHER-BOUNDARY's remote web rule.
  const notHere = (en, ko, ja, zh) => () => {
    const lang = langKey();
    return Promise.reject(UNSUPPORTED[lang]({ en, ko, ja, zh }[lang]));
  };
  const LOCAL = {
    // The page reaches the bridge through this origin; the server adds the bridge's token.
    bridge_url: () => Promise.resolve(window.__OMHER_REMOTE_BRIDGE__),
    // A link to open belongs to the phone's browser.
    open_external: (args) => {
      const raw = typeof args?.url === "string" ? args.url.trim() : "";
      if (raw) {
        try {
          const u = new URL(raw);
          const web = /^https?:\/\//i.test(raw);
          const mail = /^mailto:(?!\/\/)/i.test(raw);
          if ((web || mail) && !u.username && !u.password && !/[\r\n\t]/.test(raw)) {
            window.open(u.href, "_blank", "noopener");
          }
        } catch { /* ignore malformed URL */ }
      }
      return Promise.resolve(null);
    },
    // The phone's tab is not the server's window: closing it is the browser's to do. Whether the close
    // hides to the tray, and the tray menu's words, are the server's window's (none of them is a phone's).
    window_close: () => Promise.resolve(null),
    window_prefs: () => Promise.resolve(null),
    asks_badge: () => Promise.resolve(null),
    power_busy: () => Promise.resolve(null),
    autostart_set: notHere("Changing launch at login", "로그인 시 자동 실행 변경", "ログイン時の自動起動変更", "更改登录时自动启动"),
    web_preview: () => Promise.resolve(null),
    // A dialog would open on the server's screen and wait there forever. Picking a folder (all the page
    // asks of it) browses the server's folders here instead; picking files is not offered.
    "plugin:dialog|open": (args) => {
      const o = args?.options || {};
      if (!o.directory || o.multiple) return Promise.resolve(null);
      return pickFolder(o.defaultPath || "", o.title);
    },
    "plugin:dialog|save": () => Promise.resolve(null),
    "plugin:dialog|message": () => Promise.resolve(null), // ask and confirm read null as No
    // The page stops every terminal and agent at start, because on the desktop a reload owns them all.
    // Here they belong to the server and every phone watching it: a phone opening or reloading the
    // page must not end an agent's run.
    session_close_all: () => Promise.resolve(null),
    chat_close_all: () => Promise.resolve(null),
    // Each phone clears the server's per-terminal files it does not list itself. Another phone's
    // terminals are not in that list, so the clearing would remove their files.
    term_share_prune: () => Promise.resolve(null),
    term_history_prune: () => Promise.resolve(null),
    session_files_prune: () => Promise.resolve(null),
    // Notifications show on the phone: the plugin's send and request use the page's own Notification,
    // and it asks this only while the phone's permission is still "default", which is not granted.
    "plugin:notification|is_permission_granted": () => Promise.resolve(false),
    // The phone checks only omher's own server-configured feed (/api/update) and stays in manual
    // update mode so it never downloads or restarts the server binary from a phone.
    update_mode: () => Promise.resolve("manual"),
    update_download: notHere("Downloading an update", "업데이트 다운로드", "アップデートのダウンロード", "下载更新"),
    update_cancel: notHere("Cancelling an update", "업데이트 취소", "アップデートのキャンセル", "取消更新"),
    update_held: () => Promise.resolve(null),
    update_failed: () => Promise.resolve(null),
    session_end_saved: () => Promise.resolve(null),
    "plugin:updater|check": async () => {
      if (window.__OMHER_UPDATE_CHANNEL__ !== true) return null;
      const r = await fetch("/api/update", { headers: { "X-Omher-Token": TOKEN }, redirect: "error" });
      if (!r.ok) throw new Error("Update feed unavailable");
      const body = await r.json();
      if (body?.update === null) return null;
      const version = body?.update?.version;
      if (typeof version !== "string" || !version) throw new Error("Invalid update feed");
      return { version, rid: 0 };
    },
    // Restarting or updating the server's app ends every phone's session.
    "plugin:process|restart": notHere("Restarting the app", "앱 다시 시작", "アプリの再起動", "重启应用"),
    "plugin:process|exit": notHere("Quitting the app", "앱 종료", "アプリの終了", "退出应用"),
    update_install: notHere("Installing an update", "업데이트 설치", "アップデートのインストール", "安装更新"),
    update_at_quit: notHere("Installing an update", "업데이트 설치", "アップデートのインストール", "安装更新"), // at the server app's quit; the page ignores the refusal
    // Each opens a window, a file manager or a terminal on the server's desktop.
    open_media: notHere("Opening a file in another app", "다른 앱에서 파일 열기", "他のアプリでファイルを開く操作", "用其他应用打开文件"),
    term_path_open: notHere("Opening a path in another app", "다른 앱에서 경로 열기", "他のアプリでパスを開く操作", "用其他应用打开路径"),
    session_reveal: notHere("Showing a folder in the file manager", "파일 관리자에서 폴더 보기", "ファイルマネージャーでのフォルダの表示", "在文件管理器中显示文件夹"),
    session_open_terminal: notHere("Opening the system terminal", "시스템 터미널 열기", "システムターミナルの起動", "打开系统终端"),
    open_hermes_auth: notHere("Adding a key in the system terminal", "시스템 터미널에서 키 추가", "システムターミナルでのキーの追加", "在系统终端中添加密钥"),
    open_hermes_sign_in: notHere("Signing in from the system terminal", "시스템 터미널에서 로그인", "システムターミナルからのログイン", "从系统终端登录"),
    open_hermes_gateway_setup: notHere("Connecting a messenger in the system terminal", "시스템 터미널에서 메신저 연결", "システムターミナルでのメッセンジャーの接続", "在系统终端中连接即时通讯应用"),
    hermes_pool_add: notHere("Adding a login in the system terminal", "시스템 터미널에서 로그인 추가", "システムターミナルでのログイン情報の追加", "在系统终端中添加登录信息"),
    hermes_pool_reset: notHere("Resetting a login in the system terminal", "시스템 터미널에서 로그인 초기화", "システムターミナルでのログイン情報のリセット", "在系统终端中重置登录信息"),
    hermes_pool_remove: notHere("Removing a login in the system terminal", "시스템 터미널에서 로그인 제거", "システムターミナルでのログイン情報の削除", "在系统终端中移除登录信息"),
    forward_open: notHere("Opening a forwarded port", "포트 포워딩 열기", "転送されたポートを開く操作", "打开已转发的端口"),
    user_device_set_mode: notHere("Changing local device bridge mode", "로컬 기기 브리지 모드 변경", "ローカルデバイスブリッジ設定の変更", "更改本地设备桥接模式"),
    user_device_mint_grant: notHere("Granting local device access", "로컬 기기 접근 권한 부여", "ローカルデバイス権限の付与", "授予本地设备访问权限"),
    user_device_exec: notHere("Running local device commands", "로컬 기기 명령 실행", "ローカルデバイスコマンドの実行", "运行本地设备命令"),
    user_device_cancel: notHere("Cancelling local device commands", "로컬 기기 명령 취소", "ローカルデバイスコマンドのキャンセル", "取消本地设备命令"),
    user_device_release: notHere("Releasing local device session", "로컬 기기 세션 해제", "ローカルデバイスセッションの解放", "释放本地设备会话"),
    user_device_revoke_all: notHere("Revoking local device grants", "로컬 기기 권한 전체 해제", "ローカルデバイス権限の一括取り消し", "撤销所有本地设备权限"),
    // The picture behind the terminals is this server's own (rule 120); the page offers no picture on a phone.
    term_themes_read: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    term_theme_save: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    term_theme_picture: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    term_theme_pick_picture: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    term_theme_put_picture: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    term_theme_choice: notHere("Terminal themes kept as files", "파일로 저장한 터미널 테마", "ファイルに保存したターミナルのテーマ", "以文件保存的终端主题"),
    // Mobile remote web preview: authenticates against this server's loopback-only /api/preview/session reverse proxy.
    preview_proxy_start: async (args) => {
      const port = Number(args?.port);
      if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("invalid port");
      const r = await fetch("/api/preview/session", {
        signal: globalThis.AbortSignal?.timeout?.(15_000),
        method: "POST",
        credentials: "include",
        redirect: "error",
        headers: { "Content-Type": "application/json", "X-Omher-Token": TOKEN },
        body: JSON.stringify({ port }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || typeof data.url !== "string") throw new Error(data.error || `HTTP ${r.status}`);
      if (typeof data.token === "string") {
        if (!previewTokens.has(port)) previewTokens.set(port, new Set());
        previewTokens.get(port).add(data.token);
      }
      return { url: new URL(data.url, location.origin).toString(), sandbox: true };
    },
    preview_proxy_stop: async (args) => {
      const port = Number(args?.port);
      const tokens = [...(previewTokens.get(port) ?? [])];
      if (!tokens.length) return null; // nothing this page started
      previewTokens.delete(port);
      await fetch("/api/preview/stop", {
        signal: globalThis.AbortSignal?.timeout?.(5_000),
        method: "POST",
        credentials: "include",
        redirect: "error",
        headers: { "Content-Type": "application/json", "X-Omher-Token": TOKEN },
        body: JSON.stringify({ port, tokens }),
      }).catch(() => {});
      return null;
    },
  };
  // A remote_check link (another server's bridge, on this server's loopback) is reached through
  // /bridge too, by its port; the server joins only links its app made.
  const viaBridge = (url) => {
    const port = new URL(url).port;
    const base = new URL(window.__OMHER_REMOTE_BRIDGE__);
    base.searchParams.set("link", port);
    return base.href;
  };
  // A copy as JSON would carry it (dropping functions and undefined), then encoded for the wire.
  const plain = (v) => enc(JSON.parse(JSON.stringify(v)));

  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: "main" }, currentWebview: { windowLabel: "main", label: "main" } },
    plugins: {},
    transformCallback(fn, once = false) {
      const id = nextId++;
      callbacks.set(id, { fn, once });
      return id;
    },
    unregisterCallback(id) {
      callbacks.delete(id);
      const chat = chatCallbacks.get(id);
      if (chat) forgetChat(chat);
      unwatchCb(id);
      if (state === "up" && box.ws?.readyState === 1) box.ws.send(JSON.stringify({ t: "unreg", cb: id }));
    },
    convertFileSrc(path, protocol = "asset") {
      return `${protocol}://localhost/${encodeURIComponent(path)}`;
    },
    invoke(cmd, args = {}, options) {
      // wire.js's PHONE_LOCAL is the one list of what never runs on the server; LOCAL holds this phone's
      // answer to each (a test keeps the two the same), and one without an answer is refused here.
      if (!phoneMayRun(cmd)) return typeof cmd === "string" && Object.hasOwn(LOCAL, cmd) ? LOCAL[cmd](args) : Promise.reject(notFromPhone(cmd));
      const headers = options?.headers instanceof Headers ? Object.fromEntries(options.headers) : options?.headers;
      // A server terminal's row joins it through host.js, after the output it kept; any other kept row
      // is the shell's own (rule 69).
      if (cmd === "kept_attach" && keptLinks.has(args.link)) return request("remote_attach", plain({ link: args.link, onData: args.onData, onExit: args.onExit }), headers);
      if (cmd === "remote_check" || cmd === "peers_check") return request(cmd, plain(args), headers).then((r) => ({ ...r, url: viaBridge(r.url) }));
      if (cmd === "plugin:event|listen" && typeof args.handler === "number") {
        const key = nextSub++;
        const sub = { key, event: args.event, target: args.target, handler: args.handler, confirmed: false };
        subs.set(key, sub);
        const callback = callbacks.get(sub.handler);
        if (callback) callback.subscription = sub;
        return subscribe(sub, headers).catch((err) => {
          if (subs.get(key) === sub) subs.delete(key);
          if (callback?.subscription === sub) window.__TAURI_INTERNALS__.unregisterCallback(sub.handler);
          throw err;
        });
      }
      if (cmd === "plugin:event|unlisten") {
        const sub = subs.get(args.eventId);
        if (!sub || sub.event !== args.event) return Promise.resolve(null);
        subs.delete(sub.key);
        if (callbacks.get(sub.handler)?.subscription === sub) window.__TAURI_INTERNALS__.unregisterCallback(sub.handler);
        if (sub.eventId === undefined || sub.epoch !== connEpoch) return Promise.resolve(null);
        return request(cmd, { event: sub.event, eventId: sub.eventId }, headers);
      }
      const body = args instanceof ArrayBuffer || ArrayBuffer.isView(args) ? enc(args) : plain(args);
      return request(cmd, body, headers);
    },
  };
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = {
    unregisterListener(event, key) {
      const sub = subs.get(key);
      if (sub && sub.event === event) window.__TAURI_INTERNALS__.unregisterCallback(sub.handler);
    },
  };
})();
