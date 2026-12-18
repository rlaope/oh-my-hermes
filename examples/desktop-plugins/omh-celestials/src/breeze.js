// Airborne material has a persistent position in a camera frustum. The pointer
// transfers momentum to what it crosses, never supplying a destination.
function createBreeze(mode, halo) {
  const { sin, cos, exp, PI } = Math;
  const day = mode === 2, sea = mode === 1;
  let seed = 31876 + mode, time = 0, last = null;
  const rand = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  const clamp = (n) => Math.max(0, Math.min(n, 1));
  const air = Array.from({ length: day ? 42 : sea ? 32 : 66 }, (_, i) => {
    const quill = day && i < 5;
    const z = quill ? 0.95 + rand() * 0.5 : 0.77 + rand() * 1.82;
    const ceiling = sea ? 0.63 : z > 1.55 ? 0.69 : 0.98;
    return {
      x: ((quill ? (i + rand()) / 5 : rand()) - 0.5) * z,
      y: ((quill ? ((i * 3) % 5 + rand()) / 5 : rand()) * ceiling - 0.5) * z,
      z, ceiling, quill,
      phase: rand() * PI * 2, roll: rand() * PI * 2,
      spin: 0.7 + rand() * 1.25, size: quill ? 8 + rand() * 6 : 0.63 + rand() * 0.91,
      vx: 0, vy: 0, turn: 0,
    };
  });

  function move(x, y, w, h) {
    const start = last;
    last = { x, y, time };
    if (!start || time - start.time > 0.14 || w < 2 || h < 2) return;
    const dx = x - start.x, dy = y - start.y;
    const length = Math.hypot(dx, dy);
    if (length < 0.1 || length > Math.min(155, Math.min(w, h) * 0.24)) return;
    const tx = dx / length, ty = dy / length;
    const radius = Math.min(106, Math.min(w, h) * 0.17);
    for (const p of air) {
      const rx = (0.5 + p.x / p.z) * w - start.x;
      const ry = (0.5 + p.y / p.z) * h - start.y;
      const side = ry * tx - rx * ty;
      const along = rx * tx + ry * ty;
      const miss = Math.max(0, -along, along - length);
      const weight = 1 - (side * side + miss * miss) / (radius * radius);
      if (weight <= 0) continue;
      // Split the displaced air to either side of the stroke. A long sweep
      // also gives the two sides opposite angular momentum.
      const push = length * weight * weight * 0.96;
      const curl = Math.tanh(4 * side / radius);
      p.vx += (0.65 * tx - curl * ty) * push;
      p.vy += (0.65 * ty + curl * tx) * push;
      const limit = Math.max(1, Math.hypot(p.vx, p.vy) / 128);
      p.vx /= limit;
      p.vy /= limit;
      p.turn = Math.max(-3, Math.min(3, p.turn + push * curl * 0.043));
    }
  }

  function vane(g, a, roll) {
    // Two curved, notched vanes rotate around the quill. Their foreshortening
    // differs slightly because the fold lifts both edges towards the light.
    for (const side of [-1, 1]) {
      const fold = side * cos(roll + side * 0.39);
      g.fillStyle = side > 0 ? "#bc8638" : "#4162a2";
      g.globalAlpha = a * (0.54 + 0.4 * Math.abs(fold));
      g.beginPath();
      g.moveTo(-0.81, 0.03);
      g.quadraticCurveTo(-0.55, 0.55 * fold, 0.19, 0.34 * fold);
      g.lineTo(0.04, 0.13 * fold);
      g.lineTo(0.29, 0.31 * fold);
      g.quadraticCurveTo(0.64, 0.25 * fold, 1, -0.14);
      g.quadraticCurveTo(0.06, 0.07, -0.81, 0.03);
      g.fill();
    }
    g.fillStyle = "#fffae1";
    g.globalAlpha = a;
    g.beginPath();
    g.moveTo(-1.1, -0.02);
    g.quadraticCurveTo(-0.02, 0.12, 1, -0.14);
    g.quadraticCurveTo(0.04, 0.02, -1.1, -0.08);
    g.fill();
  }

  function draw(g, dt, w, h) {
    if (w < 2 || h < 2) return;
    time += dt;
    const decay = exp(-3.7 * dt), travel = (1 - decay) / 3.7;
    const density = clamp(w * h / 1100000);
    const scale = Math.min(1.15, Math.max(0.62, Math.min(w, h) / 820));
    g.save();
    for (let i = 0; i < air.length; i++) {
      const p = air[i];
      const band = 4 * p.y + p.z;
      const gust = sin(band - 0.7 * time) + 0.52 * sin(1.24 * time + 3 * p.x);
      const drift = sin(p.phase + 0.86 * time);
      const gravity = p.quill ? 13 + 4 * cos(p.roll) : 5;
      p.x += (dt * (16 + 6 * gust + 4 * drift) * scale + p.vx * travel) / w;
      p.y += (dt * (gravity + 4 * drift + 5 * sin(p.x * 5 - time)) * scale + p.vy * travel) / h;
      p.roll += p.spin * dt + p.turn * travel;
      p.vx *= decay;
      p.vy *= decay;
      p.turn *= decay;
      if (p.x > 0.5 * p.z) p.x -= p.z;
      if (p.x < -0.5 * p.z) p.x += p.z;
      if (p.y > (p.ceiling - 0.5) * p.z) p.y -= p.z * p.ceiling;
      if (p.y < -0.5 * p.z) p.y += p.z * p.ceiling;
      const u = 0.5 + p.x / p.z, v = 0.5 + p.y / p.z;
      const x = u * w, y = v * h;
      const fade = clamp(17 * Math.min(u, v, 1 - u, p.ceiling - v));
      const a = fade * clamp(0.52 + density - i / air.length) * (0.48 + 0.13 * drift) / p.z;
      if (a < 0.015) continue;
      const r = p.size * scale / p.z;
      if (p.quill) {
        g.save();
        g.translate(x, y);
        g.rotate(0.63 * sin(time + p.phase) + p.turn * 0.28 - 0.24);
        g.scale(r * (0.83 + 0.17 * sin(p.roll)), r);
        vane(g, a, p.roll);
        g.restore();
      } else {
        if (r > 1.13 && !day) halo(g, x, y, r * 4.8, 1, "#bddbff", a * 0.24);
        g.globalAlpha = a;
        g.fillStyle = day ? (i % 2 ? "#b48642" : "#718abd") : "#e9f5ff";
        g.beginPath();
        if (!mode && r > 1.15) {
          // The few close flakes bank in and out of the light.
          const dx = 1.55 * r * cos(p.roll), dy = 1.55 * r * sin(p.roll);
          const tilt = 0.25 + 0.6 * cos(p.roll * 0.61);
          g.moveTo(x - dx, y - dy);
          g.quadraticCurveTo(x - tilt * dy, y + tilt * dx, x + dx, y + dy);
          g.quadraticCurveTo(x + tilt * dy, y - tilt * dx, x - dx, y - dy);
        } else g.arc(x, y, r * (0.8 + 0.2 * sin(p.roll)), 0, PI * 2);
        g.fill();
      }
    }
    g.restore();
  }
  function leave() { last = null; }
  function reset() {
    leave();
    for (const p of air) p.vx = p.vy = p.turn = 0;
  }
  return { move, draw, reset, leave };
}
