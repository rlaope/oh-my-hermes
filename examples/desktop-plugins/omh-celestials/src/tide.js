// The surface is viewed at a grazing angle. Across the water the wake
// spreads quickly, towards the camera it is foreshortened.
function createTide() {
  const { sin, cos, PI } = Math;
  const rings = [], drops = [];
  let time = 0, seed = 9305, last = null, lastBurst = -1;
  const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  const light = Array.from({ length: 250 }, () => ({
    depth: random() ** 2, offset: random() - 0.5, phase: random() * PI * 2,
  }));

  function reset() {
    rings.length = drops.length = 0;
    last = null;
    lastBurst = -1;
  }

  function ripple(x, y, scale, strength) {
    if (rings.length === 8) rings.shift();
    rings.push({ x, y, radius: scale, strength, start: time, phase: random() * PI });
  }

  function spray(x, y, amount, speed, drift) {
    const gravity = 690;
    for (let i = 0; i < amount; i++) {
      const tilt = (random() - 0.5) * 2.15;
      const launch = speed * (0.4 + random() * 0.66);
      const vy = launch * cos(tilt);
      if (drops.length === 96) drops.shift();
      drops.push({
        x, y, start: time, vx: launch * sin(tilt) * 0.78 + drift,
        vy, gravity, life: 2 * vy / gravity, r: 0.7 + random() * 1.7,
      });
    }
  }

  function move(x, y, w, h) {
    if (y < 0.68 * h || y > h || x < 0 || x > w) {
      last = null;
      return;
    }
    const d = last ? Math.hypot(x - last.x, y - last.y) : 0;
    const fresh = !last || time - last.start > 0.15 || d > 100;
    if (!fresh && (d < 5 || time === last.start)) return;
    const power = fresh ? 0.4 : Math.min(1, d / ((time - last.start) * 680));
    const ring = rings[rings.length - 1];
    if (fresh || !ring || (time - ring.start > 0.27 && Math.hypot(x - ring.x, y - ring.y) > 88))
      ripple(x, y, 51 + 42 * power, 0.29 + 0.18 * power);
    if (!fresh && random() < power * 0.24)
      spray(x, y, 2, 60 + power * 82, ((last.x - x) / d) * 24);
    last = { x, y, start: time };
  }

  function splash(x, y, w, h) {
    if (y < h * 0.68 || y > h || x < 0 || x > w || time - lastBurst < 0.22) return;
    lastBurst = time;
    const scale = Math.min(1, w / 880, h / 580);
    ripple(x, y, 215 * scale, 1.25);
    spray(x, y, 64, Math.min(420 * scale, Math.sqrt((y - h * 0.68) * 1250)), 0);
  }

  function reflection(g, w, h, moonX) {
    // Advect glints away from the nearest crossing, then let the broken
    // column of light settle in place as the wave loses energy.
    let push = 0, center = 0;
    for (const wave of rings) {
      const gain = wave.strength * Math.exp(-Math.abs(moonX - wave.x) / (w * 0.065) - (time - wave.start) * 2.35);
      if (gain > push) {
        push = gain;
        center = wave.y;
      }
    }
    g.fillStyle = "#e9f8ff";
    for (const { depth, offset, phase } of light) {
      const y = h * (0.68 + depth * 0.29);
      const dy = (y - center) / h;
      const disturbance = push * Math.exp(-110 * dy * dy);
      const drift = sin(phase + 2.4 * time);
      const x = moonX + w * offset * (0.034 + depth * 0.187) + 4 * drift +
        w * disturbance * 0.074 * sin(phase + dy * 49 - 8 * time);
      const len = w * (0.008 + 0.007 * cos(phase + time)) / (1 + 2 * disturbance);
      g.globalAlpha = (0.55 + 0.39 * drift) * (1 - depth) * (1 - Math.abs(offset));
      g.fillRect(x - len / 2, y + 4 * disturbance * drift, len, 0.68 + depth);
    }
  }

  function draw(g, dt, w, h, moonX) {
    time += dt;
    while (rings.length && time - rings[0].start >= 1.64) rings.shift();
    g.save();
    g.beginPath();
    g.rect(0, h * 0.68, w, h * 0.32);
    g.clip();
    reflection(g, w, h, moonX);
    g.globalCompositeOperation = "lighter";
    for (const ring of rings) {
      const age = (time - ring.start) / 1.64;
      const r = 3 + ring.radius * (1 - (1 - age) ** 2);
      const alpha = ring.strength * (1 - age) ** 2;
      // A dim continuous wave carries uneven, slowly shifting specular crests.
      g.beginPath();
      g.ellipse(ring.x, ring.y, r, r * 0.21, 0, 0, 2 * PI);
      g.globalAlpha = alpha * 0.22;
      g.strokeStyle = "#419eff";
      g.lineWidth = 6 * (1 - age);
      g.stroke();
      g.lineWidth = 1;
      g.globalAlpha = alpha * 0.56;
      g.stroke();
      g.beginPath();
      for (let i = 0; i < 11; i++) {
        const flicker = sin(i * 4.1 + ring.phase + age * 3);
        const angle = 2 * PI * i / 11 + ring.phase + 0.27 * flicker;
        const radius = r * (1 + 0.055 * sin(i * 3.7 + ring.phase + age * 4));
        g.moveTo(ring.x + radius * cos(angle), ring.y + radius * 0.21 * sin(angle));
        g.ellipse(ring.x, ring.y, radius, radius * 0.21, 0, angle, angle + 0.29 + 0.25 * flicker);
      }
      g.globalAlpha = Math.min(1, alpha);
      g.strokeStyle = "#affbff";
      g.lineWidth = 1.8 - age;
      g.stroke();
    }
    for (let i = drops.length - 1; i >= 0; i--) {
      const p = drops[i], age = time - p.start;
      if (age >= p.life) {
        drops.splice(i, 1);
        if (p.vy > 200 && p.r > 1.75) ripple(p.x + p.vx * p.life, p.y, 52, 0.48);
        continue;
      }
      const x = p.x + p.vx * age;
      const y = p.y - age * (p.vy - 0.5 * p.gravity * age);
      const vy = p.gravity * age - p.vy;
      g.globalAlpha = 0.95 - 0.45 * age / p.life;
      g.strokeStyle = p.r > 1.4 ? "#b8faff" : "#50baff";
      g.lineWidth = p.r;
      g.beginPath();
      g.moveTo(x, y);
      g.lineTo(x - p.vx * 0.018, y - vy * 0.018 + 0.5);
      g.stroke();
    }
    g.restore();
  }

  return { move, splash, draw, reset };
}
