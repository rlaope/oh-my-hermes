// Shared by host.js and phone.js. Each runs as a classic script concatenated after this one (the
// webview's initialization script and the phone page cannot import), so this file only defines
// `OmherWire` and nothing else.
// eslint-disable-next-line no-unused-vars
const OmherWire = (() => {
  const b64 = (u8) => {
    let s = "";
    for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    return btoa(s);
  };
  const unb64 = (s) => {
    const b = atob(s);
    const u = new Uint8Array(b.length);
    for (let i = 0; i < b.length; i++) u[i] = b.charCodeAt(i);
    return u.buffer;
  };

  // JSON carries no bytes: an ArrayBuffer or typed array travels as `{__b64}` and comes back an ArrayBuffer.
  const enc = (v) => {
    if (v instanceof ArrayBuffer) return { __b64: b64(new Uint8Array(v)) };
    if (ArrayBuffer.isView(v)) return { __b64: b64(new Uint8Array(v.buffer, v.byteOffset, v.byteLength)) };
    if (Array.isArray(v)) return v.map(enc);
    if (v && typeof v === "object") {
      const o = {};
      for (const k in v) o[k] = enc(v[k]);
      return o;
    }
    return v;
  };
  const dec = (v) => {
    if (Array.isArray(v)) return v.map(dec);
    if (v && typeof v === "object") {
      if (typeof v.__b64 === "string") return unb64(v.__b64);
      const o = {};
      for (const k in v) o[k] = dec(v[k]);
      return o;
    }
    return v;
  };

  const parse = (data) => {
    try {
      const m = JSON.parse(data);
      return m && typeof m === "object" ? m : null;
    } catch {
      return null;
    }
  };

  // How long to wait before opening again after `fails` sockets in a row ended without opening (or the one that
  // opened ended): doubling from RETRY_MIN_MS up to RETRY_MAX_MS, each wait a random point in its upper half so
  // phones that lost the server together do not all come back at once.
  const RETRY_MIN_MS = 1000;
  const RETRY_MAX_MS = 30000;
  const retryDelay = (fails) => {
    const base = Math.min(RETRY_MAX_MS, RETRY_MIN_MS * 2 ** Math.min(15, Math.max(0, fails - 1)));
    return Math.round(base / 2 + (Math.random() * base) / 2);
  };

  // Opens `url` and opens it again after it ends, sooner after one that had opened. A socket ends on its first
  // `error` or `close`: a browser fires both, but Node's WebSocket fires only `error` for a refused connection
  // and stays CONNECTING. `onDown(fails)` runs once per ended socket with the count of ends since one last
  // opened, and an ended socket's handlers are removed so nothing it still delivers can reach the state of the
  // socket that replaced it.
  const connect = (url, { onMessage, onDown }) => {
    const box = { ws: null };
    let fails = 0;
    const open = () => {
      const ws = new WebSocket(url);
      box.ws = ws;
      ws.addEventListener("open", () => { fails = 0; });
      const end = () => {
        ws.onmessage = ws.onerror = ws.onclose = null;
        try { ws.close(); } catch { /* already closing */ }
        fails += 1;
        onDown(fails);
        setTimeout(open, retryDelay(fails));
      };
      ws.onmessage = (e) => {
        const m = parse(e.data);
        if (m) onMessage(m);
      };
      ws.onerror = end;
      ws.onclose = end;
    };
    open();
    return box;
  };

  // host.js's answer to a phone joining a terminal it no longer has (ended long ago, or another app's).
  const GONE = "no terminal was kept for that row";

  // The WebSocket subprotocols a phone page offers to its own server's /relay and /bridge: "omher", which the
  // server's 101 names, and its token as `omher.auth.<base64url>`, so the token rides in no URL.
  const authProtocols = (token) => ["omher", "omher.auth." + btoa(token).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")];

  // The Tauri commands a phone never runs on the server: kept byte-aligned with remote/phone-local.json (pinned by
  // remote/scripts.test.mjs and tests/test_omher_boundary.py). phone.js answers each locally, relay.mjs reads
  // phone-local.json directly (no node:vm), host.js refuses each here, and Rust lib.rs phone_gate refuses them too.
  const PHONE_LOCAL = Object.freeze([
    "bridge_url",
    "open_external",
    "window_close",
    "window_prefs",
    "asks_badge",
    "power_busy",
    "autostart_set",
    "web_preview",
    "plugin:dialog|open",
    "plugin:dialog|save",
    "plugin:dialog|message",
    "session_close_all",
    "chat_close_all",
    "term_share_prune",
    "term_history_prune",
    "session_files_prune",
    "plugin:notification|is_permission_granted",
    "update_mode",
    "plugin:updater|check",
    "plugin:process|restart",
    "plugin:process|exit",
    "update_download",
    "update_cancel",
    "update_held",
    "update_failed",
    "session_end_saved",
    "update_install",
    "update_at_quit",
    "open_media",
    "term_path_open",
    "session_reveal",
    "session_open_terminal",
    "open_hermes_auth",
    "open_hermes_sign_in",
    "open_hermes_gateway_setup",
    "hermes_pool_add",
    "hermes_pool_reset",
    "hermes_pool_remove",
    "forward_open",
    "preview_proxy_start",
    "preview_proxy_stop",
    "user_device_set_mode",
    "user_device_mint_grant",
    "user_device_exec",
    "user_device_cancel",
    "user_device_release",
    "user_device_revoke_all",
    "term_themes_read",
    "term_theme_save",
    "term_theme_picture",
    "term_theme_pick_picture",
    "term_theme_put_picture",
    "term_theme_choice",
  ]);
  // Whether a phone's request for `cmd` may reach Rust. Anything but a plain string is refused too: Tauri
  // builds the command's address from `${cmd}`, so ["bridge_url"] would run bridge_url.
  const phoneMayRun = (cmd) => typeof cmd === "string" && !PHONE_LOCAL.includes(cmd);
  // What the server answers a phone that sent a command it may not run.
  const notFromPhone = (cmd) => `${typeof cmd === "string" ? cmd : "that command"} is not available from a phone`;

  return { enc, dec, parse, connect, retryDelay, authProtocols, GONE, PHONE_LOCAL, phoneMayRun, notFromPhone };
})();
