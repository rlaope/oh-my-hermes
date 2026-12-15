// Extract Kami's ink once at source resolution. Keeping a single neutral
// mask lets a palette preview paint synchronously, even on a Retina screen.
let portraitInk;
function extractInk(image) {
  const mask = document.createElement("canvas");
  mask.width = mask.height = 1024;
  const ctx = mask.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(image, 0, 0, 1024, 1024);
  // The outer rounded app tile is not part of the portrait.
  const ink = ctx.getImageData(93, 98, 827, 827);
  const m = ink.data;
  for (let i = 0; i < m.length; i += 4) m[i + 3] = Math.round(((255 - m[i]) * m[i + 3]) / 255);
  ctx.clearRect(0, 0, 1024, 1024);
  ctx.putImageData(ink, 93, 98);
  return mask;
}

// Celestials is a decorative surface. All coordinates, including the top edge
// of the composer, are CSS pixels local to the host's chat area.
function createSky(root, mode, reduced) {
  const [sky, display, portrait, grain, cloud] = Array.from({ length: 5 }, () =>
    document.createElement("canvas"),
  );
  const logo = new Image(),
    wordmark = new Image();
  const ctx = display.getContext("2d", { alpha: true });
  for (const el of [sky, wordmark, display]) {
    el.setAttribute("aria-hidden", "true");
    el.style.cssText =
      "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;user-select:none";
    root.appendChild(el);
  }
  const valley = createValley(root, mode, () => {
    if (!destroyed && loaded && w && h) {
      prepare();
      draw(0);
    }
  });
  if (valley) root.appendChild(display);
  wordmark.className = "omhc-wordmark";
  wordmark.alt = "";
  wordmark.draggable = false;
  wordmark.style.filter =
    mode === 2
      ? "brightness(0) saturate(100%) invert(15%) sepia(47%) saturate(1500%) hue-rotate(194deg)"
      : "drop-shadow(0 1px 1px #07071a59) drop-shadow(0 0 13px #7f95ff30)";
  wordmark.src = INSCRIPTION_SRC;
  let destroyed = false,
    loaded = Boolean(portraitInk),
    composer = null,
    inscriptionBox;
  const haloCache = new Map();
  function halo(g, x, y, r, k, col, op) {
    let halo = haloCache.get(col);
    if (!halo) {
      halo = document.createElement("canvas");
      halo.width = halo.height = 192;
      glow(halo.getContext("2d"), 96, 96, 96, 1, col, 1);
      haloCache.set(col, halo);
    }
    let a = g.globalAlpha;
    g.globalAlpha = op;
    g.drawImage(halo, x - r, y - r * k, 2 * r, 2 * r * k);
    g.globalAlpha = a;
  }
  const scenes = [
    {
      sky: ["#07071a", "#101742", "#233d98", "#98afff", "#192d73", "#0a0a1a"],
      halo: "#5266ed",
      sun: "#ebf1ff",
      land: "#070c2c",
      ink: ["#8585ff", "#ccd6ff", "#789aff"],
      silk: ["#e3eeff", "#8585ff", "#719cfe"],
    },
    {
      sky: ["#020b1c", "#061b40", "#17487f", "#abbfee", "#1c3462", "#030d21"],
      halo: "#3c71ce",
      sun: "#eff8ff",
      land: "#061a3f",
      ink: ["#5c87ca", "#c4e0ff", "#729eea"],
      silk: ["#d7e9ff", "#769dfa", "#b9d4ff"],
    },
    {
      sky: ["#d9e1f1", "#eff3fb", "#fffaf0", "#f3eee2", "#b3c2de", "#f7f6f4"],
      halo: "#fff9e0",
      sun: "#fffdf1",
      land: "#475e99",
      ink: ["#354d92", "#536ba2", "#7189c4"],
      silk: ["#879ac4", "#304f98", "#6787c4"],
    },
  ];

  const p = scenes[mode];
  let w = 0,
    h = 0,
    d = 1,
    S,
    px,
    py,
    moonX,
    moonY,
    t = 0,
    seed,
    rid = 0,
    last = 0;
  const point = { tx: 0.4, ty: 0.62, v: 0, boost: 0 },
    sin = Math.sin,
    cos = Math.cos,
    pi = Math.PI;
  function rand() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  function context(c) {
    const g = c.getContext("2d");
    g.setTransform(d, 0, 0, d, 0, 0);
    return g;
  }
  function gradient(g, x, y, u, v, stops) {
    let z = g.createLinearGradient(x, y, u, v);
    for (let [pos, col] of stops) z.addColorStop(pos, col);
    return z;
  }
  function glow(g, x, y, r, k, col, op) {
    g.save();
    g.translate(x, y);
    g.scale(1, k);
    let q = g.createRadialGradient(0, 0, 0, 0, 0, r);
    q.addColorStop(0, col);
    q.addColorStop(1, col + "00");
    g.globalAlpha = op;
    g.fillStyle = q;
    g.fillRect(-r, -r, 2 * r, 2 * r);
    g.restore();
  }
  function contour(g, idx, base, amp, opacity) {
    let top = [],
      q = idx * 2.64 + mode,
      rr = 0;
    for (let x = -2; x <= w + 4; x += 2) {
      let u = x / w,
        z = u * 7 + q;
      rr = 0.91 * rr + (rand() - 0.5) * 0.009;
      let y =
        base +
        amp *
          (0.53 * sin(z) +
            0.35 * cos(z * 1.78 + q) +
            0.14 * sin(3.7 * z) +
            0.057 * cos(6.2 * z) +
            0.025 * sin(12.7 * z) +
            rr * 4);
      top.push([x, y]);
    }
    g.save();
    g.beginPath();
    for (let v of top) g.lineTo(...v);
    g.lineTo(w + 3, h);
    g.lineTo(-4, h);
    g.closePath();
    g.fillStyle = gradient(g, 0, base - amp, 0, base + amp * 1.5, [
      [0, p.land],
      [0.43, p.land],
      [1, mode === 2 ? "#f6f5f1" : p.land],
    ]);
    g.globalAlpha = opacity;
    g.fill();
    if (mode === 2) {
      g.clip();
      for (let [x, y] of top) {
        g.globalAlpha = rand() * 0.05;
        g.fillStyle = p.land;
        g.fillRect(x, y, rand() * 3, rand() * amp);
      }
    }
    g.restore();
  }
  function prepare() {
    seed = 27297;
    let g = context(sky);
    g.globalAlpha = 1;
    g.fillStyle = gradient(
      g,
      0,
      0,
      0,
      h,
      p.sky.map((s, i) => [[0, 0.3, 0.55, 0.69, 0.77, 1][i], s]),
    );
    g.fillRect(0, 0, w, h);
    const east = mode === 1 ? moonX / w : 0.214,
      ry = mode === 1 ? moonY / h : 0.24,
      sunR = Math.min(w, h) * (mode === 1 ? 0.045 : 0.087);
    glow(g, px, py, S * 0.77, 0.9, p.halo, mode === 2 ? 0.31 : 0.23);
    glow(g, w * 0.35, h * 0.677, w * 0.55, 0.21, p.sun, 0.27);
    if (mode) {
      glow(g, w * east, h * ry, sunR * 4, 1, p.sun, 0.34);
      g.fillStyle = p.sun;
      g.globalAlpha = mode === 1 ? 0.93 : 0.68;
      g.beginPath();
      g.arc(east * w, ry * h, sunR, 0, pi * 2);
      g.fill();
      g.globalAlpha = 1;
    }
    for (let j = 0; j < 35; j++)
      glow(
        g,
        w * rand(),
        h * (0.4 + rand() * 0.32),
        w * (0.08 + 0.4 * rand()),
        0.005 + 0.035 * rand(),
        p.sun,
        rand() * (mode === 2 ? 0.16 : 0.07),
      );
    if (mode === 0) {
      for (let i = 0; i < 55; i++) {
        let v = i / 55;
        g.beginPath();
        g.moveTo(-0.08 * w, (0.17 + 0.25 * v) * h);
        g.bezierCurveTo(
          0.19 * w,
          (0.6 - 0.07 * v) * h,
          0.47 * w,
          (0.03 + 0.38 * v) * h,
          1.06 * w,
          (-0.1 + 0.31 * v) * h,
        );
        g.strokeStyle = p.halo;
        g.lineWidth = h * 0.016;
        g.globalAlpha = 0.0025 + 0.009 * Math.pow(v, 3);
        g.stroke();
      }
      g.globalAlpha = 1;
    }
    if (!valley?.ready) for (let j = 0; j < 5; j++) {
      let b = mode === 1 ? 0.625 + 0.014 * j : 0.637 + j * 0.038;
      contour(g, j, b * h, h * (mode === 1 ? 0.035 : 0.06 + 0.015 * (j % 2)), 0.13 + j * 0.105);
      glow(
        g,
        w * (0.3 + 0.55 * rand()),
        h * (b + 0.019),
        w * 0.54,
        0.052,
        p.sun,
        mode === 1 ? 0.12 : 0.18,
      );
    }
    if (mode === 1) {
      let y = h * 0.68;
      g.fillStyle = gradient(g, 0, y, 0, h, [
        [0, "#6e90bb"],
        [0.1, "#234879"],
        [0.5, "#0a214a"],
        [1, "#020d24"],
      ]);
      g.fillRect(0, y, w, h - y);
      for (let i = 0; i < 4700; i++) {
        let a = rand(),
          x = rand(),
          z = rand() * w * (0.001 + 0.024 * a);
        g.globalAlpha = (0.03 + rand() * 0.12) * (1 - a * 0.83);
        g.fillStyle = rand() < 0.58 ? p.sun : p.land;
        g.fillRect(x * w, (0.68 + 0.32 * a * a) * h, z, 0.55 + a);
      }
    } else if (!valley?.ready) {
      if (mode === 0) paintValley(g, w, h, halo);
      contour(g, 6, 0.863 * h, 0.108 * h, 0.78);
    }
    g.globalAlpha = 1;
    g.fillStyle = gradient(g, 0, 0.73 * h, 0, h, [
      [0, p.sky[5] + "00"],
      [1, p.sky[5]],
    ]);
    g.fillRect(0, 0, w, h);
    let a = context(portrait);
    a.clearRect(0, 0, w, h);
    a.drawImage(portraitInk, px - S * 0.5, py - S * 0.5, S, S);
    a.globalCompositeOperation = "source-in";
    a.fillStyle = gradient(a, px - S * 0.32, py - S * 0.37, px + 0.13 * S, py + 0.42 * S, [
      [0, p.ink[0] + "38"],
      [0.39, p.ink[1] + "8b"],
      [0.61, p.ink[0] + "58"],
      [0.86, p.ink[2] + "84"],
      [1, p.ink[2] + "05"],
    ]);
    a.fillRect(0, 0, w, h);
    a.globalCompositeOperation = "source-over";
    // Flatten the still art at native resolution only once for each theme or resize.
    g.drawImage(portrait, 0, 0, w, h);
    if (mode === 1) {
      g.save();
      g.beginPath();
      g.rect(0, h * 0.68, w, h * 0.32);
      g.clip();
      g.globalCompositeOperation = "screen";
      const x = moonX;
      glow(g, x, h * 0.693, w * 0.14, 0.4, "#c1deff", 0.44);
      glow(g, x, h * 0.731, w * 0.034, 2.75, "#adceff", 0.27);
      g.restore();
    }
    if (mode === 2) {
      cloud.width = Math.ceil(0.86 * w);
      cloud.height = Math.ceil(0.23 * h + 0.06 * w);
      const q = cloud.getContext("2d");
      for (let i = 0; i < 12; i++) {
        const v = i / 11,
          b = 0.4 + 0.6 * sin(v * pi),
          u = cloud.width / 2 + (v - 0.5) * 0.54 * w;
        const altitude = cloud.height / 2 - (0.022 * b + 0.013 * sin(i * 0.98)) * h;
        glow(
          q,
          u,
          altitude,
          w * (0.055 + 0.091 * b),
          0.12 + 0.09 * sin(i * 0.87) ** 2,
          "#fffefa",
          0.41 * b,
        );
        glow(q, u, altitude - h * 0.005, w * 0.082, 0.034, "#ffffff", 0.4 * b);
      }
    }
    if (!valley?.ready && mode === 1) paintShore(g, w, h);
    if (!valley?.ready && mode === 2) paintOlympus(g, w, h);
    g.save();
    g.fillStyle = g.createPattern(grain, "repeat");
    g.globalAlpha = mode === 2 ? 0.91 : 0.49;
    g.fillRect(0, 0, w, h);
    g.restore();
  }

  function layout() {
    // Keep the portrait, including its highest tuft, inside the landing area.
    // The scarf and the wordmark share a baseline with the eye above the input.
    // Keep the disc and its reflection in one column. With no side
    // clearance the moon moves above the inscription instead of behind the dock.
    const margin = composer ? composer.left : 0.36 * w;
    const lowMoon = margin > Math.min(w, h) * 0.205;
    moonX = lowMoon ? Math.min(w * 0.205, margin * 0.59) : w * 0.19;
    moonY = h * (lowMoon ? 0.515 : 0.128);
    const available = Math.min(0.5 * h, composer?.top || 0.5 * h);
    py = Math.min(0.291 * h, available * 0.615);
    px = 0.774 * w;
    S = Math.min(0.675 * h, 0.47 * w, 2.43 * py);
    const width = Math.min(0.452 * w, available * 2.15);
    const height = (width * 108) / 1242;
    inscriptionBox = { left: 0.088 * w, top: py - height * 0.5, width, height };
    Object.assign(wordmark.style, {
      left: inscriptionBox.left + "px",
      top: inscriptionBox.top + "px",
      width: width + "px",
      height: height + "px",
    });
    wordmark.hidden = available < 60 || width < 94;
  }
  function resize(width, height, rect) {
    if (destroyed) return;
    const nextWidth = Math.max(0, Math.round(width)),
      nextHeight = Math.max(0, Math.round(height));
    const nextDpr = Math.min(
      window.devicePixelRatio || 1,
      2,
      Math.sqrt(3800000 / Math.max(1, nextWidth * nextHeight)),
    );
    const changed = w !== nextWidth || h !== nextHeight || d !== nextDpr;
    const oldY = py, oldMoon = moonX, oldHeight = moonY;
    w = nextWidth;
    h = nextHeight;
    d = nextDpr;
    composer =
      rect && rect.width > 52 && rect.top > 0
        ? { left: rect.left, top: rect.top, width: rect.width, height: rect.height }
        : null;
    if (w < 2 || h < 2) {
      stop();
      return;
    }
    layout();
    setLedge();
    if (changed) {
      resetEffects();
      for (const c of [sky, portrait]) {
        c.width = Math.round(w * d);
        c.height = Math.round(h * d);
      }
      const scale = Math.min(d, Math.sqrt(1440000 / (w * h)));
      display.width = Math.round(w * scale);
      display.height = Math.round(h * scale);
      ctx.setTransform(display.width / w, 0, 0, display.height / h, 0, 0);
    }
    if (!loaded) return;
    if (changed || oldY !== py || (mode === 1 && (oldMoon !== moonX || oldHeight !== moonY))) prepare();
    draw(0);
    run();
  }
  function glint(x, y, s, opacity) {
    const c = ctx;
    c.save();
    c.translate(x, y);
    c.fillStyle = mode === 2 ? "#fffdf8" : "#e0edff";
    c.globalAlpha = opacity;
    c.beginPath();
    c.moveTo(-s, 0);
    c.quadraticCurveTo(-s * 0.075, -s * 0.065, 0, -s * 1.4);
    c.quadraticCurveTo(s * 0.065, -s * 0.065, s, 0);
    c.quadraticCurveTo(s * 0.065, s * 0.065, 0, s * 1.4);
    c.quadraticCurveTo(-s * 0.075, s * 0.065, -s, 0);
    c.fill();
    c.restore();
  }
  const fireworks = mode < 2 && !reduced ? createFireworks(mode === 1, halo, glint) : null;
  let quietUntil = -1;
  const flight = mode !== 1 && !reduced ? createFlight(mode === 2, halo, glint) : null;
  const breeze = reduced ? null : createBreeze(mode, halo);
  const tide = mode === 1 ? createTide() : null;
  let activeUntil = 0;
  let fallingStar = null;
  function resetEffects() {
    flight?.reset();
    breeze?.reset();
    tide?.reset();
    fallingStar = null;
    activeUntil = 0;
  }
  function press(x, y) {
    if (destroyed || reduced || !w || !h || document.hidden ||
        !Number.isFinite(x + y) || x < 0 || y < 0 || x > w || y > h) return;
    if (composer && x > composer.left - 72 && x < composer.left + composer.width + 72 &&
        y > composer.top - 32 && y < composer.top + composer.height + 82) return;
    activeUntil = t + 2;
    if (flight) {
      point.boost = 0;
      flight.open(x, y, w, h);
    } else if (y >= h * 0.68) tide.splash(x, y, w, h);
    else fallingStar = { x, y, start: t, end: Math.min(w * 0.92, x + w * 0.115) };
  }
  function drop(g) {
    if (!fallingStar) return;
    const { x, y, start, end } = fallingStar;
    const age = (t - start) / 0.71;
    if (age >= 1) {
      tide.splash(end, h * 0.832, w, h);
      fallingStar = null;
      return;
    }
    // A bright speck takes a ballistic arc from the sky into the water.
    for (let i = 14; i >= 0; i--) {
      const u = age - i * 0.009;
      if (u < 0) continue;
      const sx = x + (end - x) * u, sy = y - h * 0.14 * u + (h * 0.972 - y) * u * u;
      halo(g, sx, sy, 11, 1, "#80d8ff", (15 - i) * 0.018);
      if (!i) glint(sx, sy, 8, 1);
    }
  }
  function details(dt) {
    let g = ctx;
    seed = 2615;
    if (tide) {
      drop(g);
      tide.draw(g, dt, w, h, moonX);
    }
    if (mode === 2) {
      g.save();
      for (let bank = 0; bank < 2; bank++) {
        const x = (bank ? 0.765 : 0.224) + sin(t * 0.115 + bank) * 0.012,
          y = bank ? 0.889 : 0.682;
        const rise = 0.16 * sin(t * 0.16 + bank * 3);
        g.drawImage(cloud, x * w - cloud.width / 2, (y - 0.044 * rise) * h - cloud.height / 2);
      }
      g.restore();
    }
    if (!mode) {
      g.save();
      g.globalAlpha = 0.2;
      g.strokeStyle = "#b6c8ff";
      g.lineWidth = 0.7;
      g.beginPath();
      for (let [x, y] of [
        [0.28, 0.154],
        [0.295, 0.218],
        [0.408, 0.128],
        [0.471, 0.166],
        [0.537, 0.185],
        [0.568, 0.127],
      ])
        g.lineTo(x * w, y * h);
      g.stroke();
      g.restore();
      for (let [x, y] of [
        [0.28, 0.154],
        [0.408, 0.128],
        [0.471, 0.166],
        [0.568, 0.127],
      ])
        glint(x * w, y * h, 2.7, 0.87);
    }
    let jewels = [
      [0.063, 0.46, 4],
      [0.295, 0.218, 5],
      [0.395, 0.522, 3],
      [0.537, 0.185, 7],
      [0.618, 0.324, 3],
      [0.91, 0.218, 5],
      [0.848, 0.52, 3],
      [0.575, 0.594, 6],
      [0.17, 0.625, 5],
      [0.725, 0.13, 3],
    ];
    for (const [x, y, s] of mode === 0 ? jewels : jewels.slice(0, 4)) {
      let a = (0.76 + 0.24 * sin(t * 1.65 + 54 * x)) * (mode === 0 ? 1 : 0.58);
      halo(g, x * w, y * h, s * 4, 1, p.silk[0], a * 0.3);
      glint(x * w, y * h, s * (a + 0.22), a);
    }
    g.globalAlpha = 1;
  }
  function silverEdge() {
    if (wordmark.hidden || !inscriptionBox?.height) return;
    const r = inscriptionBox,
      edges = [
        [0.733, 0.975],
        [0.426, 0.032],
        [0.867, 0.772],
        [0.177, 0.032],
      ];
    const cycle = (t + 0.46) / 3.9,
      [u, v] = edges[Math.floor(cycle) % edges.length];
    const flash = Math.max(0, 1 - Math.abs((cycle % 1) - 0.24) * 9) ** 2;
    if (flash < 0.01) return;
    const x = r.left + u * r.width,
      y = r.top + v * r.height,
      s = Math.min(11, 0.185 * r.height);
    halo(ctx, x, y, 3 * s, 1.15, mode === 2 ? "#ffffff" : "#b2ccff", 0.44 * flash);
    halo(ctx, x, y, 5 * s, 0.045, "#f9fbff", 0.63 * flash);
    glint(x, y, s * (0.29 + 0.86 * flash), flash);
  }

  // Each grain rests at its own position on a gently uneven ridge. Sweeping
  // through it releases an impulse along the stroke and a smaller upward one.
  // Grains drift back from above at staggered times instead of popping in.
  const grains = [],
    puffs = [];
  let lastPointer = null;
  let entropy = 27093;
  function sample() {
    entropy = (Math.imul(entropy, 1664525) + 1013904223) >>> 0;
    return entropy / 4294967296;
  }
  function setLedge() {
    const n = composer ? Math.min(420, Math.floor((composer.width - 40) * 0.47)) : 0;
    if (grains.length === n) return;
    grains.length = 0;
    puffs.length = 0;
    lastPointer = null;
    for (let i = 0; i < n; i++) {
      const u = (i + sample()) / n;
      const height = (0.5 + 0.5 * sin(41 * u + 2)) * 3.5 + 2.5 * (1 + cos(14 * u)) + 0.8;
      grains.push({
        u,
        level: sample() * height,
        size: 0.64 + sample() ** 2 * 2.05,
        dx: 0,
        dy: 0,
        vx: 0,
        vy: 0,
        phase: "rest",
        timer: 0,
      });
    }
  }
  function ledgeX(a) {
    return composer.left + 20 + (composer.width - 40) * a.u;
  }
  function ledgeY(a) {
    return composer.top - 1.4 - a.level;
  }
  function throwGrain(a, force, side) {
    a.phase = "lift";
    a.vx = (side * (62 + sample() * 125) + sample() * 62 - 31) * force;
    a.vy = -(84 + sample() * 171) * force;
    a.timer = 0.36 + sample() * 0.38;
  }
  function brush(x, y) {
    if (!composer || !grains.length) return;
    const start = lastPointer && t - lastPointer.t < 0.14 ? lastPointer : { x, y };
    const dx = x - start.x,
      dy = y - start.y;
    const length2 = dx * dx + dy * dy;
    const radius = 33 + Math.min(13, Math.sqrt(length2) * 0.31);
    if (
      Math.min(start.y, y) > composer.top + radius ||
      Math.max(start.y, y) < composer.top - radius - 16
    )
      return;
    let hits = 0;
    for (const a of grains) {
      if (a.phase !== "rest") continue;
      const gx = ledgeX(a),
        gy = ledgeY(a);
      const k = length2
        ? Math.min(1, Math.max(0, ((gx - start.x) * dx + (gy - start.y) * dy) / length2))
        : 1;
      const dist = Math.hypot(gx - start.x - k * dx, gy - start.y - k * dy);
      if (dist < radius) {
        throwGrain(
          a,
          1.22 - (0.56 * dist) / radius,
          Math.abs(dx) > 1 ? Math.sign(dx) : Math.sign(gx - x),
        );
        hits++;
      }
    }
    if (hits && puffs.length < 9)
      puffs.push({
        x: Math.max(composer.left + 15, Math.min(x, composer.left + composer.width - 15)),
        y: composer.top - 7,
        age: 0,
      });
  }
  function stepGrain(a, dt) {
    if (a.phase === "rest") return 1;
    a.timer -= dt;
    if (a.phase === "lift") {
      a.vx *= Math.exp(-dt * 2.1);
      a.vy += dt * (mode === 1 ? 565 : 315);
      a.dx += a.vx * dt;
      a.dy += a.vy * dt;
      if (a.timer <= 0 || a.dy > 4) {
        a.phase = "wait";
        a.timer = 1 + sample() * 4;
      }
      return Math.max(0, Math.min(1, a.timer * 4));
    }
    if (a.phase === "wait") {
      if (a.timer <= 0) {
        a.phase = "fall";
        a.timer = 2 + sample() * 2.7;
      }
      return 0;
    }
    if (a.timer <= 0) {
      a.dx = a.dy = 0;
      a.phase = "rest";
      return 1;
    }
    a.dx = sin(24 * a.u + 2 * a.timer) * a.timer * 4;
    a.dy = -a.timer * (mode === 1 ? 39 : 26);
    return Math.max(0, Math.min(1, 1.6 - a.timer * 0.32));
  }
  function paintLedge(dt) {
    if (!composer || !grains.length) return;
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, w, composer.top);
    ctx.clip();
    const color = ["#f2f7ff", "#b2ebff", "#d39639"][mode],
      aura = ["#9fcdff", "#54beff", "#ffc85e"][mode];
    for (const a of grains) {
      const opacity = stepGrain(a, dt);
      if (!opacity) continue;
      const x = ledgeX(a) + a.dx,
        y = ledgeY(a) + a.dy,
        r = a.size;
      if (r > 1.91) halo(ctx, x, y, 5 * r, 0.89, aura, opacity * 0.44);
      ctx.globalAlpha = opacity * (0.76 + 0.23 * sin(t * 2.2 + a.u * 80));
      ctx.fillStyle = color;
      if (mode === 1) {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, 2 * pi);
        ctx.fill();
        if (r > 1.5) {
          ctx.fillStyle = "#fff";
          ctx.fillRect(x - 0.5 * r, y - 0.5 * r, 0.96, 0.96);
        }
      } else if (mode === 0 && r > 1.86) glint(x, y, r * 1.85, opacity * 0.96);
      else if (mode === 2) {
        ctx.beginPath();
        ctx.moveTo(x - r, y);
        ctx.lineTo(x + 0.66 * r, y - 1.4 * r);
        ctx.lineTo(x + r, y);
        ctx.lineTo(x - 0.66 * r, y + 1.4 * r);
        ctx.fill();
      } else ctx.fillRect(x - r * 0.64, y - r * 0.64, r * 1.28, r * 1.28);
    }
    for (let i = puffs.length - 1; i >= 0; i--) {
      const puff = puffs[i];
      puff.age += dt;
      const k = puff.age / 0.42;
      if (k >= 1) {
        puffs.splice(i, 1);
        continue;
      }
      const x = puff.x,
        y = puff.y - 29 * k;
      halo(ctx, x, y, 21 + 30 * k, 0.66, aura, 0.62 * (1 - k));
      glint(x, y, (1 - k) * 8, 1 - k);
    }
    ctx.restore();
  }
  function draw(dt) {
    ctx.globalAlpha = 1;
    ctx.clearRect(0, 0, w, h);
    valley?.paint(t,w,h,d);
    fireworks?.draw(ctx, dt, w, h, composer, t >= quietUntil);
    details(dt);
    flight?.draw(ctx, dt);
    breeze?.draw(ctx, dt, w, h);
    // The portrait acknowledges a gesture with a brief catchlight.
    const eyeX = px - 0.163 * S, eyeY = py + 0.021 * S;
    const distance = Math.hypot(point.tx * w - eyeX, point.ty * h - eyeY);
    const near = point.v * Math.exp(-((distance / (0.17 * S)) ** 2));
    const flash = near * 0.75;
    if (flash > 0.02 && !reduced) {
      halo(ctx, eyeX, eyeY, S * 0.06, 0.8, mode === 2 ? "#f4af41" : "#85dfff", 0.8 * flash);
      halo(ctx, eyeX, eyeY, S * 0.12, 0.05, "#fff5de", 0.79 * flash);
      glint(eyeX, eyeY, S * 0.017 * flash, flash);
    }
    silverEdge();
    paintLedge(dt);
  }
  // Track the native refresh rate while the pointer or a wake is active.
  // On faster panels an untouched sky can skip alternating refreshes.
  function loop(now) {
    rid = 0;
    if (destroyed || reduced || document.hidden) return;
    if (point.v < 0.015 && !point.boost && t >= activeUntil && now - last < 12) {
      run();
      return;
    }
    const dt = last ? Math.max(0, Math.min((now - last) * 0.001, 0.085)) : 0;
    last = now;
    t += dt;
    point.v += (point.boost - point.v) * (1 - Math.exp(-dt * 12));
    point.boost *= Math.exp(-dt * 3.1);
    if (point.boost < 0.01) point.boost = 0;
    draw(dt);
    run();
  }
  function run() {
    if (!destroyed && !reduced && !rid && !document.hidden && loaded && w >= 2 && h >= 2)
      rid = requestAnimationFrame(loop);
  }
  function stop() {
    if (rid) cancelAnimationFrame(rid);
    rid = 0;
    last = 0;
  }
  function visibility() {
    if (document.hidden) { input(); stop(); }
    else {
      last = performance.now();
      run();
    }
  }
  function pointer(x, y) {
    if (reduced || destroyed || !w || !h || !Number.isFinite(x) || !Number.isFinite(y)) return;
    point.tx = x / w;
    point.ty = y / h;
    point.boost = 1;
    activeUntil = t + 1.68;
    breeze?.move(x, y, w, h);
    tide?.move(x, y, w, h);
    brush(x, y);
    lastPointer = { x, y, t };
  }
  function leave() {
    breeze?.leave();
    lastPointer = null;
    point.boost = 0;
  }
  function input() {
    leave();
    point.v = 0;
    puffs.length = 0;
    quietUntil = t + 1.8;
    resetEffects();
  }
  function destroy() {
    destroyed = true;
    resetEffects();
    stop();
    logo.onload = logo.onerror = null;
    document.removeEventListener("visibilitychange", visibility);
    for (const el of [sky, wordmark, display]) el.remove();
    valley?.destroy();
    haloCache.clear();
  }
  document.addEventListener("visibilitychange", visibility);
  grain.width = grain.height = 213;
  const gr = grain.getContext("2d"),
    noise = gr.createImageData(213, 213);
  seed = 739;
  for (let i = 0; i < noise.data.length; i += 4) {
    let n = rand() < 0.49 ? 0 : 255;
    noise.data[i] = noise.data[i + 1] = noise.data[i + 2] = n;
    noise.data[i + 3] = rand() * 12;
  }
  gr.putImageData(noise, 0, 0);
  if (!loaded) {
    logo.onload = () => {
      if (destroyed) return;
      portraitInk ??= extractInk(logo);
      loaded = true;
      if (w < 2 || h < 2) return;
      prepare();
      draw(0);
      run();
    };
    logo.src = LOGO_SRC;
  }
  return { resize, pointer, press, leave, destroy, input };
}
