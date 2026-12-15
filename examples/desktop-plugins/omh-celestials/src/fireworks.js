// The village lights are painted into a single still layer between two ridges.
// The nearer ridge naturally occludes them as the window aspect ratio changes.
function paintValley(g, w, h, halo) {
  let seed = 20783;
  const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  g.save();
  g.globalCompositeOperation = "screen";
  // A ribbon of lanterns runs through the folds of the landscape.
  for (let i = 0; i < 13; i++) {
    const center = (i + random()) / 13;
    const count = 35 + Math.floor(random() * 55);
    const power = 0.52 + random() * 0.48;
    const width = (0.02 + random() * 0.051) * w;
    const y = h * (0.802 + 0.018 * Math.sin(27 * center) - random() * 0.019);
    halo(g, center * w, y, width, 0.25, "#b9c8ff", 0.14 * power);
    for (let j = 0; j < count; j++) {
      const t = random() - random();
      const sx = center * w + t * width;
      const sy = y + h * (0.012 * Math.sin(sx / w * 44 + i) + (random() - random()) * 0.014);
      const b = random() ** 2;
      if (b > 0.91) halo(g, sx, sy, 5, 0.69, "#ffe6bc", 0.41 * b);
      g.globalAlpha = power * (0.2 + 0.72 * b);
      g.fillStyle = random() < 0.32 ? "#ffdb9e" : "#e7efff";
      g.fillRect(sx, sy, 0.52 + 1.76 * b, 0.52 + 0.88 * b);
    }
  }
  g.restore();
}

// Silver chrysanthemums open in depth. The outer threads lose horizontal
// speed before their embers sink, leaving a willow-shaped curtain.
function createFireworks(sea, halo, star) {
  const { sin, cos, exp, PI } = Math;
  let seed = 26901, time = 0, next = 0;
  const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  const clamp = (x) => Math.max(0, Math.min(1, x));
  // Keep the title, face and center of the sky still. A single distant
  // bloom appears every twelve to fifteen seconds, off to the side.
  const shows = sea
    ? [[2.3, 0.14, 0.39, 0.054], [16.4, 0.897, 0.514, 0.045]]
    : [[1.65, 0.12, 0.4, 0.067], [14.2, 0.155, 0.49, 0.046]];
  const shells = [];
  const cycle = 27;
  function launch(start, u, v, size) {
    const rays = [];
    const count = 54;
    for (let i = 0; i < count; i++) {
      const a = i * 2.399963 + random() * 0.065;
      const z = 2 * (i + random()) / count - 1;
      const inner = i % 6 === 0;
      const r = Math.sqrt(1 - z * z) * (0.87 + random() * 0.2) * (inner ? 0.52 : 1);
      const phase = random() * 2 * PI;
      rays.push({
        dx: cos(a) * r, dy: sin(a) * r,
        life: (inner ? 0.7 : 1.14) + random() * 0.63,
        weight: 0.16 + random() * 0.105, phase,
        rate: 2.9 + random() * 0.83, drift: random() * 0.025 - 0.009,
      });
    }
    shells.push({ start, u, v, size, rays, lean: (random() - 0.5) * 0.13 });
  }
  function shine(g, x, radius, h, amount) {
    const horizon = h * 0.68;
    halo(g, x, horizon + 0.064 * h, radius * 0.95, 1.6, "#afcbff", 0.14 * amount);
    g.fillStyle = "#f1f4ff";
    for (let i = 0; i < 36; i++) {
      const depth = ((i * 0.618) % 1) ** 1.5;
      const spread = sin(317 * i) * radius * (0.27 + depth * 0.38);
      const blink = sin(6.3 * time + i * 15);
      g.globalAlpha = amount * (0.24 + 0.17 * blink) * (1 - depth);
      g.fillRect(x + spread + 5 * blink, horizon + h * 0.296 * depth, 2 + 6 * (1 + blink), 1);
    }
  }
  function paint(g, shell, w, h, composer) {
    const age = time - shell.start;
    let x = w * shell.u, y = h * shell.v;
    let radius = Math.min(h * shell.size, w * 0.112);
    if (composer) {
      const gap = shell.u < 0.5 ? composer.left : w - composer.left - composer.width;
      if (gap < 90) return;
      radius = Math.min(radius, gap * 0.34);
      x = shell.u < 0.5 ? Math.min(x, gap - radius) : Math.max(x, w - gap + radius);
    }
    if (radius < 18) return;
    if (age < 0) {
      // A narrow silver climb, slower near the apex.
      if (age < -0.85) return;
      const altitude = (sea ? 0.65 : 0.664) * h - y;
      const f = -age / 0.85;
      for (let j = 0; j < 22; j++) {
        const k = f + j * 0.008;
        if (k > 1) break;
        const sx = x + (sea ? -Math.min(0.085 * w, x * 0.68) : shell.lean * w) * k;
        const sy = y + altitude * k * (0.25 + 0.75 * k);
        const a = (1 - j / 22) ** 2;
        g.globalAlpha = a * 0.32;
        g.fillStyle = "#dfebff";
        g.fillRect(sx + sin(j * 5) * j * 0.066, sy, 1.25, 1.85);
        if (!j) {
          halo(g, sx, sy, 8, 1.7, "#a6caff", 0.29);
          star(sx, sy, 2.3, 0.68);
        }
      }
      return;
    }
    const flash = exp(-age * 10);
    const energy = clamp(1 - age / 2.15) ** 1.7;
    const bloom = 1 - exp(-age * 3.4);
    halo(g, x, y, radius * (1.15 + 0.4 * bloom), 1, "#90acff", energy * 0.18);
    halo(g, x, y, radius * 0.68, 0.95, "#fff8e6", 0.18 * flash);
    if (sea) shine(g, x, radius, h, energy);
    else halo(g, x, h * 0.644, radius * 1.56, 0.22, "#b0bfff", 0.17 * energy);
    if (flash > 0.005) star(x, y, radius * 0.129 * flash, flash);
    // Batch trajectories by tail age. Only the light at each tip flickers.
    const tail = 0.38;
    const scale = radius * 0.96;
    const fall = scale * 0.56;
    const live = clamp(age / 0.14) * clamp(1 - Math.max(0, age - 0.62) / 1.72);
    for (let band = 0; band < 5; band++) {
      const a = Math.max(0, age - tail * (1 - band * 0.2));
      const b = Math.max(0, age - tail * (0.8 - band * 0.2));
      if (b <= 0) continue;
      g.beginPath();
      for (const p of shell.rays) {
        if (age >= p.life || (age > 0.91 && sin(p.phase * 7 + band) < -0.33)) continue;
        const r0 = scale * (1 - exp(-p.rate * a)), r1 = scale * (1 - exp(-p.rate * b));
        const grav = fall * p.weight;
        const drift = p.drift * scale;
        g.moveTo(x + r0 * p.dx + drift * a * a, y + r0 * p.dy + grav * a * a);
        g.lineTo(x + r1 * p.dx + drift * b * b, y + r1 * p.dy + grav * b * b);
      }
      g.strokeStyle = band < 2 ? "#a8c1ff" : "#e6eeff";
      g.globalAlpha = (0.061 + band * 0.084) * live;
      g.lineWidth = 0.83 * (0.7 + band * 0.12);
      g.stroke();
    }
    g.fillStyle = "#fffbed";
    for (const p of shell.rays) {
      if (age >= p.life) continue;
      const r = scale * (1 - exp(-p.rate * age));
      const sx = x + r * p.dx + p.drift * scale * age * age;
      const sy = y + r * p.dy + fall * p.weight * age * age;
      const fade = clamp((p.life - age) * 2.4);
      const glitter = (0.5 + 0.5 * sin(age * 24 + p.phase)) ** 3;
      const a = fade * (0.46 + 0.39 * glitter) * live;
      const size = 0.86 + glitter * 0.93;
      g.globalAlpha = a;
      g.fillRect(sx - size / 2, sy - size / 2, size, size);
      if (glitter > 0.55) halo(g, sx, sy, 5.7, 1, "#cfdeff", a * 0.7);
      if (glitter > 0.965) star(sx, sy, 2.2 * fade, a);
    }
  }
  function draw(g, dt, w, h, composer, visible = true) {
    time += dt;
    while (time >= shows[next % shows.length][0] + Math.floor(next / shows.length) * cycle - 0.85) {
      const [start, x, y, size] = shows[next % shows.length];
      launch(start + Math.floor(next / shows.length) * cycle, x, y, size);
      next++;
    }
    while (shells.length && time - shells[0].start > 2.32) shells.shift();
    if (!visible || !shells.length) return;
    g.save();
    g.globalCompositeOperation = "lighter";
    for (const shell of shells) paint(g, shell, w, h, composer);
    g.restore();
  }
  return { draw };
}
