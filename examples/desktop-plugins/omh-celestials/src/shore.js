// A tiny Cycladic port in the still landscape layer. Local heights are
// measured up from the seawall, with the moon illuminating west-facing walls.
function paintShore(g, w, h) {
  if (!(w > 0 && h > 0)) return;
  const sx = (0.36 * w) / 450, sy = Math.min((0.095 * h) / 80, sx * 1.2);
  g.save();
  g.translate(0.64 * w, 0.68 * h);
  g.scale(sx, sy);
  let seed = 6689;
  const rand = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  function polygon(color, corners) {
    g.beginPath();
    g.moveTo(corners[0], -corners[1]);
    for (let i = 2; i < corners.length; i += 2) g.lineTo(corners[i], -corners[i + 1]);
    g.closePath();
    g.fillStyle = color;
    g.fill();
  }
  function lamp(x, y, size) {
    const glow = g.createRadialGradient(x, -y, 0, x, -y, size * 5);
    glow.addColorStop(0, "#fff3bfaa");
    glow.addColorStop(0.24, "#ffc67357");
    glow.addColorStop(1, "#ffbd5900");
    g.fillStyle = glow;
    g.fillRect(x - 5 * size, -y - 5 * size, 10 * size, 10 * size);
    g.fillStyle = "#fff4cb";
    g.fillRect(x - size / 2, -y - size * 0.66, size, size * 1.32);
  }
  function cypress(x, base, height) {
    const tip = x + height * (rand() - 0.5) * 0.11;
    const r = height * 0.108;
    g.fillStyle = "#142e52";
    g.fillRect(x - 0.46, -base - height / 2, 0.92, height / 2);
    g.beginPath();
    g.moveTo(tip, -base - height);
    g.bezierCurveTo(x - r, -base - height * 0.62, x - 1.6 * r, -base - height * 0.12, x, -base - height * 0.11);
    g.bezierCurveTo(x + 1.7 * r, -base - height * 0.12, x + 0.6 * r, -base - height * 0.76, tip, -base - height);
    g.fill();
  }

  // The same whitewash falls into deeper blue near the waterfront.
  const plaster = ["#8caad0", "#acc7e4", "#8ba9cc", "#7697be", "#9db7d4", "#5b80ae"];
  function house(x, base, width, height, chapel = false) {
    const top = base + height;
    const front = width * (0.56 + 0.17 * rand());
    g.fillStyle = chapel ? "#d1dfed" : plaster[Math.floor(rand() * plaster.length)];
    g.fillRect(x, -top, front, height);
    polygon("#395d8d", [x + front, top, x + width, top - 1.8, x + width, base, x + front, base]);
    polygon("#d2e3f2", [x, top, x + front, top, x + width, top - 1.8, x + front, top - 1, x, top - 1]);
    const door = x + front * 0.35;
    g.fillStyle = "#1e4069";
    g.fillRect(door, -base - height * 0.5, front * 0.21, height * 0.5);
    if (width > 12) {
      const pane = x + front + 0.42 * (width - front);
      if (rand() < 0.71) lamp(pane, base + height * 0.59, 1.18);
      else g.fillRect(pane, -base - height * 0.7, 1.6, 2.1);
    }
    if (!chapel) return;
    const r = width * 0.32, cx = x + front * 0.66;
    const dome = g.createLinearGradient(cx - r, 0, cx + r, 0);
    dome.addColorStop(0, "#d3ecff");
    dome.addColorStop(0.22, "#6da6db");
    dome.addColorStop(0.6, "#336dad");
    dome.addColorStop(1, "#153e74");
    g.fillStyle = dome;
    g.beginPath();
    g.ellipse(cx, -top, r, r * 1.13, 0, Math.PI, Math.PI * 2);
    g.fill();
    g.fillStyle = "#dcecff";
    g.fillRect(cx - r - 0.6, -top - 0.35, 2 * r + 1.2, 1.05);
    g.fillRect(cx - 0.47, -top - r * 1.13 - 3.5, 0.94, 3.8);
    g.fillRect(cx - 1.6, -top - r * 1.13 - 2.5, 3.2, 0.76);
    lamp(door + front * 0.1, base + height * 0.37, 1.65);
  }

  // Two overlapping ridges leave open rock and cypress between the terraces.
  polygon("#37567e", [-115, 0, -48, 3, 12, 2, 73, 8, 114, 13, 169, 9, 263, 19, 450, 5, 450, 0]);
  for (const x of [-77, -69, -32, 5, 15, 18, 39, 62, 80, 111]) lamp(x, 1 + rand() * 2, 0.6 + rand() * 0.5);
  polygon("#233f68", [18, 0, 68, 5, 106, 8, 136, 18, 179, 25, 205, 38, 227, 42,
    246, 49, 274, 48, 307, 37, 323, 34, 352, 37, 380, 30, 407, 15, 450, 10, 450, 0]);
  for (const tree of [[161, 17, 17], [167, 20, 20], [216, 36, 18], [222, 38, 25],
    [228, 39, 19], [282, 40, 20], [323, 31, 18], [375, 30, 22], [381, 24, 18]]) cypress(...tree);
  for (const block of [[178, 21, 18, 10], [197, 29, 17, 15], [227, 37, 17, 12],
    [243, 44, 27, 19, true], [268, 41, 13, 13], [291, 33, 19, 11], [309, 32, 13, 8],
    [336, 33, 19, 12, true], [354, 30, 16, 9], [384, 16, 17, 11]]) house(...block);
  polygon("#183659", [38, 0, 96, 7, 156, 13, 198, 25, 224, 26, 259, 35, 286, 27,
    312, 21, 341, 27, 361, 20, 392, 14, 419, 15, 450, 4, 450, 0]);
  for (const block of [[114, 8, 15, 8], [143, 10, 17, 11], [163, 12, 15, 8], [180, 16, 20, 10],
    [212, 21, 22, 12], [236, 24, 17, 12], [254, 28, 21, 11], [273, 23, 12, 14],
    [298, 15, 19, 12], [332, 19, 23, 11], [357, 15, 16, 11], [402, 12, 19, 9]]) house(...block);
  for (const tree of [[133, 6, 18], [206, 12, 19], [291, 14, 23], [327, 9, 22], [395, 9, 17]]) cypress(...tree);
  polygon("#102b4f", [34, 0, 88, 6, 143, 8, 169, 13, 193, 10, 254, 19, 302, 11, 350, 12,
    377, 6, 417, 10, 450, 4, 450, 0]);
  for (const block of [[83, 3, 14, 7], [104, 2, 18, 9], [151, 4, 15, 9], [169, 4, 19, 11],
    [216, 4, 15, 10], [233, 8, 17, 12], [269, 3, 23, 10], [308, 3, 17, 10],
    [350, 3, 15, 8], [378, 2, 11, 7]]) house(...block);
  g.fillStyle = "#102945";
  g.fillRect(64, -3.2, 356, 3.2);
  g.fillStyle = "#668cb0";
  g.fillRect(64, -3.2, 333, 0.76);
  for (const x of [71, 93, 110, 143, 157, 184, 211, 236, 262, 285, 300, 337, 364, 391, 420]) {
    lamp(x, 4.5, 1.04 + 0.81 * rand());
  }
  // Reflections stretch in depth, breaking into wider, dimmer facets nearby.
  for (const [x, depth] of [[71, 26], [110, 39], [157, 32], [184, 61], [236, 41],
    [262, 83], [285, 42], [337, 58], [391, 38]]) {
    for (let i = 0; i < 28; i++) {
      const k = rand() ** 1.7;
      const length = (1 + 8 * rand()) * (0.72 + k);
      const offset = (rand() - 0.5) * (3 + k * 14);
      g.globalAlpha = (0.16 + 0.55 * rand()) * (1 - k);
      g.fillStyle = i % 3 ? "#ffe6af" : "#d3f2ff";
      g.fillRect(x + offset - length / 2, 1 + depth * k, length, 0.6 + rand() * 0.62);
    }
  }
  g.restore();
}
