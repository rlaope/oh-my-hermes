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
})();
