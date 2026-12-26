// The server webview's side of remote web mode. omher's shell adds wire.js and this file as the main
// window's initialization script, with `window.__OMHER_RELAY__` set to the relay URL that carries the
// host token. It runs the few invokes a phone may send (wire.js PHONE_COMMANDS) through the real
// `__TAURI_INTERNALS__` and sends each answer back. No command here takes a channel, so a phone makes no
// callback in this webview.
// It holds no terminal and starts none (docs/OMHER-BOUNDARY.md rule 113).
(() => {
  const I = window.__TAURI_INTERNALS__;
  const RELAY = window.__OMHER_RELAY__;
  // The initialization script runs in every document of the window, about:blank included, whose
  // invokes Tauri refuses (its Origin is "null"). Only the host page joins the relay.
  if (!I || !RELAY || !location.pathname.endsWith("/remote-host.html")) return;
  const { enc, dec, connect, phoneMayRun, serverMayRun, notFromPhone } = OmherWire;

  // The phones heard from: p -> a mark of its own, so an answer reaches only the phone that asked.
  const phones = new Map();
  const of = (p) => {
    if (!phones.has(p)) phones.set(p, {});
    return phones.get(p);
  };

  let box;
  const send = (o) => box.ws?.readyState === 1 && box.ws.send(JSON.stringify(o));
  // Raised when the relay is lost: an answer from before it reaches nobody.
  let generation = 0;

  const onMessage = async (m) => {
    if (m.t === "inv") {
      const me = of(m.p);
      const gen = generation;
      const still = () => gen === generation && phones.get(m.p) === me;
      try {
        // The relay refuses these already; this side refuses them too, so the rule rests on neither the
        // phone's script nor the relay alone. Phone 0 is the web server itself.
        if (!(m.p === 0 ? serverMayRun : phoneMayRun)(m.cmd)) throw notFromPhone(m.cmd);
        const result = await I.invoke(m.cmd, dec(m.args) ?? {});
        if (still()) send({ t: "res", p: m.p, id: m.id, ok: enc(result) });
      } catch (err) {
        if (still()) send({ t: "res", p: m.p, id: m.id, err: enc(err) });
      }
    } else if (m.t === "gone") phones.delete(m.p);
  };

  box = connect(RELAY + "&role=host", {
    onMessage,
    onDown: () => {
      generation++;
      phones.clear();
    },
  });
  window.__OMHER_RELAY_HOST__ = { phones };

  // With no desktop window, this page attaches the SSH links to the bridge, as src/peers/links.ts does there: a
  // phone may not, and never hears a link's address or token. The shell calls __OMHER_PEERS__ with each link's state
  // (remote_web.rs feed_links). One bridge connection stays open, so a bridge that starts again gets the links again.
  const links = new Map(); // peer id -> peers.attach fields
  let sent = new Map(); // peer id -> the url this bridge connection was given
  let bridge = null; // the open socket, or true while one opens
  let n = 0;
  const ask = (op, fields) => {
    const id = `host-${++n}`;
    bridge.send(JSON.stringify({ ...fields, id, op }));
    return id;
  };
  const attach = () => {
    if (!bridge) return void openBridge();
    if (bridge === true) return;
    for (const [peer, link] of links) {
      if (sent.get(peer)?.url !== link.url) sent.set(peer, { url: link.url, id: ask("peers.attach", link) });
    }
  };
  const openBridge = async () => {
    if (bridge || !links.size) return;
    bridge = true;
    let ws;
    try {
      ws = new WebSocket(await I.invoke("bridge_url"));
    } catch {
      bridge = null;
      setTimeout(attach, 3000);
      return;
    }
    ws.onopen = () => {
      bridge = ws;
      sent = new Map();
      attach();
    };
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      if (m?.ok !== false) return;
      for (const [peer, s] of sent) if (s.id === m.id) sent.delete(peer); // refused or unreachable: try again
      setTimeout(attach, 10000);
    };
    ws.onerror = ws.onclose = () => {
      ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
      bridge = null;
      setTimeout(attach, 3000);
    };
  };
  window.__OMHER_PEERS__ = (st) => {
    if (st.state === "connected" && st.url) links.set(st.id, { peer: st.id, label: st.label, host: st.host, url: st.url });
    else if (st.state === "removed" && links.delete(st.id) && sent.delete(st.id) && bridge?.send) ask("peers.detach", { peer: st.id });
    attach();
  };
})();
