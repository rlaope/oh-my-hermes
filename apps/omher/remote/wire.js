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

  // The WebSocket subprotocols a phone page offers to its own server's /relay and /bridge: "omher", which the
  // server's 101 names, and its token as `omher.auth.<base64url>`, so the token rides in no URL.
  const authProtocols = (token) => ["omher", "omher.auth." + btoa(token).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")];

  // The Tauri commands a phone may run on the server, and the web server's own (phone 0): copies of
  // remote/phone-allow.json, which remote/scripts.test.mjs holds equal. Every other command is refused.
  const PHONE_COMMANDS = Object.freeze(["bridge_status", "reading_positions_load", "reading_positions_save", "peers_list", "peers_watch"]);
  const SERVER_COMMANDS = Object.freeze(["bridge_url"]);
  // Anything but a plain string is refused too: Tauri builds the command's address from `${cmd}`, so
  // ["bridge_url"] would run bridge_url.
  const phoneMayRun = (cmd) => typeof cmd === "string" && PHONE_COMMANDS.includes(cmd);
  const serverMayRun = (cmd) => typeof cmd === "string" && SERVER_COMMANDS.includes(cmd);
  // What the server answers a phone that sent a command it may not run.
  const notFromPhone = (cmd) => `${typeof cmd === "string" ? cmd : "that command"} is not available from a phone`;

  return { enc, dec, parse, connect, retryDelay, authProtocols, PHONE_COMMANDS, SERVER_COMMANDS, phoneMayRun, serverMayRun, notFromPhone };
})();
