// The phone's stand-in for Tauri in remote web mode. The web server puts wire.js and this file at the
// top of the page (src/phone), with `window.__OMHER_RELAY__` set to the relay URL and
// `window.__OMHER_PHONE_TOKEN__` to the phone token (an older page carries the token in the relay URL
// instead). It defines `__TAURI_INTERNALS__`: the few commands a phone may send (wire.js PHONE_COMMANDS) run
// on the server's app, a few more are answered here, and every other one is refused.
(() => {
  const RELAY = window.__OMHER_RELAY__;
  if (window.__TAURI_INTERNALS__ || !RELAY) return;
  const { enc, dec, connect, authProtocols, phoneMayRun, notFromPhone } = OmherWire;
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

  const callbacks = new Map();
  const pending = new Map(); // request id -> { resolve, reject }
  // "unknown": connected, host state not heard yet; "up"; "down".
  let state = "unknown";
  let hostGen = 0; // the host generation the relay announced; every request carries it
  const queue = []; // requests made while "unknown"
  let nextId = 1;
  // The server-side callbacks are gone (relay or host went away) until the next "up".
  let stale = false;
  const announce = (type, detail) => {
    if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent(type, { detail }));
    }
  };
  const lostHost = (next, message) => {
    state = next;
    stale = true;
    queue.length = 0;
    for (const id of [...pending.keys()]) reject(id, message);
    announce("omher-relay-down");
  };
  const reject = (id, why) => {
    const q = pending.get(id);
    pending.delete(id);
    q?.reject(why);
  };
  // Sends a request, or refuses it when the socket is not open after all.
  const transmit = (msg) => {
    if (!pending.has(msg.id)) return;
    if (box.ws?.readyState !== 1) return reject(msg.id, "relay disconnected");
    try {
      box.ws.send(JSON.stringify({ ...msg, gen: hostGen }));
    } catch {
      reject(msg.id, "relay disconnected");
    }
  };
  const request = (cmd, args) => {
    if (pending.size >= 1024) return Promise.reject("too many pending requests");
    const id = nextId++;
    const msg = { t: "inv", id, cmd, args };
    const done = new Promise((resolve, rej) => pending.set(id, { resolve, reject: rej }));
    if (state === "up") transmit(msg);
    else if (state === "unknown" && !stale && queue.length < 256) queue.push(msg);
    else if (state === "down") reject(id, "no host");
    else reject(id, stale ? "relay disconnected" : "too many pending requests");
    return done;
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

  const deliverMessage = (m) => {
    if (m.t === "host") {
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
        announce("omher-relay-restored");
      }
    } else if (state !== "up") {
      return;
    } else if (m.t === "res") {
      const q = pending.get(m.id);
      pending.delete(m.id);
      if (!q) return;
      if ("err" in m) q.reject(dec(m.err));
      else q.resolve(dec(m.ok));
    } else if (m.t === "cb") {
      const c = callbacks.get(m.cb);
      if (!c) return;
      if (c.once) callbacks.delete(m.cb);
      c.fn(dec(m.msg));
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

  const box = connect(relayAs("phone"), {
    onMessage: (m) => {
      if (signInEl) signInHint(false);
      deliverMessage(m);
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
    return ["en", "ko", "ja", "zh"].includes(base) ? base : "en";
  };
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

  // What the page asks that is answered on the phone and never reaches the server.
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
    // A dialog would open on the server's screen and wait there forever: nothing chosen, and "No".
    "plugin:dialog|open": () => Promise.resolve(null),
    "plugin:dialog|save": () => Promise.resolve(null),
    "plugin:dialog|message": () => Promise.resolve(null),
    // Notifications show on the phone: the plugin's send and request use the page's own Notification,
    // and it asks this only while the phone's permission is still "default", which is not granted.
    "plugin:notification|is_permission_granted": () => Promise.resolve(false),
    // The server app's own events (a terminal's output among them) are not a phone's to hear: a listener
    // is accepted and never called.
    "plugin:event|listen": () => Promise.resolve(nextId++),
    "plugin:event|unlisten": () => Promise.resolve(null),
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
      if (callbacks.delete(id) && state === "up" && box.ws?.readyState === 1) box.ws.send(JSON.stringify({ t: "unreg", cb: id }));
    },
    convertFileSrc(path, protocol = "asset") {
      return `${protocol}://localhost/${encodeURIComponent(path)}`;
    },
    invoke(cmd, args = {}) {
      if (typeof cmd === "string" && Object.hasOwn(LOCAL, cmd)) return LOCAL[cmd](args);
      return phoneMayRun(cmd) ? request(cmd, plain(args)) : Promise.reject(notFromPhone(cmd));
    },
  };
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener() {} };
})();
