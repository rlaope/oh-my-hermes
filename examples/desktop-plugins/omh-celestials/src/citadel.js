// Moonlit acropolis. Coordinates are local to the summit, with the main gate
// facing +z. The bridge, buildings and cliff footings all share the same datum.
function buildCitadel(m) {
  const { sin, cos, PI } = Math;
  const stone = 0x94a9cf,
    marble = 0xc9d7eb,
    dusk = 0x5871a3,
    deep = 0x304674;
  const slate = 0x334d91,
    ridge = 0x6a8dc8,
    gold = 0xe9bd72,
    lamp = 0xffcf88;
  const tau = 2 * PI;
  const oct = PI / 8;

  // A point on an oriented facade. Positive depth is toward the viewer.
  function frame(x, z, a) {
    const c = cos(a),
      s = sin(a);
    return (u, y, v = 0) => [x + c * u + s * v, y, z - s * u + c * v];
  }

  // The masonry recess, pointed panes and mullion occupy successive planes.
  function lancet(x, y, z, a, width, height, lit = true, pair = false) {
    const at = frame(x, z, a);
    function opening(u, b, r, h, depth, color, glow) {
      const left = at(u - r, b, depth),
        right = at(u + r, b, depth);
      const p = at(u + r, b + h - r * 1.29, depth),
        q = at(u - r, b + h - r * 1.29, depth);
      m.quad(left, right, p, q, color, glow);
      m.tri(q, p, at(u, b + h, depth), color, glow);
    }
    opening(0, y - 0.44, width * 0.5 + 0.57, height + 1.1, 0, 0x1c2d57, 0);
    const color = lit ? lamp : 0x637fb5;
    if (pair) {
      const r = (width - 0.56) * 0.25;
      for (const side of [-1, 1])
        opening(side * (r + 0.28), y, r, height - 0.66, 0.13, color, lit ? 1 : 0);
      m.box(x, y - 0.38, z, width + 1.9, 0.46, 1.4, marble, a);
    } else opening(0, y, width * 0.5, height, 0.13, color, lit ? 1 : 0);
  }

  // Keep the ribs on the actual facet intersections of the octagons.
  function ring(x, y, z, r, h, color, top = r, sides = 8) {
    m.tower(x, y, z, r, top, h, sides, color, PI / 2 - PI / sides);
  }
  function lantern(x, y, z, r, h, twin) {
    ring(x, y, z, r, h, stone);
    const reach = r * cos(oct) + 0.19;
    for (let j = 0; j < 8; j++) {
      const a = (j * tau) / 8;
      const at = frame(x, z, a);
      const [fx, , fz] = at(0, 0, reach);
      lancet(
        fx,
        y + h * 0.19,
        fz,
        a,
        twin ? Math.min(5.6, r * 0.49) : Math.min(2.65, r * 0.38),
        h * 0.63,
        (j + Math.round(x + y)) % 5 !== 0,
        twin,
      );
      const rib = at(r * sin(oct), y + h / 2, reach - 0.23);
      m.box(...rib, Math.max(0.9, r * 0.088), h + 0.15, 1.12, marble, a + oct);
    }
    ring(x, y - 0.54, z, r * 1.1, 1.18, marble);
    ring(x, y + h - 1.36, z, r * 1.03, 1.35, dusk, r * 1.15);
    ring(x, y + h - 0.1, z, r * 1.17, 0.78, marble);
  }
  function needle(x, y, z, r, h) {
    // Flared eaves, a steep faceted roof and a gilded spindle.
    const tip = y + h;
    ring(x, y, z, 1.29 * r, h * 0.145, ridge, r * 0.85);
    ring(x, y + h * 0.145, z, r * 0.85, h * 0.68, slate, r * 0.105);
    ring(x, y + h * 0.807, z, r * 0.166, h * 0.05, gold, r * 0.13);
    ring(x, y + h * 0.853, z, r * 0.123, h * 0.145, marble, 0.065);
    m.tower(x, tip - 0.94, z, 0.57, 0.085, 0.94, 5, gold, 0, 0.52);
    // A raised seam catches moonlight along every other fold.
    for (let i = 0; i < 4; i++) {
      const a = (tau * i) / 4 - oct,
        at = frame(x, z, a);
      m.tri(
        at(-0.47, y + h * 0.145, r * 0.86),
        at(0.47, y + h * 0.145, r * 0.86),
        at(0, y + h * 0.82, r * 0.134),
        0x94b3dc,
      );
    }
  }
  function turret(x, base, z, r, top, roof, body = stone) {
    const eave = top - roof;
    const arcade = Math.min(r * 1.92, (eave - base) * 0.48);
    ring(x, base, z, r * 0.97, eave - arcade - base + 0.1, body, r * 0.84);
    if (eave - arcade - base > 12) {
      for (const side of [-1, 0, 1]) {
        const a = (side * PI) / 4;
        const [u, , v] = frame(x, z, a)(0, 0, r * 0.9);
        lancet(
          u,
          base + (eave - arcade - base) * 0.31,
          v,
          a,
          1.56,
          Math.min(7, r * 0.87),
          side !== 1,
        );
      }
    }
    lantern(x, eave - arcade, z, r, arcade, false);
    needle(x, eave + 0.14, z, r, roof - 0.14);
  }

  // An open arcade. Each voussoir has front and back faces plus a curved
  // soffit under the deck. Its piers continue down to the cliff mesh.
  function causeway() {
    const angle = -0.45,
      n = 3,
      span = 21,
      y = 21,
      radius = 8.4;
    const at = frame(-109, -29, angle);
    function block(u, b, depth, width, height, thick, color) {
      m.box(...at(u, b, depth), width, height, thick, color, angle, color === lamp ? 1 : 0);
    }
    for (let i = 0; i <= n; i++) {
      const u = i * span;
      block(u, 7.5, 0, span - 2 * radius, 27, 10, dusk);
      block(u, -1, 0, 6.1, 10, 11.4, stone);
      block(u, 9, 0, 5.25, 1.4, 11.2, marble);
      for (const side of [-1, 1]) {
        block(u, 23, side * 4.35, 2, 5, 2, marble);
        if (side === 1) block(u, 25.6, side * 4.35, 1.46, 1.8, 1.46, lamp);
      }
      if (i === n) break;
      const center = u + span / 2;
      const edge = (step, depth, r = radius) =>
        at(center - r * cos((step * PI) / 10), 9 + r * sin((step * PI) / 10), depth);
      for (let k = 0; k < 10; k++) {
        const a = edge(k, 5),
          b = edge(k + 1, 5),
          c = edge(k + 1, -5),
          d = edge(k, -5);
        m.quad(a, b, c, d, deep);
        for (const s of [-1, 1]) {
          const v = 5 * s;
          const crest = (j) => at(center - radius * cos((j * PI) / 10), y, v);
          m.quad(edge(k, v), edge(k + 1, v), crest(k + 1), crest(k), s > 0 ? stone : dusk);
        }
        m.quad(
          edge(k, 5.12),
          edge(k + 1, 5.12),
          edge(k + 1, 5.12, radius + 1.25),
          edge(k, 5.12, radius + 1.25),
          marble,
        );
      }
    }
    block((n * span) / 2, 21, 0, n * span + 4, 1.9, 11.4, marble);
    for (const s of [-1, 1]) block((n * span) / 2, 22.7, s * 4.4, n * span + 3, 2.1, 1.15, stone);
  }
  causeway();

  // Terraces step up from the bridge to the octagonal crossing.
  m.box(-1, 5, 0, 121, 22, 79, dusk);
  m.box(-1, 16, 0, 123, 2, 81, marble);
  m.box(69, 3, -7, 58, 18, 55, dusk);
  m.box(69, 12, -7, 60, 1.8, 57, stone);
  ring(3, 15, -5, 45, 18, stone, 42);
  ring(3, 32, -5, 43.4, 2, marble);
  ring(3, 34, -5, 41.5, 2, dusk, 40.8);
  for (const [x, z, r, top] of [
    [-56, 28, 12, 24],
    [-56, -29, 11, 26],
    [52, -29, 14, 25],
    [53, 28, 12, 22],
    [98, -21, 10, 18],
    [91, 17, 10, 17],
    [-34, 40, 9, 19],
    [32, 40, 9, 19],
  ]) {
    ring(x, -6, z, r, top + 6, dusk, r * 0.91);
    ring(x, top - 2, z, r * 0.92, 2, stone, r * 1.06);
    ring(x, top, z, r * 1.08, 1.15, marble);
    for (const s of [-1, 0, 1]) {
      const a = (s * PI) / 4,
        [u, , v] = frame(x, z, a)(0, 0, r * 0.9);
      lancet(u, top - 9, v, a, 1.6, 4, s !== 1);
    }
  }

  // Main keep and four corner pinnacles, rising behind the great hall.
  ring(0, 30, 0, 22.5, 34, stone, 20);
  ring(0, 61, 0, 21.5, 3, marble);
  lantern(0, 64, 0, 18.2, 19, true);
  ring(0, 83, 0, 20.7, 7, slate, 14.2);
  lantern(0, 89.8, 0, 12.9, 23.7, true);
  ring(0, 113.6, 0, 15.2, 1.7, gold);
  needle(0, 115, 0, 13.5, 49);
  for (const [x, z, r, height, roof] of [
    [-17, 11, 5.6, 104, 25],
    [17, 11, 5.2, 98, 23],
    [-14, -14, 5.5, 120, 30],
    [14, -14, 5, 112, 25],
  ]) {
    turret(x, 33, z, r, height, roof, marble);
  }

  // A stepped silhouette leaves the central lantern clear from either side.
  for (const [x, b, z, r, top, roof] of [
    [-52, 16, -19, 10.2, 96, 32],
    [-38, 16, -7, 8.1, 119, 34],
    [-26, 31, -29, 4.7, 90, 25],
    [-56, 17, 3, 5.8, 76, 22],
    [-46, 15, 21, 8.7, 69, 24],
    [-30, 16, 14, 6.5, 84, 23],
    [28, 33, -13, 6.2, 91, 25],
    [44, 17, -22, 10.1, 127, 40],
    [57, 14, -14, 5, 107, 26],
    [39, 17, 8, 9, 87, 29],
    [55, 17, 17, 5.7, 70, 20],
    [76, 12, -16, 8.4, 81, 30],
    [92, 12, -23, 5.7, 59, 18],
    [91, 16, 17, 6.75, 48, 14],
  ])
    turret(x, b, z, r, top, roof);

  // Short palace wings with pitched tile roofs and rows of recessed windows.
  function hall(x, base, z, width, depth, h, rise) {
    const l = x - width / 2,
      r = x + width / 2,
      f = z + depth / 2,
      b = z - depth / 2,
      e = base + h;
    m.box(x, base + h / 2, z, width, h, depth, stone);
    m.box(x, e - 0.8, z, width + 1.4, 1.6, depth + 1.4, marble);
    for (const side of [l, r]) {
      m.tri([side, e, b], [side, e, f], [side, e + rise, z], dusk);
    }
    m.quad([l - 1, e, f + 1], [r + 1, e, f + 1], [r + 1, e + rise, z], [l - 1, e + rise, z], slate);
    m.quad([r + 1, e, b - 1], [l - 1, e, b - 1], [l - 1, e + rise, z], [r + 1, e + rise, z], ridge);
    m.box(x, e + rise, z, width + 2, 0.84, 1.35, gold);
    for (let u = l + 3.5; u < r - 2.2; u += 5.6)
      lancet(u, base + h * 0.27, f + 0.17, 0, 1.92, h * 0.51, Math.cos(u) > 0.05);
  }
  hall(-39, 16, 5, 38, 23, 25, 12);
  hall(60, 12, -1, 52, 19, 21, 12);
  hall(68, 12, 14, 34, 11, 13, 6);
  hall(1, 17, 25, 63, 23, 24, 13);

  // Processional front. A vaulted sanctuary, rose window and gilded radial
  // tracery are framed by two bell towers and the lower gate.
  for (const x of [-21, 23]) turret(x, 14, 34, 6.9, x < 0 ? 72 : 77, 20);
  m.box(1, 37, 35, 26, 42, 14, marble);
  m.tri([-12, 58, 42], [14, 58, 42], [1, 74, 42], stone);
  m.tri([14, 58, 28], [-12, 58, 28], [1, 74, 28], dusk);
  for (const s of [-1, 1]) {
    const edge = 1 + s * 14.6;
    m.quad([edge, 57, 43], [edge, 57, 26], [1, 74, 26], [1, 74, 43], slate);
    m.quad([edge, 57, 43.15], [1, 74, 43.15], [1, 71.7, 43.15], [edge, 54.7, 43.15], gold);
    m.box(1 + s * 11.5, 38, 42.4, 2.5, 41, 2, stone);
    lancet(1 + s * 7, 21, 42.2, 0, 2.2, 14, true);
  }
  lancet(1, 18.5, 42.2, 0, 7.4, 18.6, true, true);
  const rose = (k, r, z) => [1 + r * cos((k * tau) / 12), 48 + r * sin((k * tau) / 12), z];
  for (let k = 0; k < 12; k++) {
    m.tri([1, 48, 42.2], rose(k, 8.5, 42.2), rose(k + 1, 8.5, 42.2), dusk);
    m.tri([1, 48, 42.37], rose(k + 0.11, 6.8, 42.37), rose(k + 0.89, 6.8, 42.37), lamp, 1);
    m.quad(
      rose(k, 7.3, 42.5),
      rose(k, 8, 42.5),
      rose(k + 1, 8, 42.5),
      rose(k + 1, 7.3, 42.5),
      gold,
    );
  }
  m.box(1, 5.8, 41, 25, 23.6, 11, stone);
  m.box(1, 17.5, 41, 27, 1.2, 12.6, marble);
  lancet(1, 0, 46.7, 0, 8.5, 15.4, true, true);
  for (let i = 0; i < 6; i++)
    m.box(1, -2.7 - 0.38 * i, 47.5 + i * 1.23, 12 + i * 1.1, 6.6 - 0.76 * i, 1.32, marble);
}
