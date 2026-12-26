// The server webview's side of remote web mode. omher's shell adds wire.js and this file as the main
// window's initialization script, with `window.__OMHER_RELAY__` set to the relay URL that carries the
// host token. It runs the few invokes a phone may send (wire.js PHONE_COMMANDS) through the real
// `__TAURI_INTERNALS__`, and maps the phone's channel ids to callbacks of this webview that send back.
// It holds no terminal and starts none (docs/OMHER-BOUNDARY.md rule 113).
(() => {
  const I = window.__TAURI_INTERNALS__;
  const RELAY = window.__OMHER_RELAY__;
  // The initialization script runs in every document of the window, about:blank included, whose
  // invokes Tauri refuses (its Origin is "null"). Only the host page joins the relay.
  if (!I || !RELAY || !location.pathname.endsWith("/remote-host.html")) return;
  const { enc, dec, connect, phoneMayRun, serverMayRun, notFromPhone } = OmherWire;

  // Per phone: the callbacks made here for it, released when it leaves.
  // p -> Map<phone callback id, host callback id>
  const phones = new Map();
  const of = (p) => {
    if (!phones.has(p)) phones.set(p, new Map());
    return phones.get(p);
  };

  let box;
  const send = (o) => box.ws?.readyState === 1 && box.ws.send(JSON.stringify(o));
  // Raised when the relay is lost: an answer or a callback from before it reaches nobody.
  let generation = 0;

  const forget = (p) => {
    const cbs = phones.get(p);
    if (!cbs) return;
    phones.delete(p);
    for (const id of cbs.values()) I.unregisterCallback(id);
  };

  // The phone's channel as Tauri writes one ("__CHANNEL__:7"), or null.
  const chan = (v) => {
    const m = typeof v === "string" ? /^__CHANNEL__:(\d{1,10})$/.exec(v) : null;
    return m ? Number(m[1]) : null;
  };
  const bridge = (p, cb) => {
    const cbs = of(p);
    if (!cbs.has(cb)) {
      const gen = generation;
      const id = I.transformCallback((msg) => {
        if (gen === generation && phones.get(p) === cbs) send({ t: "cb", p, cb, msg: enc(msg) });
      }, false);
      cbs.set(cb, id);
    }
    return cbs.get(cb);
  };
  // Only this argument is a channel; the same words anywhere else are the person's data.
  const CHANNEL_ARG = "onEvent";
  const swapChannel = (p, args) => {
    if (!args || typeof args !== "object" || Array.isArray(args) || args instanceof ArrayBuffer) return args;
    if (!Object.hasOwn(args, CHANNEL_ARG) || args[CHANNEL_ARG] === undefined) return args;
    const cb = chan(args[CHANNEL_ARG]);
    if (cb === null) throw "invalid channel";
    return { ...args, [CHANNEL_ARG]: "__CHANNEL__:" + bridge(p, cb) };
  };

  const onMessage = async (m) => {
    if (m.t === "inv") {
      const cbs = of(m.p);
      const gen = generation;
      const still = () => gen === generation && phones.get(m.p) === cbs;
      try {
        // The relay refuses these already; this side refuses them too, so the rule rests on neither the
        // phone's script nor the relay alone. Phone 0 is the web server itself.
        if (!(m.p === 0 ? serverMayRun : phoneMayRun)(m.cmd)) throw notFromPhone(m.cmd);
        const result = await I.invoke(m.cmd, swapChannel(m.p, dec(m.args) ?? {}));
        if (still()) send({ t: "res", p: m.p, id: m.id, ok: enc(result) });
      } catch (err) {
        if (still()) send({ t: "res", p: m.p, id: m.id, err: enc(err) });
      }
    } else if (m.t === "unreg") {
      const cbs = phones.get(m.p);
      if (cbs?.has(m.cb)) {
        I.unregisterCallback(cbs.get(m.cb));
        cbs.delete(m.cb);
      }
    } else if (m.t === "gone") forget(m.p);
  };

  box = connect(RELAY + "&role=host", {
    onMessage,
    onDown: () => {
      generation++;
      for (const p of [...phones.keys()]) forget(p);
    },
  });
  window.__OMHER_RELAY_HOST__ = { phones };
})();
