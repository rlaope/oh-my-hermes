// World units, +Y up and +Z towards the water/viewer. All details share the
// parent mesh so even the individual flutes and windows need no extra draws.
function mediterraneanCypress(m, x, y, z, height, night) {
  const r = height * .105;
  m.tower(x, y, z, r * .26, r * .18, height * .26, 6, night ? 0x373351 : 0x88603f);
  const color = night ? 0x254365 : 0x436c59;
  m.tower(x, y + height * .12, z, r * .52, r, height * .22, 8, color);
  m.tower(x, y + height * .34, z, r, r * .65, height * .36, 8, color);
  m.tower(x, y + height * .70, z, r * .65, .06, height * .30, 8, night ? 0x315677 : 0x527860);
}

function buildSanctuary(m) {
  const marble = 0xffeed1, white = 0xfff7e3, shade = 0xcfb896;
  const gold = 0xe9a54e, light = 0xffdb80, bronze = 0x97592f;
  // A pair of terraces bookend the processional stairs.
  m.box(0, 2, -4, 222, 4, 90, shade);
  m.box(0, 4.3, -4, 224, 1, 91, marble);
  for (const side of [-1, 1]) {
    m.box(side * 89, 7.4, -8, 43, 5.2, 80, 0xc59b78);
    m.box(side * 89, 10.5, -8, 44, 1.2, 81, white);
    for (let i = 0; i < 7; i++) {
      m.box(side * (71 + i * 6), 7.4, 32, 1.8, 5.2, 1.5, shade);
    }
    for (const [x, z, h] of [[73, 19, 30], [102, 16, 33], [107, 8, 24], [94, -6, 23]]) {
      mediterraneanCypress(m, side * x, 11, z, h + side * 3, false);
    }
  }
  for (let i = 0; i < 9; i++) {
    m.box(0, .95 * (i + 1), 49 - i * 2.2, 65 - 1.4 * i, 1.9 * (i + 1), 2.25, marble);
  }
  for (let i = 0; i < 4; i++) {
    m.box(0, 6.35 + i * 3.1, -7 - i * .32, 138 - i * 3, 3.1, 78 - i * .64, marble);
  }

  function column(x, z, base, scale) {
    const ring = (at, r1, r2, height, color) =>
      m.tower(x, base + at * scale, z, r1 * scale, r2 * scale, height * scale, 12, color);
    m.box(x, base + scale, z, 11 * scale, 2 * scale, 11 * scale, white);
    ring(2, 5.3, 4.6, 2, shade);
    ring(4, 4.9, 4.5, 1.4, light);
    // Taper the shaft and carve the grooves into its actual cross section.
    const edge = (index, top) => {
      const theta = index * Math.PI / 16;
      const r = (top ? 3.5 : 4.35) * scale * (index % 2 ? .895 : 1);
      return [x + r * Math.cos(theta), base + (top ? 53 : 5.4) * scale, z + r * Math.sin(theta)];
    };
    for (let i = 0; i < 32; i++) {
      m.quad(edge(i, false), edge(i, true), edge(i + 1, true), edge(i + 1, false), marble);
    }
    ring(53, 3.8, 4.1, 1.4, gold);
    ring(54.4, 4, 5.7, 3, white);
    m.box(x, base + 58.7 * scale, z, 11.7 * scale, 2.6 * scale, 11.7 * scale, white);
  }

  // Recessed naos with bronze double doors and a gilded surround.
  m.box(0, 47.2, -9, 89, 60, 39, 0xab8265);
  m.box(0, 38.2, 11, 26, 42, 2.5, bronze);
  m.box(0, 60, 11, 30, 3, 4, gold);
  for (const s of [-1, 1]) {
    m.box(s * 13, 38.2, 12, 2, 42, 3, gold);
    m.box(s * 5.7, 37.4, 12.4, 10.4, 39, .6, 0x593a32);
    for (let i = 0; i < 3; i++) {
      m.box(s * 5.7, 24.4 + 12.5 * i, 13, 7.3, 9, 1, bronze);
    }
    for (let i = 1; i <= 3; i++) column(s * 56, 24 - 15 * i, 17.2, 1);
    for (let i = 0; i < 8; i++) column(-56 + 16 * i, -6 + s * 30, 17.2, 1);
  }
  m.box(0, 79, -6, 126, 3.6, 75, marble);
  m.box(0, 83.2, -6, 125, 4.8, 73, bronze);
  m.box(0, 86.4, -6, 129, 1.6, 76, gold);
  m.box(0, 88.3, -6, 133, 2.2, 78, white);
  for (let i = -15; i <= 15; i++) {
    m.box(4 * i, 83.2, 31.1, 2.2, 4.8, 1.3, i % 2 ? shade : light);
  }
  for (let i = 0; i < 16; i++) m.box(-63, 83.2, 28 - i * 4.5, 2, 4.8, 2.3, marble);

  // Sloped tiled roof with a deep tympanum and raised raking cornice.
  for (const z of [-45, 33]) {
    m.tri([-66, 89.4, z], [66, 89.4, z], [0, 111.4, z], 0xbb7040);
  }
  for (const s of [-1, 1]) {
    const p = (x, y, z) => [s * x, 111.4 - x / 3 + y, z];
    m.quad(p(0, 2, -46), p(69, 2, -46), p(69, 2, 34), p(0, 2, 34), 0xcd8244);
    for (let i = 0; i < 3; i++) {
      m.quad(p(0, i - 1, 34), p(69, i - 1, 34), p(69, i, 34), p(0, i, 34),
        [gold, white, light][i]);
    }
    m.box(s * 68.4, 89, -6, 1.3, 3, 80, gold);
    // Overlapping, swept feathers on either side of the sun disk.
    for (let i = 0; i < 5; i++) {
      const x = 9 + 5.5 * i, y = 100.5 - 1.9 * i;
      const spine = [s * (x + 4), y - .8, 35.7];
      const root = [s * (x - 4), 90.4, 33.2], tip = [s * (x + 12), y + 1, 33.3];
      m.tri(root, spine, tip, white);
      m.tri(root, [s * (x + 6), y - 3.2, 33.2], spine, light);
    }
    m.tower(s * 65, 92, 30, 2.7, 1.2, 3, 8, light);
    m.tower(s * 65, 95, 30, 2.1, .15, 5.5, 8, gold);
  }
  for (let i = 0; i < 20; i++) {
    const disk = (j, r, z) => [r * Math.cos(j * Math.PI / 10), 98 + r * Math.sin(j * Math.PI / 10), z];
    m.tri([0, 98, 37], disk(i, 6, 34), disk(i + 1, 6, 34), light, .28);
    if (i < 10) m.tri(disk(i, 6, 34), disk(i + .5, 9.4, 34), disk(i + 1, 6, 34), gold);
  }
  m.box(0, 114, 29, 7, 2.5, 7, marble);
  m.tower(0, 115, 29, 2, 3.6, 4, 8, gold);
  m.tower(0, 119, 29, 3.6, .12, 8, 8, light);

  // Smaller open shrines to either side, with lit braziers at the stair.
  for (const s of [-1, 1]) {
    const x = 88 * s;
    m.box(x, 12.5, -26, 36, 3, 32, marble);
    for (const dx of [-12, 0, 12]) {
      for (const z of [-36, -16]) column(x + dx, z, 14, .52);
    }
    m.box(x, 47, -26, 35, 3.6, 29, white);
    m.box(x, 49.4, -26, 37, 1.2, 30, gold);
    m.tower(x, 50, -26, 22, 2, 10, 4, 0xd89754, Math.PI / 4);
    m.tower(x, 60, -26, 1.6, .12, 5, 8, light);
    m.box(s * 41, 11.5, 35, 9, 13.4, 9, shade);
    m.box(s * 41, 19, 35, 10, 2, 10, white);
    m.tower(s * 41, 20, 35, 2.4, 5, 4, 10, gold);
    m.tower(s * 41, 24, 35, 3.4, .1, 7, 8, 0xffcc64, 0, 1);
  }
}

function buildHarbor(m) {
  // A tapering headland behind the quay, with trees and shore rocks.
  for (const side of [-1, 1]) {
    for (let i = 0; i < 34; i++) {
      const r = i / 34;
      const x = side * (108 + i * 3.6);
      const z = -31 + Math.sin(i * 4.32) * 18;
      const h = (17 + 8 * Math.sin(i * .54)) * (1 - r);
      m.tower(x,-7,z,20,4,h+7,7,i % 2 ? 0x42658c : 0x324c79);
      if (i % 4 === 1 && r < .7) mediterraneanCypress(m,x,h-2,z,10+10*(1-r),true);
    }
  }
  const ivory = 0xc3d5ed, cornice = 0xe1ecfa, blue = 0x3973be, deep = 0x263e70;
  const lamp = 0xffd79c, stone = 0x7286a5;
  const plaster = [0xaec3dd, 0x8eaaca, 0xc2d3e5, 0x95b4d5, 0xafbfdb];

  // Overlapping irregular rock shelves grow up behind the quay. Flat crowns
  // support the terraces while the exposed edges break up the cliff profile.
  function shelf(x, y, z, w, d, color) {
    const rim = [[-.48, -.43], [.38, -.5], [.48, -.25], [.49, .30],
      [.38, .48], [.09, .44], [-.10, .50], [-.43, .42], [-.49, .18]];
    const points = rim.map(([u, v]) => [x + w * u, y, z + d * v]);
    const foot = rim.map(([u, v], i) => [x + w * u * 1.04, -5, z + d * v * 1.05 + i % 2]);
    for (let i = 0; i < points.length; i++) {
      const j = (i + 1) % points.length;
      m.tri([x, y, z], points[j], points[i], color);
      m.tri(points[i], points[j], foot[i], color);
      m.tri(foot[i], points[j], foot[j], i % 2 ? color : 0x516582);
    }
  }
  shelf(0, 3, -44, 285, 78, 0x3f5576);
  shelf(18, 13, -48, 234, 62, 0x475c80);
  shelf(36, 25, -54, 196, 51, 0x53678a);
  shelf(55, 39, -62, 134, 39, 0x586e91);
  shelf(50, 53, -69, 85, 24, 0x627799);
  m.box(0, -.8, -10, 269, 8.4, 19, stone);
  m.box(0, 3.7, -10, 270, .8, 20, ivory);

  // Windows, shutters and balconies share each house's local rotation.
  let houseIndex = 0;
  function house(x, base, front, width, height, depth, yaw = 0) {
    const n = houseIndex++;
    function block(u, y, v, w, h, d, color, glow = 0) {
      m.box(x + u * Math.cos(yaw) + v * Math.sin(yaw), base + y,
        front + v * Math.cos(yaw) - u * Math.sin(yaw), w, h, d, color, yaw, glow);
    }
    block(0, height / 2 - 1, -depth / 2, width, height + 2, depth, plaster[n % 5]);
    block(0, height + .4, -depth / 2, width + .9, .9, depth + .9, cornice);
    if (n % 3 === 1) block(width * .24, height + 2, -depth * .7, 2.8, 3, 3, ivory);
    const floors = height >= 17 ? 2 : 1;
    const count = Math.max(2, Math.floor(width / 6));
    for (let j = 0; j < floors; j++) {
      for (let i = 0; i < count; i++) {
        const u = width * ((i + .5) / count - .5);
        const door = !j && i === n % count;
        const y = door ? 3.2 : (j + .54) * height / floors;
        const lit = (i * 7 + n * 3 + j) % 5 < 3;
        block(u, y, .18, 3.1, door ? 6.4 : 4.2, .54, deep);
        if (lit) block(u, y + (door ? 1.4 : 0), .5, 2.15, 3.1, .2, lamp, 1);
        if (!door) block(u, y - 2.3, .55, 3.7, .5, 1, ivory);
      }
    }
    if (floors === 2 && n % 3) {
      const y = height / 2;
      block(0, y, 1.8, width * .78, .8, 3.8, ivory);
      block(0, y + 3, 3.4, width * .78, .55, .6, blue);
      for (let j = -3; j <= 3; j++) block(width * .125 * j, y + 1.6, 3.4, .42, 2.7, .4, deep);
    }
    for (const side of [-1, 1]) {
      block(side * (width / 2 + .1), height * .56, -depth * .52, .3, 3.7, 2.4,
        n % 2 ? deep : lamp, n % 2 ? 0 : .86);
    }
  }

  function chapel(x, base, z, r) {
    house(x, base, z + r * 1.2, r * 2.45, r * 1.55, r * 2.35);
    const drum = base + r * 1.55 + .8;
    m.tower(x, drum, z, r, r, r * .86, 20, ivory);
    for (let i = 0; i < 12; i++) {
      const a = (i + .5) * Math.PI / 6;
      m.box(x + r * Math.sin(a), drum + .44 * r, z + r * Math.cos(a),
        r * .16, r * .42, .48, i % 3 ? lamp : blue, a, i % 3 ? .94 : 0);
    }
    const rim = drum + r * .86;
    m.tower(x, rim, z, r * 1.08, r * 1.08, 1, 20, cornice);
    const shades = [0x2858a3, 0x346ec6, 0x468ad9, 0x5899e5, 0x75b6fb, 0x97ceff];
    for (let i = 0; i < 6; i++) {
      const a = i * Math.PI / 12, b = (i + 1) * Math.PI / 12;
      m.tower(x, rim + 1 + r * Math.sin(a), z, r * Math.cos(a),
        Math.max(.08, r * Math.cos(b)), r * (Math.sin(b) - Math.sin(a)), 20, shades[i], 0, .14);
    }
    m.box(x, rim + r + 3.5, z, .85, 5.2, .85, lamp, 0, .75);
    m.box(x, rim + r + 4, z, 3.3, .78, .85, lamp, 0, .75);
  }

  // Offset terraces leave sightlines through the houses to the church drums.
  chapel(50, 53, -68, 13);
  house(22, 53, -60, 17, 13, 16, -.12);
  house(77, 53, -60, 16, 16, 12, .08);
  house(2, 39, -47, 15, 17, 15, .14);
  house(30, 39, -46, 16, 12, 12, .04);
  house(65, 39, -44, 20, 14, 12, -.11);
  house(96, 39, -49, 18, 18, 16, .16);
  house(111, 39, -52, 12, 10, 14, .14);
  chapel(-31, 25, -48, 9);
  house(-9, 25, -33, 17, 10, 15, -.14);
  house(12, 25, -35, 17, 19, 13, -.07);
  house(40, 25, -33, 19, 16, 13, .1);
  house(77, 25, -31, 21, 19, 13, .13);
  house(100, 25, -35, 16, 12, 14, -.08);
  chapel(118, 25, -43, 6.6);
  house(-83, 13, -26, 17, 12, 15, -.12);
  house(-65, 13, -23, 14, 17, 11, .17);
  house(-43, 13, -21, 22, 11, 13);
  house(-14, 13, -22, 18, 15, 12, -.09);
  house(7, 13, -20, 18, 10, 11, .09);
  house(28, 13, -22, 20, 17, 11, .04);
  house(55, 13, -20, 19, 21, 13, -.06);
  house(89, 13, -23, 17, 14, 12, .16);
  house(109, 13, -20, 19, 10, 11, .07);
  for (const [x, w, h, z] of [[-120, 12, 8, -9], [-101, 16, 11, -6], [-77, 19, 9, -8],
    [-47, 17, 12, -7], [-25, 16, 15, -6], [6, 17, 11, -7], [28, 16, 8, -8],
    [48, 18, 13, -5], [70, 17, 10, -9], [98, 17, 12, -8], [121, 15, 9, -6]]) {
    house(x, 4.1, z, w, h, 11, .09 * Math.sin(x));
  }
  for (const [x, y, z, h] of [[-110, 3, -29, 17], [-55, 25, -52, 20], [-48, 25, -51, 26],
    [-14, 39, -60, 18], [12, 53, -70, 25], [33, 53, -68, 22], [91, 39, -68, 33],
    [97, 39, -71, 28], [117, 39, -59, 16], [60, 25, -36, 21], [-5, 13, -25, 14],
    [-60, 4, -12, 17], [82, 4, -11, 16], [132, 3, -26, 20]]) {
    mediterraneanCypress(m, x, y - 2, z, h, true);
  }

  function stairs(x, y, z, rise, run, width) {
    const n = Math.ceil(rise / 1.2);
    for (let i = 0; i < n; i++) {
      const h = rise * (i + 1) / n;
      m.box(x, y + h / 2, z - run * (i + .5) / n, width, h, run / n + .02, ivory);
    }
  }
  stairs(-60, 4, -1, 9, 20, 6);
  stairs(-9, 4, -1, 9, 22, 8);
  stairs(84, 4, -1, 9, 22, 7);
  stairs(-25, 13, -18, 12, 20, 8);
  stairs(72, 13, -17, 12, 18, 8);
  stairs(28, 25, -29, 14, 19, 8);
  stairs(46, 39, -42, 14, 16, 8);
  stairs(-81, -.5, 8, 4.6, 9, 17);
  for (const x of [-121, -94, -47, -14, 19, 56, 91, 126]) {
    m.tower(x, 4, -1, .6, .4, 4.4, 6, deep);
    m.box(x, 9.1, -1, 1.6, 1.9, 1.6, lamp, 0, 1);
    m.tower(x, 10, -1, 1.5, .12, 1, 6, deep);
  }
  for (const x of [-37, 72]) {
    m.box(x, 2.6, 7, 11, 1.4, 16, 0x998378);
    for (const dx of [-5, 5]) {
      for (const z of [2, 8, 14]) m.tower(x + dx, -4, z, .8, .75, 8.5, 7, 0x61566a);
    }
  }
}
