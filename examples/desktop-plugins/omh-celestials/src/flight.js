// A quiet mark where the user explicitly clicked, independent of the wind.
function createFlight(light, halo, star) {
  let now = 0, seal = null;
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const ice = light ? "#b57428" : "#bdefff";
  const edge = light ? "#283f89" : "#807dff";
  const core = light ? "#fbf1b7" : "#f9fdff";

  function open(x, y, w, h) {
    if (seal && now - seal.born < 0.62) return;
    // Leave the mark where the pointer landed. Shorten it near pane edges.
    const span = Math.min(w * 0.066, h * 0.078, 72, x - 4, w - x - 4, y - 6);
    if (span < 14) return;
    seal = { x, y, born: now, span };
  }
  function draw(g, dt) {
    now += dt;
    if (!seal) return;
    const age = now - seal.born;
    if (age >= 0.86) { seal = null; return; }
    const opacity = clamp(age / 0.09) * clamp((0.86 - age) / 0.57);
    const span = seal.span * (1 - 0.75 * (1 - clamp(age / 0.32)) ** 3);
    g.save();
    g.translate(seal.x, seal.y);
    // A few fine quills and two pinpoints, with no central lens flare.
    for (const side of [-1, 1]) {
      g.save();
      g.scale(side, 1);
      for (let i = 0; i < 4; i++) {
        const u = i / 3;
        const extend = 1 - (1 - clamp((age - 0.028 * i) / 0.26)) ** 3;
        if (!extend) continue;
        const x = (1 - 0.37 * u) * span * extend;
        const y = -(0.52 - 0.55 * u) * span * extend;
        g.beginPath();
        g.moveTo(4, -2 + u * 3);
        g.bezierCurveTo(x * 0.35, y * 0.46, x * 0.72, y * 0.54, x, y);
        g.lineWidth = 1.08 - 0.32 * u;
        g.strokeStyle = light ? (i % 2 ? edge : ice) : (i % 2 ? ice : core);
        g.globalAlpha = opacity * (0.62 - 0.25 * u);
        g.stroke();
        if (i === 0 || i === 2) star(x, y, 2.6 - u, opacity * 0.78);
      }
      g.restore();
    }
    halo(g, 0, 0, 11, 1, ice, 0.27 * opacity);
    star(0, 0, 4.5, 0.85 * opacity);
    g.restore();
  }

  return { open, draw, reset() { seal = null; } };
}
