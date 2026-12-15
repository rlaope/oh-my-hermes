// A headland in the same haze as the far ridges. All measurements below
// share the temple's 126-unit span and the upper landing of the path.
function paintOlympus(g, w, h) {
  if (w < 1 || h < 1) return;
  const scale = Math.min(w * 0.125, h * 0.2) / 126;
  g.save();
  g.translate(0.78 * w, 0.705 * h);
  g.scale(scale, scale);
  function shape(ink, ...points) {
    g.fillStyle = ink;
    g.beginPath();
    g.moveTo(points[0], points[1]);
    for (let i = 2; i < points.length; i += 2) g.lineTo(points[i], points[i + 1]);
    g.closePath();
    g.fill();
  }
  function wash(color, start, end) {
    const fade = g.createLinearGradient(0, start, 0, end);
    fade.addColorStop(0, color);
    fade.addColorStop(1, color + "00");
    return fade;
  }
  const cold = "#798db9",
    dusk = "#647ba7",
    ivory = "#fff5dc",
    sky = "#cbd6eb";
  const rock = wash("#7288b1", -1, 66);
  const slate = wash("#566c97", -6, 55);
  const chalk = wash("#ced6e6", 0, 54);
  const sun = wash("#fff3d5", -9, 37);

  // The switchback enters the ridge on the sunlit, broken left face.
  shape(
    rock,
    -185,
    57,
    -143,
    37,
    -130,
    35,
    -117,
    19,
    -93,
    16,
    -82,
    5,
    -65,
    1,
    -34,
    -5,
    65,
    -5,
    76,
    1,
    90,
    3,
    96,
    11,
    115,
    15,
    126,
    28,
    151,
    37,
    172,
    70,
    -185,
    70,
  );
  shape(slate, 18, 1, 67, -5, 86, 4, 79, 7, 84, 22, 95, 41, 77, 31, 70, 55, 14, 55);
  shape(
    chalk,
    -132,
    45,
    -112,
    21,
    -89,
    17,
    -80,
    8,
    -45,
    0,
    -13,
    0,
    -45,
    16,
    -42,
    21,
    -78,
    25,
    -86,
    32,
  );
  shape(chalk, 55, 26, 69, 0, 76, 3, 68, 6, 67, 22, 63, 18);
  shape(slate, -143, 51, -117, 23, -118, 39, -104, 30, -90, 25, -100, 55);
  for (let i = 0; i < 17; i++) {
    const x = -86 + i * 11.4,
      y = Math.max(0, Math.abs(x) - 52) * 0.27;
    const depth = 15 + 14 * (1 + Math.cos(i * 7.75));
    shape(
      i % 3 === 0 ? chalk : slate,
      x,
      y + 2,
      x + 9,
      y,
      x + 5,
      y + 5,
      x + 4,
      depth * 0.53,
      x - 1,
      depth,
    );
  }
  shape(sun, -118, 21, -85, 15, -81, 7, -49, 1, -68, 8, -92, 18);
  const riser = wash("#8497be", 1, 37);
  for (let i = 0; i < 18; i++) {
    const x = -25 - 2.3 * i - (i > 7 ? 7 : 0),
      y = i * 1.93,
      width = 17 + i * 0.57;
    const extra = i === 8 ? 8 : 0;
    shape(riser, x, y, x + width + extra, y, x + width - 1, y + 2, x - 2, y + 2);
    shape(sun, x, y, x + width + extra, y, x + width - 2, y + 0.85, x - 2, y + 0.85);
  }

  // Narrow cypresses indicate scale without framing the temple symmetrically.
  for (const [x, height, base] of [
    [-100, 16, 16],
    [-90, 35, 10],
    [-82, 24, 9],
    [-73, 40, 6],
    [73, 22, 3],
    [81, 32, 6],
    [96, 14, 14],
  ]) {
    const r = height * 0.094;
    g.fillStyle = slate;
    g.fillRect(x - 0.6, base - 9, 1.2, 11);
    g.beginPath();
    g.moveTo(x, base - height);
    g.bezierCurveTo(x - r * 0.8, base - height * 0.69, x - r * 1.85, base - 4, x - 0.5, base - 4);
    g.bezierCurveTo(x + r * 1.5, base - 4, x + r * 0.64, base - height * 0.61, x, base - height);
    g.fill();
    shape(chalk, x, base - height, x - r * 0.77, base - height * 0.4, x - r * 0.82, base - 6);
  }

  // Receding side aisle, the inset cella and its doorway.
  shape(cold, -57, -44, 34, -44, 59, -41, 59, -8, 32, -5, -57, -5);
  shape(dusk, 29, -44, 59, -41, 59, -8, 29, -5);
  shape("#94a6c7", -46, -42, 20, -42, 20, -5, -46, -5);
  shape(dusk, -22, -32, -8, -32, -8, -5, -22, -5);
  shape("#536b99", -58, -43, 32, -43, 25, -36, -58, -39);
  for (let i = 1; i <= 6; i++) {
    const x = 30 + i * 4.8,
      y = -42 + i * 0.36;
    shape("#acbfdf", x - 1.3, y, x + 1, y, x + 1.35, -6 - i * 0.35, x - 1.45, -6 - i * 0.35);
    shape(sky, x - 1.75, y, x + 1.75, y, x + 1, y + 2, x - 1, y + 2);
  }
  // Doric shafts swell slightly below their necks. The left arris
  // catches the low sun and the right half of each flute stays cool.
  for (let i = 0; i < 8; i++) {
    const x = -57 + i * 12.4;
    shape("#becde5", x - 2.5, -39, x + 2.5, -39, x + 3.35, -6, x - 3.4, -6);
    shape(ivory, x - 2.55, -39, x + 0.5, -39, x + 1, -6, x - 3.35, -6);
    shape("#edd8ae", x - 1.9, -38, x - 1.3, -38, x - 1.52, -6, x - 2.36, -6);
    shape("#eff3f9", x + 0.5, -38, x + 1.6, -38, x + 2, -6, x + 1, -6);
    shape(
      sky,
      x - 4.3,
      -43,
      x + 4.3,
      -43,
      x + 4.3,
      -41,
      x + 2.3,
      -38.5,
      x - 2.3,
      -38.5,
      x - 4.3,
      -41,
    );
    shape(ivory, x - 4.3, -42, x + 3, -42, x, -39, x - 2.8, -39);
  }
  for (let i = 0; i < 3; i++) {
    const x = -61 - i * 1.7,
      y = -6 + 2 * i,
      end = 34 + i;
    shape("#a6b4d1", x, y, end, y, 61 + i, y - 3, 61 + i, y - 1, end, y + 2, x, y + 2);
    shape(ivory, x, y, end, y, end, y + 1, x, y + 1);
  }

  // Split the shallow roof at the ridge. A thin line of gold separates
  // the sculpted tympanum from the cornice, even at small window sizes.
  shape("#7388ad", 33, -51, 62, -48, 62, -39, 33, -42);
  shape("#b4bfda", -14, -66, 14, -62, 63, -48, 32, -49);
  shape(cold, -61, -51, 34, -51, 34, -42, -61, -42);
  shape(sky, -61, -49, 34, -49, 34, -44, -61, -44);
  for (let x = -58; x < 34; x += 6.2) shape("#96a8cc", x, -49, x + 2, -49, x + 2, -45, x, -45);
  shape(ivory, -62, -44, 34, -44, 34, -42.5, -62, -42.5);
  shape("#7186ac", -64, -50, -14, -67, 36, -50);
  shape("#e4e8ee", -57, -51, -14, -64, 29, -51);
  shape("#9caece", -48, -52, -14, -62, 21, -52);
  shape("#d0d9e6", -32, -52, -23, -54, -18, -57, -16, -54, -14, -59, -11, -55, -7, -56, 1, -52);
  shape("#f2d399", -64, -50, -14, -66, 36, -50, -14, -64);
  shape(ivory, -64, -51, 36, -51, 36, -49.6, -64, -49.6);
  shape("#bdac8b", -16, -66, -14, -70, -12, -66);
  g.restore();
}
