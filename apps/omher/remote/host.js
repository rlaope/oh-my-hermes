// The server webview's side of remote web mode. omher's shell adds wire.js and this file as the main
// window's initialization script, with `window.__OMHER_RELAY__` set to the relay URL that carries the
// host token. It runs the invokes a phone sends through the real `__TAURI_INTERNALS__`, except those wire.js
// lists in PHONE_LOCAL, and maps the phone's callback ids (channels, event handlers) to callbacks of this
// webview that send back.
(() => {
  const I = window.__TAURI_INTERNALS__;
  const RELAY = window.__OMHER_RELAY__;
  // The initialization script runs in every document of the window, about:blank included, whose
  // invokes Tauri refuses (its Origin is "null"). Only the host page joins the relay.
  if (!I || !RELAY || !location.pathname.endsWith("/remote-host.html")) return;
  const { enc, dec, connect, GONE, phoneMayRun, notFromPhone } = OmherWire;
  // The invoke headers omher's page sends (session_file_save's file target); any other header a phone names
  // never reaches Rust.
  const INVOKE_HEADERS = new Set(["x-session", "x-name"]);
  const invokeHeaders = (h) => {
    if (!h || typeof h !== "object" || Array.isArray(h)) return undefined;
    const out = {};
    for (const [k, v] of Object.entries(h)) {
      const name = k.toLowerCase();
      if (INVOKE_HEADERS.has(name) && typeof v === "string") out[name] = v;
    }
    return Object.keys(out).length ? out : undefined;
  };

  // Per phone: the callbacks made here for it and the Rust event listeners it holds, so both are
  // released when it leaves. p -> { cbs: Map<phone callback id, host callback id>, listens: Map<eventId, event> }
  const phones = new Map();
  const of = (p) => {
    if (!phones.has(p)) phones.set(p, { cbs: new Map(), listens: new Map(), chats: new Set() });
    return phones.get(p);
  };

  // The server's terminals, by session id. A terminal belongs to the server, not to the phone that
  // started it: every phone can list it (`remote_sessions`) and watch it (`remote_attach`), and it
  // keeps running when no phone does. Its output is credited back here as it arrives (session_ack,
  // FLOW_HIGH in sessions.rs), so no phone, or a slow one, ever stops its program; phones' own
  // session_ack for it are dropped. The last RING bytes stay for a phone that joins later, or that
  // comes back after its relay socket dropped: it joins again from the byte it reached. An ended
  // terminal stays, its end included, until FINISHED_KEPT newer ones ended, for a phone that was away.
  // Term: { id: session id or null while starting, info, cols, rows, ring: ArrayBuffer[], ringBytes,
  //   total: bytes of output ever, done, outEnded, exits: the exit channel's messages without their
  //   index, subs: Set<{ p, ph, gen, term, data, exit, next }> }; `next` is the index the phone's data Channel
  //   expects next (a Channel delivers in index order only, from 0); an exit message's index is its
  //   place in `exits`.
  const RING = 256 * 1024;
  const FINISHED_KEPT = 8;
  const terms = new Map();
  const finished = []; // ids of ended terminals still in `terms`, oldest first
  // The commands that start a terminal: what the listing says of it, from the args and the answer.
  // Only TERMINALS rows are listed; a bottom-panel shell (no link) is credited and watched, not listed.
  // A sign-in terminal is owned by its initiating channel, and is never listed.
  const TERM_STARTS = {
    gh_login_start: (_a, r) => ({ id: r?.id, agent: "shell", cwd: "~", listed: false }),
    session_start: (a, r) => ({ id: r, agent: a.agent, cwd: a.cwd, link: a.link, conv: a.sessionId || a.resume || null, listed: true }),
    shell_start: (a, r) => ({ id: r?.id, agent: "shell", cwd: r?.cwd || a.cwd, link: a.link, shell: a.shellId || null, listed: typeof a.link === "string" }),
    rterm_start: (a, r) => ({ id: r, agent: "@ssh", cwd: "~", link: a.link, on: a.on, listed: true }),
    // a row kept across an update (rule 69, macOS): its answer does not say which agent it runs
    kept_attach: (a, r) => ({ id: r?.id, agent: "shell", cwd: "~", link: a.link, listed: false }),
  };
  const CONV_CMDS = {
    claude: "claude_conversation",
    codex: "codex_conversation",
    agy: "agy_conversation",
    omo: "omo_conversation",
  };
  const LINK = /^[a-z2-7]{10}$/;
  const freshLink = () => {
    const b = crypto.getRandomValues(new Uint8Array(10));
    return Array.from(b, (x) => "abcdefghijklmnopqrstuvwxyz234567"[x & 31]).join("");
  };
  // This page's terminals only: session ids start again with a new app, so a phone coming back names
  // the page it watched from.
  const BOOT = freshLink();

  let box;
  const send = (o) => box.ws?.readyState === 1 && box.ws.send(JSON.stringify(o));
  // Rises on every relay disconnect: phone numbers restart then, so anything made for a phone of an
  // earlier connection must not reach whichever phone now has that number.
  let generation = 0;
  const alive = (s) => s.gen === generation && phones.get(s.p) === s.ph;
  const toData = (s, msg) => s.data !== null && alive(s) && send({ t: "cb", p: s.p, cb: s.data, msg: { ...msg, index: s.next++ } });
  const toExit = (s, index) => s.exit !== null && alive(s) && send({ t: "cb", p: s.p, cb: s.exit, msg: { ...s.term.exits[index], index } });
  // Tells phone p where its channels for `term` stand, so it can join again after its socket drops:
  // The phone needs the whole snapshot from at to through before accepting keys. Replies can overtake output.
  const tell = (s, at, exitNext) =>
    alive(s) && send({ t: "term", p: s.p, id: s.term.id, boot: BOOT, data: s.data, exit: s.exit, at, through: s.term.total, ended: s.term.done, next: s.next, exitNext });

  const ended = (term) => {
    if (term.done) return;
    term.done = true;
    if (term.id !== null) retire(term.id);
  };
  const retire = (id) => {
    finished.push(id);
    while (finished.length > FINISHED_KEPT) terms.delete(finished.shift());
  };
  const trimRing = (term) => {
    let count = 0;
    while (term.ringBytes > RING && count + 1 < term.ring.length) term.ringBytes -= term.ring[count++].byteLength;
    if (count) term.ring.splice(0, count);
  };
  // A program can update its window title while it still waits for the
  // same answer. Keep the claim through OSC 0/2, even across PTY chunks.
  const titleOutput = (term, buf) => {
    let step = term.titleStep;
    for (const byte of new Uint8Array(buf)) {
      if (step === 0 && byte === 27) step = 1;
      else if (step === 1 && byte === 93) step = 2;
      else if (step === 2 && (byte === 48 || byte === 50)) step = 3;
      else if (step === 3 && byte === 59) step = 4;
      else if (step === 4 && byte >= 32) continue;
      else if (step === 4 && byte === 7) step = 0;
      else if (step === 4 && byte === 27) step = 5;
      else if (step === 5 && byte === 92) step = 0;
      else return false;
    }
    term.titleStep = step;
    return true;
  };
  const onOutput = (term, outId, msg) => {
    if (msg && msg.end === true) {
      term.outEnded = true;
      ended(term);
      for (const s of term.subs) toData(s, { end: true });
      I.unregisterCallback(outId);
      return;
    }
    const buf = msg?.message;
    if (!(buf instanceof ArrayBuffer) || !buf.byteLength) return;
    term.ring.push(buf);
    term.ringBytes += buf.byteLength;
    if (term.inputAt === term.total && titleOutput(term, buf)) term.inputAt += buf.byteLength;
    term.total += buf.byteLength;
    // Before the id arrives the first viewer still needs every byte. Native FLOW_HIGH
    // limits this backlog because credit can only be returned with the id.
    if (term.id === null) return;
    trimRing(term);
    I.invoke("session_ack", { id: term.id, bytes: buf.byteLength }).catch(() => {});
    if (!term.subs.size) return;
    const message = enc(buf);
    for (const s of term.subs) toData(s, { message });
  };
  const onExit = (term, exitId, msg) => {
    const last = msg && msg.end === true;
    if (last) I.unregisterCallback(exitId);
    else ended(term);
    term.exits.push(last ? { end: true } : { message: enc(msg?.message) });
    for (const s of term.subs) toExit(s, term.exits.length - 1);
  };
  const chan = (v) => {
    const m = typeof v === "string" && /^__CHANNEL__:(\d+)$/.exec(v);
    if (!m) return null;
    const n = Number(m[1]);
    return Number.isSafeInteger(n) ? n : null;
  };
  const newSub = (p, ph, term, dataArg, exitArg, next) => ({ p, ph, gen: generation, term, data: chan(dataArg), exit: chan(exitArg), next });
  // Starts a terminal for phone p: its output and exit channels are this side's, and the phone is the
  // terminal's first watcher.
  const startTerm = async (p, ph, cmd, raw, reply) => {
    const { onData: _d, onExit: _e, ...rest } = raw;
    const restArgs = swapSlots(p, rest);
    const term = { id: null, info: null, cols: raw.cols ?? 80, rows: raw.rows ?? 24, ring: [], ringBytes: 0, total: 0, done: false, outEnded: false, exits: [], subs: new Set() };
    const sub = newSub(p, ph, term, raw.onData, raw.onExit, 0);
    const outId = I.transformCallback((msg) => onOutput(term, outId, msg), false);
    const exitId = I.transformCallback((msg) => onExit(term, exitId, msg), false);
    const args = { ...restArgs, onData: "__CHANNEL__:" + outId, onExit: "__CHANNEL__:" + exitId };
    let result;
    try {
      result = await I.invoke(cmd, args);
    } catch (err) {
      I.unregisterCallback(outId);
      I.unregisterCallback(exitId);
      throw err;
    }
    const { id, ...info } = TERM_STARTS[cmd](raw, result);
    if (typeof id === "number") {
      term.id = id;
      term.info = { ...info, link: LINK.test(info.link ?? "") ? info.link : freshLink(), startedAt: Date.now() };
      terms.set(id, term);
      if (term.done) retire(id);
      if (term.total) I.invoke("session_ack", { id, bytes: term.total }).catch(() => {});
      // A visible prompt must already be resumable if the phone loses signal at that instant.
      if (alive(sub)) {
        term.subs.add(sub);
        tell(sub, 0, 0);
        reply(result);
        for (const buf of term.ring) toData(sub, { message: enc(buf) });
        if (term.outEnded) toData(sub, { end: true });
        for (let i = 0; i < term.exits.length; i++) toExit(sub, i);
      }
      trimRing(term);
    } else reply(result);
  };
  // The bytes of `term`'s output from offset `from` on, as far as the ring still holds them.
  const since = (term, from) => {
    const out = new Uint8Array(term.total - from);
    let at = term.total - term.ringBytes;
    let o = 0;
    for (const b of term.ring) {
      const skip = Math.max(0, from - at);
      if (skip < b.byteLength) {
        out.set(new Uint8Array(b, skip), o);
        o += b.byteLength - skip;
      }
      at += b.byteLength;
    }
    return out.buffer;
  };
  const count = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : 0);
  // Phone p watches a terminal from now on. The page joins a listed one by `link`, after the output
  // kept so far. A phone whose relay socket dropped joins again the one it watched, by `boot` and `id`,
  // from the offset `at` its data channel reached (or the oldest byte kept, if the ring dropped that),
  // with its channels' next indexes, so nothing comes twice and its Channels go on in order.
  const attach = (p, ph, a, reply) => {
    const back = a.id !== undefined;
    const term = back
      ? a.boot === BOOT ? terms.get(a.id) : undefined
      : [...terms.values()].find((t) => !t.done && t.info.link === a.link);
    if (!term) throw GONE;
    const sub = newSub(p, ph, term, a.onData, a.onExit, back ? count(a.next) : 0);
    const oldest = term.total - term.ringBytes;
    const from = back ? Math.min(Math.max(count(a.at), oldest), term.total) : oldest;
    const exitNext = back ? Math.min(count(a.exitNext), term.exits.length) : 0;
    tell(sub, from, exitNext);
    reply({ id: term.id, cols: term.cols, rows: term.rows, started: term.info.startedAt });
    if (from < term.total) toData(sub, { message: enc(since(term, from)) });
    if (term.outEnded) toData(sub, { end: true });
    for (let i = exitNext; i < term.exits.length; i++) toExit(sub, i);
    term.subs.add(sub);
  };
  const listing = () =>
    [...terms.values()].filter((t) => !t.done && t.info.listed).map((t) => ({ id: t.id, ...t.info, cols: t.cols, rows: t.rows }));
  const refreshConvs = async () => {
    const active = [...terms.values()].filter((t) => !t.done && t.info.listed && Object.hasOwn(CONV_CMDS, t.info.agent));
    await Promise.all(
      active.map(async (t) => {
        try {
          const id = await I.invoke(CONV_CMDS[t.info.agent], { id: t.id });
          if (typeof id === "string" && id) t.info.conv = id;
        } catch { /* the listing keeps the last conversation id it knew */ }
      }),
    );
  };
  const unwatch = (p, cb) => {
    for (const term of terms.values()) {
      for (const s of term.subs) {
        if (s.p !== p) continue;
        if (cb === undefined) {
          term.subs.delete(s);
          continue;
        }
        if (s.data === cb) s.data = null;
        if (s.exit === cb) s.exit = null;
        if (s.data === null && s.exit === null) term.subs.delete(s);
      }
    }
  };

  // A chat is private to the tab that started it. Keep only a bounded tail in memory
  // for a brief network change. This is separate from the shared terminal listing.
  const chats = new Map();
  const detached = new Set();
  const recent = new Set();
  const chatTime = () => globalThis.performance?.now?.() ?? Date.now();
  const CHAT_KEEP_MS = 90_000;
  const CHAT_BYTES = 2 * 1024 * 1024;
  let keptBytes = 0;
  const releaseFrame = f => {
    if (!recent.delete(f)) return;
    f.chat.frames.delete(f.msg.index);
    f.chat.bytes -= f.size;
    keptBytes -= f.size;
  };
  const disposeChat = (c, stop) => {
    if (c.closed) return;
    c.closed = true;
    if (c.timer && typeof clearTimeout === "function") clearTimeout(c.timer);
    c.ph?.chats.delete(c);
    c.ph = null;
    detached.delete(c);
    if (c.id != null) chats.delete(c.key);
    if (!c.ended) I.unregisterCallback(c.channel);
    for (const f of c.frames.values()) releaseFrame(f);
    if (stop && !c.exited && c.id != null) I.invoke("chat_close", { id: c.id }).catch(() => {});
  };
  const detachChat = c => {
    if (c.id == null) return disposeChat(c, true);
    c.ph.chats.delete(c);
    c.ph = null;
    c.until = chatTime() + CHAT_KEEP_MS;
    // Silent children hold no frames. Bound their grace period pool separately,
    // evicting the oldest of this identity first, never a still-connected chat.
    detached.add(c);
    const sameOwner = [...detached].filter(d => d.owner === c.owner);
    if (sameOwner.length > 16) disposeChat(sameOwner[0], true);
    if (detached.size > 64) disposeChat(detached.values().next().value, true);
    const turn = c.turn;
    c.timer = setTimeout(() => {
      if (!c.ph && c.turn === turn) disposeChat(c, true);
    }, CHAT_KEEP_MS);
    c.timer?.unref?.();
  };
  const chatFrame = (c, msg) => {
    if (c.closed || c.ended || !Number.isSafeInteger(msg?.index) || msg.index < c.next || c.frames.has(msg.index)) return;
    // IPC can deliver a later short message before an earlier large message.
    const wire = enc(msg);
    const f = { chat: c, msg: wire, size: JSON.stringify(wire).length * 2 };
    c.bytes += f.size;
    keptBytes += f.size;
    c.frames.set(msg.index, f);
    recent.add(f);
    while (c.frames.has(c.next)) {
      const out = c.frames.get(c.next++).msg;
      if (out.message?.event === "exit") c.exited = true;
      if (out.end) {
        c.ended = true;
        I.unregisterCallback(c.channel);
      }
      if (c.ph && phones.get(c.p) === c.ph) send({ t: "cb", chat: true, p: c.p, cb: c.cb, msg: out });
      if (c.ended) break;
    }
    while (c.frames.size > 1024 || c.bytes > CHAT_BYTES || keptBytes > CHAT_BYTES * 8) {
      const oldest = (c.frames.size > 1024 || c.bytes > CHAT_BYTES ? c.frames : recent).values().next().value;
      const owner = oldest.chat;
      if (oldest.msg.index >= owner.next) {
        // An IPC gap already exceeds the entire buffer. Signal the gap at the next expected index.
        if (owner.ph) send({ t: "cb", chat: true, p: owner.p, cb: owner.cb, msg: { index: owner.next, message: { event: "exit", kind: "relay_lost" } } });
        disposeChat(owner, true);
      } else {
        releaseFrame(oldest);
      }
    }
  };
  const startChat = async (p, ph, args, owner) => {
    const cb = chan(args.onEvent);
    if (!Number.isSafeInteger(cb)) throw GONE;
    const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2, "0")).join("");
    const c = { p, ph, cb, key, owner, turn: 0, next: 0, frames: new Map(), bytes: 0 };
    c.channel = I.transformCallback(msg => chatFrame(c, msg), false);
    ph.chats.add(c);
    try {
      const id = await I.invoke("chat_start", { ...args, onEvent: "__CHANNEL__:" + c.channel });
      if (!Number.isSafeInteger(id)) throw GONE;
      if (c.closed) {
        if (!c.exited) I.invoke("chat_close", { id }).catch(() => {});
        throw GONE;
      }
      c.id = id;
      chats.set(c.key, c);
      return c;
    } catch (e) {
      disposeChat(c, true);
      throw e;
    }
  };
  // Only an in-memory key can reclaim a chat. A newer rejoin wins if the old
  // socket is still half open. An old disconnect must never detach the new owner.
  const attachChat = (p, ph, a, owner) => {
    const c = chats.get(a.key);
    const cb = chan(a.onEvent);
    if (!c || owner !== c.owner || a.id !== c.id || !Number.isSafeInteger(cb) || !Number.isSafeInteger(a.turn) || a.turn <= c.turn ||
        !Number.isSafeInteger(a.next) || a.next < 0 || a.next > c.next) throw GONE;
    if (!c.ph && chatTime() >= c.until) {
      disposeChat(c, true);
      throw GONE;
    }
    const events = [];
    for (let i = a.next; i < c.next; i++) {
      const f = c.frames.get(i);
      if (!f) {
        disposeChat(c, true);
        throw GONE;
      }
      events.push(f.msg);
    }
    if (c.timer && typeof clearTimeout === "function") clearTimeout(c.timer);
    c.ph?.chats.delete(c);
    detached.delete(c);
    Object.assign(c, { ph, p, cb, turn: a.turn });
    ph.chats.add(c);
    // One RPC reply carries the bounded prefix so a faster response cannot overtake the replay.
    return { id: c.id, events, next: c.next };
  };

  const forget = (p) => {
    const ph = phones.get(p);
    if (!ph) return;
    phones.delete(p);
    unwatch(p);
    for (const c of ph.chats) detachChat(c);
    for (const [eventId, event] of ph.listens) I.invoke("plugin:event|unlisten", { event, eventId }).catch(() => {});
    for (const id of ph.cbs.values()) I.unregisterCallback(id);
  };

  const bridge = (p, cb) => {
    const ph = of(p);
    if (!ph.cbs.has(cb)) {
      const gen = generation;
      const id = I.transformCallback((msg) => {
        if (gen === generation && phones.get(p) === ph) send({ t: "cb", p, cb, msg: enc(msg) });
      }, false);
      ph.cbs.set(cb, id);
    }
    return ph.cbs.get(cb);
  };
  const swap = (p, v) => {
    if (typeof v === "string" && v.startsWith("__CHANNEL__:")) return "__CHANNEL__:" + bridge(p, Number(v.slice(12)));
    if (Array.isArray(v)) return v.map((x) => swap(p, x));
    if (v && typeof v === "object" && !(v instanceof ArrayBuffer)) {
      const o = {};
      for (const k in v) o[k] = swap(p, v[k]);
      return o;
    }
    return v;
  };
  const CHANNEL_ARGS = ["onEvent", "onData", "onExit"];
  const swapSlots = (p, args) => {
    if (!args || typeof args !== "object" || Array.isArray(args) || args instanceof ArrayBuffer) return args;
    const found = [];
    for (const k of CHANNEL_ARGS) {
      if (!Object.hasOwn(args, k) || args[k] === undefined) continue;
      const cb = chan(args[k]);
      if (cb === null) throw "invalid channel";
      found.push([k, cb]);
    }
    if (!found.length) return args;
    const o = { ...args };
    for (const [k, cb] of found) o[k] = "__CHANNEL__:" + bridge(p, cb);
    return o;
  };

  const onMessage = async (m) => {
    if (m.t === "inv") {
      const ph = of(m.p);
      const gen = generation;
      const still = () => gen === generation && phones.get(m.p) === ph;
      try {
        // The relay refuses these from a phone already; this side refuses them too, so the rule rests on
        // neither the phone's script nor the relay alone. Phone 0 is the web server itself (bridge_url).
        if (m.p !== 0 && !phoneMayRun(m.cmd)) throw notFromPhone(m.cmd);
        let raw = dec(m.args) ?? {};
        if (m.p !== 0 && m.cmd === "plugin:event|unlisten" &&
            (!ph.listens.has(raw.eventId) || ph.listens.get(raw.eventId) !== raw.event)) throw GONE;
        const chatControl = m.p !== 0 && (m.cmd === "chat_input" || m.cmd === "chat_close");
        const chat = chatControl && [...ph.chats].find(c => c.id != null && c.id === raw.id);
        if (chatControl && (!chat || chat.exited || chat.ended)) throw GONE;
        if (m.p !== 0 && (m.cmd === "session_write" || m.cmd === "session_close" || m.cmd === "session_resize")) {
          const term = terms.get(raw.id);
          if (!term || term.done || ![...term.subs].some(s => s.ph === ph && alive(s) && s.data !== null)) throw GONE;
          if (m.cmd === "session_write") {
            if (raw.shield && (raw.boot !== BOOT || raw.at !== term.total || term.inputAt === term.total)) throw GONE;
            term.inputAt = term.total;
            term.titleStep = 0;
            raw = { id: term.id, data: raw.data };
          }
        }
        const termReply = value => {
          if (still()) send({ t: "res", p: m.p, id: m.id, ok: enc(value), terminal: true });
        };
        let result, resumeKey;
        let listening = false;
        let args = raw;
        if (m.cmd === "remote_sessions") {
          await refreshConvs();
          result = listing();
        }
        else if (m.cmd === "remote_attach") return attach(m.p, ph, raw, termReply);
        else if (m.cmd === "remote_chat_attach") result = attachChat(m.p, ph, raw, m.chatOwner);
        else if (m.cmd === "chat_start" && m.p !== 0) {
          const c = await startChat(m.p, ph, raw, m.chatOwner);
          result = c.id;
          resumeKey = c.key;
        }
        else if (chatControl) {
          // A string from the chat is data even if it happens to start with a channel prefix.
          if (m.cmd === "chat_close") disposeChat(chat, false);
          result = await I.invoke(m.cmd, raw);
        }
        else if (m.cmd === "session_ack" && terms.has(raw.id)) result = null;
        else if (Object.hasOwn(TERM_STARTS, m.cmd)) {
          if (chan(raw.onData) === null || chan(raw.onExit) === null) throw "invalid channel";
          return await startTerm(m.p, ph, m.cmd, raw, termReply);
        }
        else {
          args = typeof m.cmd === "string" && m.cmd.startsWith("plugin:") ? swap(m.p, raw) : swapSlots(m.p, raw);
          listening = m.cmd === "plugin:event|listen" && typeof args.handler === "number";
          if (listening) args = { ...args, handler: bridge(m.p, args.handler) };
          const headers = invokeHeaders(m.headers);
          result = await I.invoke(m.cmd, args, headers ? { headers } : undefined);
          if (m.cmd === "session_resize" && terms.has(args.id)) Object.assign(terms.get(args.id), { cols: args.cols, rows: args.rows });
          if (typeof result === "string" && result && terms.has(args.id)) {
            const term = terms.get(args.id);
            if (term.info && CONV_CMDS[term.info.agent] === m.cmd) term.info.conv = result;
          }
        }
        if (!still()) {
          // The phone left while Rust answered: nobody else will release this listener.
          if (listening) I.invoke("plugin:event|unlisten", { event: args.event, eventId: result }).catch(() => {});
          return;
        }
        if (listening) ph.listens.set(result, args.event);
        if (m.cmd === "plugin:event|unlisten") ph.listens.delete(args.eventId);
        const linkCheck = m.cmd === "remote_check" || m.cmd === "peers_check";
        send({ t: "res", p: m.p, id: m.id, ok: enc(result), ...(resumeKey ? { resumeKey } : {}), ...(linkCheck ? { linkCheck: true } : {}) });
      } catch (err) {
        if (still()) send({ t: "res", p: m.p, id: m.id, err: enc(err) });
      }
    } else if (m.t === "unreg") {
      unwatch(m.p, m.cb);
      for (const c of phones.get(m.p)?.chats ?? []) {
        if (c.cb === m.cb) disposeChat(c, true);
      }
      const cbs = phones.get(m.p)?.cbs;
      if (cbs?.has(m.cb)) {
        I.unregisterCallback(cbs.get(m.cb));
        cbs.delete(m.cb);
      }
    } else if (m.t === "gone") {
      // Only the phone's callbacks, listeners and watching go. Terminals it opened keep running, as
      // TERMINALS rows outlive a closed desktop window.
      forget(m.p);
    }
  };

  box = connect(RELAY + "&role=host", {
    onMessage,
    onDown: () => {
      generation++;
      for (const p of [...phones.keys()]) forget(p);
    },
  });
  window.__OMHER_RELAY_HOST__ = { phones, terms };
})();
