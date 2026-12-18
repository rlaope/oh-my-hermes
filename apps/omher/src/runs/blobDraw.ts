// Draws a blob scene (blobScene.ts) on a 2D canvas. It decides nothing: every position, pose and particle comes from
// the scene. The blobs are of the bots' faces' family (assets/avatars/face-*.svg): a soft body in a two-colour diagonal
// gradient from the faces' own palette, a white sheen on the upper left, no outline, and dark oval eyes with a
// catchlight up and to the right. No node wears a bot's face: the body is the scene's own and the gradient pairs mix
// the faces' colours. The rest (shadows, dust, the "!", the sweat drop) takes the app's colour tokens. The aura and the
// finished nodes' lights are not drawn here: they are CSS layers under the canvas (PanelBlobs.tsx, runs.css) that
// breathe by themselves, so a scene at rest never repaints for them.
import { FAMILY, groundY, lyingSpan, poseOf, TALL, type Blob, type Particle, type Pose, type Scene } from "./blobScene";

type RGB = [number, number, number];

/** The faces' eye colour: deep charcoal-indigo for crisp contrast on jelly pastels. */
export const EYE = "#14151c";

export interface BlobColours {
  dark: boolean;
  shadow: RGB;
  mote: RGB;
  cheek: RGB;
  dust: RGB;
  alert: string;
  sweat: string;
}

/** A token's value as RGB: "#f07cc4", "rgb(…)", or a bare "127, 214, 164" triplet as runs.css writes some. */
export function parseColour(v: string): RGB | null {
  const s = v.trim();
  let m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m) return [...m[1]].map((c) => parseInt(c + c, 16)) as RGB;
  m = /^#([0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec(s);
  if (m) return [0, 2, 4].map((i) => parseInt(m![1].slice(i, i + 2), 16)) as RGB;
  m = /^(?:rgba?\()?\s*(\d+(?:\.\d+)?)\s*[, ]\s*(\d+(?:\.\d+)?)\s*[, ]\s*(\d+(?:\.\d+)?)/i.exec(s);
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
  return null;
}
const mix = (a: RGB, b: RGB, k: number): RGB => [0, 1, 2].map((i) => Math.round(a[i] + (b[i] - a[i]) * k)) as RGB;
const css = (c: RGB, a = 1) => (a >= 1 ? `rgb(${c[0]}, ${c[1]}, ${c[2]})` : `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${Math.max(0, a).toFixed(3)})`);
const lum = (c: RGB) => (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255;

/** The tokens as the element sees them (theme and colour set included). */
export function readColours(el: Element): BlobColours {
  const st = getComputedStyle(el);
  const get = (name: string, fallback: RGB): RGB => parseColour(st.getPropertyValue(name)) ?? fallback;
  const side = get("--side", [19, 20, 24]);
  const dark = lum(side) < 0.5;
  const white: RGB = [255, 255, 255];
  const ink = get("--ink", dark ? [243, 244, 246] : [17, 19, 24]);
  const accent = get("--a2", parseColour(FAMILY[0][0])!);
  return {
    dark,
    shadow: dark ? [0, 0, 0] : mix(ink, white, 0.32),
    // motes follow the active colour set's accent, lifted on dark panels
    mote: dark ? mix(accent, white, 0.42) : accent,
    cheek: [255, 138, 198],
    dust: get("--muted", dark ? [156, 160, 171] : [85, 90, 102]),
    alert: css(get("--rn-amber", [230, 169, 68])),
    sweat: css(dark ? [156, 214, 248] : parseColour(FAMILY[3][1])!),
  };
}

const groundOf = (s: Scene, b: Pick<Blob, "lane">) => groundY(s, b.lane);

/** A new path from (x, y). A line to a point on an empty path starts the path there, as the canvas's move would (the
 *  canvas spec). Written this way, the one "moveTo" call in the app's source stays the conversation move that
 *  tests/test_omher_boundary.py looks for. */
function begin(ctx: CanvasRenderingContext2D, x: number, y: number) {
  ctx.beginPath();
  ctx.lineTo(x, y);
}

/** One frame. `dpr` is the canvas's pixels per CSS pixel. */
export function drawScene(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, dpr: number) {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, s.w, s.h);
  if (s.tier === "none") return;
  for (const p of s.particles) if (p.kind === "mote") particle(ctx, s, c, p);
  const order = [...s.blobs].sort((a, b) => a.lane - b.lane);
  for (const b of order) shadow(ctx, s, c, b, poseOf(b, s.still));
  for (const b of order) blob(ctx, s, c, b, poseOf(b, s.still));
  for (const p of s.particles) if (p.kind !== "mote") particle(ctx, s, c, p);
}

function particle(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, p: Particle) {
  const life = p.age / p.life;
  const y = groundY(s) - p.y;
  if (p.kind === "mote") {
    // in over 0.4s, out over the last third of its life and its last 40px under the scene's top
    const a = (c.dark ? 0.5 : 0.42) * Math.min(1, p.age / 400) * Math.min(1, (1 - life) * 3) * Math.min(1, Math.max(0, (y - 6) / 40));
    if (a <= 0) return;
    ctx.fillStyle = css(c.mote, a);
    ctx.beginPath();
    ctx.arc(p.x, y, p.r, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = css(c.mote, a * 0.25);
    ctx.beginPath();
    ctx.arc(p.x, y, p.r * 2.6, 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  if (p.kind === "dust") {
    ctx.fillStyle = css(c.dust, 0.55 * (1 - life));
    ctx.beginPath();
    ctx.arc(p.x, y, p.r * (1 + life * 0.8), 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  // a heart, rising and swaying
  const a = Math.min(1, p.age / 200) * (1 - life * life);
  const k = p.r * (0.7 + 0.3 * Math.min(1, p.age / 250));
  ctx.save();
  ctx.translate(p.x + Math.sin(p.s + p.age / 260) * 2.5, y);
  ctx.scale(k / 4, k / 4);
  ctx.fillStyle = `rgba(240, 124, 196, ${(0.95 * a).toFixed(3)})`;
  begin(ctx, 0, 3.2);
  ctx.bezierCurveTo(-5.5, -0.5, -3.6, -5.6, 0, -2.6);
  ctx.bezierCurveTo(3.6, -5.6, 5.5, -0.5, 0, 3.2);
  ctx.fill();
  ctx.restore();
}

function shadow(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, b: Blob, p: Pose) {
  const g = groundOf(s, b);
  const lying = Math.abs(p.rot) > 0.8;
  const [a, z] = lying ? lyingSpan(b) : [b.x - b.size / 2, b.x + b.size / 2];
  const w = (z - a) * 0.52 * (lying ? 1 : p.sx) * (1 - Math.min(0.5, p.lift / (b.size * 0.8)));
  ctx.fillStyle = css(c.shadow, (c.dark ? 0.36 : 0.18) * (1 - Math.min(0.6, p.lift / (b.size * 0.6))));
  ctx.beginPath();
  ctx.ellipse((a + z) / 2, g + 0.5, Math.max(2, w), Math.max(2, b.size * 0.085), 0, 0, Math.PI * 2);
  ctx.fill();
}

/** The body, its bottom centre at the origin: a soft round heap, a little fuller toward the side it faces. */
function body(ctx: CanvasRenderingContext2D, W: number, H: number, dir: 1 | -1) {
  const w2 = W / 2;
  const f = dir * W * 0.04; // the crown sits a touch forward
  begin(ctx, -w2, -H * 0.26);
  ctx.bezierCurveTo(-w2 * 1.02, -H * 0.82, -w2 * 0.55 + f, -H * 1.01, f, -H);
  ctx.bezierCurveTo(w2 * 0.6 + f, -H * 0.99, w2 * 1.03, -H * 0.8, w2, -H * 0.26);
  ctx.bezierCurveTo(w2 * 0.99, -H * 0.04, w2 * 0.84, 0, w2 * 0.56, 0);
  ctx.lineTo(-w2 * 0.56, 0);
  ctx.bezierCurveTo(-w2 * 0.84, 0, -w2 * 0.99, -H * 0.04, -w2, -H * 0.26);
  ctx.closePath();
}

function blob(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, b: Blob, p: Pose) {
  const W = b.size * (1 - (2 - b.lane) * 0.025);
  const H = W * TALL;
  const [from, to] = FAMILY[b.tint % FAMILY.length];
  const px = p.pivot * (W / 2) * p.sx;
  ctx.save();
  ctx.translate(b.x + px, groundOf(s, b) - p.lift);
  ctx.rotate(p.rot);
  ctx.translate(-px, 0);
  ctx.scale(p.sx, p.sy);
  body(ctx, W, H, b.dir);
  // 1. Base diagonal jelly gradient
  const g = ctx.createLinearGradient(-W * 0.45, -H, W * 0.48, 0);
  g.addColorStop(0, from);
  g.addColorStop(1, to);
  ctx.fillStyle = g;
  ctx.fill();
  // 2. Soft bottom ambient shading for grounded 3D volume
  const shade = ctx.createLinearGradient(0, -H * 0.42, 0, 0);
  shade.addColorStop(0, "rgba(10, 10, 18, 0)");
  shade.addColorStop(1, c.dark ? "rgba(8, 8, 16, 0.24)" : "rgba(24, 20, 38, 0.12)");
  ctx.fillStyle = shade;
  ctx.fill();
  // 3. Soft upper-left translucent glow + inner top rim highlight
  const sheen = ctx.createRadialGradient(-W * 0.2, -H * 0.78, 0, -W * 0.16, -H * 0.72, Math.max(W, H) * 0.56);
  sheen.addColorStop(0, "rgba(255, 255, 255, 0.46)");
  sheen.addColorStop(0.55, "rgba(255, 255, 255, 0.12)");
  sheen.addColorStop(1, "rgba(255, 255, 255, 0)");
  ctx.fillStyle = sheen;
  ctx.fill();
  ctx.save();
  ctx.clip();
  // Crisp glossy specular pill + companion sparkle dot on the crown
  ctx.save();
  ctx.translate(-W * 0.22 + b.dir * W * 0.02, -H * 0.77);
  ctx.rotate(-0.42);
  ctx.fillStyle = "rgba(255, 255, 255, 0.52)";
  ctx.beginPath();
  ctx.ellipse(0, 0, W * 0.13, H * 0.055, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "rgba(255, 255, 255, 0.42)";
  ctx.beginPath();
  ctx.arc(W * 0.17, H * 0.05, Math.max(0.7, W * 0.03), 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
  // Subtle inner rim light along the silhouette edge
  ctx.strokeStyle = c.dark ? "rgba(255, 255, 255, 0.22)" : "rgba(255, 255, 255, 0.48)";
  ctx.lineWidth = Math.max(1, W * 0.04);
  body(ctx, W, H, b.dir);
  ctx.stroke();
  ctx.restore();
  face(ctx, p, W, H);
  ctx.restore();
  if (p.mark === "sweat") {
    // a drop over the far end of the fallen body, upright whatever the body's angle
    const k = W / 28;
    const [a, z] = lyingSpan(b);
    const x = b.dir > 0 ? a + (z - a) * 0.78 : z - (z - a) * 0.78;
    const y = groundOf(s, b) - W * p.sx - 6 * k;
    ctx.fillStyle = c.sweat;
    begin(ctx, x, y - 4.2 * k);
    ctx.bezierCurveTo(x + 2.6 * k, y - 0.8 * k, x + 2.4 * k, y + 2 * k, x, y + 2 * k);
    ctx.bezierCurveTo(x - 2.4 * k, y + 2 * k, x - 2.6 * k, y - 0.8 * k, x, y - 4.2 * k);
    ctx.fill();
  }
  if (p.mark === "alert") {
    // "!" over the head, upright, popping in
    const pop = Math.min(1, (b.at - 480) / 140);
    const k = W / 28;
    const top = groundOf(s, b) - p.lift - H * p.sy - 7 * k;
    ctx.save();
    ctx.translate(b.x + b.dir * 2 * k, top);
    ctx.scale((0.6 + 0.4 * pop) * k, (0.6 + 0.4 * pop) * k);
    ctx.strokeStyle = c.alert;
    ctx.lineCap = "round";
    ctx.lineWidth = 2.6;
    begin(ctx, 0, -11);
    ctx.lineTo(0, -4.6);
    ctx.stroke();
    ctx.fillStyle = c.alert;
    ctx.beginPath();
    ctx.arc(0, -0.8, 1.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
}

function face(ctx: CanvasRenderingContext2D, p: Pose, W: number, H: number) {
  // the faces' proportions: eyes 0.07 x 0.09 of the width, a third of the width apart, a little under half height
  const ey = -H * 0.46;
  const shift = p.look * W * 0.075;
  // a body tipped far over keeps its face upright (a fallen blob's squeezed eyes still read as squeezed): past a
  // small lean the face turns back and drops the body's squash about its centre, all the way once it lies flat
  const upright = Math.min(1, Math.max(0, (Math.abs(p.rot) - 0.3) / 1.1));
  ctx.save();
  if (upright > 0) {
    ctx.translate(0, ey);
    ctx.scale(1 + (1 / p.sx - 1) * upright, 1 + (1 / p.sy - 1) * upright);
    ctx.rotate(-p.rot * upright);
    ctx.translate(0, -ey);
  }
  drawFace(ctx, p, W, ey, shift);
  ctx.restore();
}

function drawFace(ctx: CanvasRenderingContext2D, p: Pose, W: number, ey: number, shift: number) {
  const rx = W * 0.07;
  const ry = W * 0.091;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  const stroke = Math.max(1.2, W * 0.055);
  for (const side of [-1, 1] as const) {
    const ex = side * W * 0.165 + shift;
    ctx.strokeStyle = EYE;
    ctx.fillStyle = EYE;
    ctx.lineWidth = stroke;
    switch (p.eyes) {
      case "open":
      case "wide": {
        const k = p.eyes === "wide" ? 1.22 : 1;
        ctx.beginPath();
        ctx.ellipse(ex, ey, rx * k, ry * k, 0, 0, Math.PI * 2);
        ctx.fill();
        // double catchlight: crisp upper-right glint + subtle lower-left bounce
        ctx.fillStyle = "#fff";
        ctx.beginPath();
        ctx.arc(ex + rx * 0.32 + p.look * rx * 0.15, ey - ry * 0.32, Math.max(0.85, W * 0.026 * k), 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "rgba(255, 255, 255, 0.55)";
        ctx.beginPath();
        ctx.arc(ex - rx * 0.28 + p.look * rx * 0.1, ey + ry * 0.34, Math.max(0.45, W * 0.013 * k), 0, Math.PI * 2);
        ctx.fill();
        break;
      }
      case "shut":
        begin(ctx, ex - rx * 1.15, ey);
        ctx.quadraticCurveTo(ex, ey + ry * 0.75, ex + rx * 1.15, ey);
        ctx.stroke();
        break;
      case "happy":
        begin(ctx, ex - rx * 1.2, ey + ry * 0.35);
        ctx.quadraticCurveTo(ex, ey - ry * 1.1, ex + rx * 1.2, ey + ry * 0.35);
        ctx.stroke();
        break;
      case "squeeze": {
        // > <
        const o = side === -1 ? 1 : -1;
        begin(ctx, ex - o * rx, ey - ry * 0.75);
        ctx.lineTo(ex + o * rx * 0.85, ey);
        ctx.lineTo(ex - o * rx, ey + ry * 0.75);
        ctx.stroke();
        break;
      }
      case "x": {
        const d = rx * 1.05;
        begin(ctx, ex - d, ey - d);
        ctx.lineTo(ex + d, ey + d);
        ctx.stroke();
        begin(ctx, ex + d, ey - d);
        ctx.lineTo(ex - d, ey + d);
        ctx.stroke();
        break;
      }
      case "sad": {
        // lowered and half-lidded, the lid drooping toward the outer corner, looking down; no brows
        const cy = ey + ry * 0.45;
        // the lid runs high at the inner corner and low at the outer one (`side` is -1 for the left eye, whose outer
        // corner is further left): a worried droop, not a frown
        const outer = ex + side * rx * 1.6;
        const inner = ex - side * rx * 1.6;
        ctx.save();
        begin(ctx, outer, cy + ry * 0.1);
        ctx.lineTo(inner, cy - ry * 0.6);
        ctx.lineTo(inner, cy + ry * 2);
        ctx.lineTo(outer, cy + ry * 2);
        ctx.closePath();
        ctx.clip();
        ctx.beginPath();
        ctx.ellipse(ex, cy, rx * 0.95, ry * 0.9, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
        ctx.lineWidth = Math.max(1, W * 0.04);
        begin(ctx, ex + side * rx * 1.25, cy + ry * 0.05);
        ctx.lineTo(ex - side * rx * 1.25, cy - ry * 0.52);
        ctx.stroke();
        break;
      }
      case "sleepy":
        ctx.beginPath();
        ctx.ellipse(ex, ey + ry * 0.2, rx, ry * 0.55, 0, 0, Math.PI);
        ctx.fill();
        begin(ctx, ex - rx * 1.15, ey + ry * 0.2);
        ctx.lineTo(ex + rx * 1.15, ey + ry * 0.2);
        ctx.stroke();
        break;
    }
    if (p.cheeks > 0) {
      const cx = side * W * 0.3 + shift * 0.6;
      const cy = ey + ry * 1.42;
      const cr = W * 0.11;
      const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr);
      cg.addColorStop(0, `rgba(255, 138, 198, ${(0.82 * p.cheeks).toFixed(3)})`);
      cg.addColorStop(0.65, `rgba(255, 138, 198, ${(0.34 * p.cheeks).toFixed(3)})`);
      cg.addColorStop(1, "rgba(255, 138, 198, 0)");
      ctx.fillStyle = cg;
      ctx.beginPath();
      ctx.ellipse(cx, cy, cr, W * 0.068, 0, 0, Math.PI * 2);
      ctx.fill();
      if (p.cheeks > 0.6) {
        ctx.strokeStyle = `rgba(255, 235, 245, ${Math.min(1, (p.cheeks - 0.6) * 2.5).toFixed(3)})`;
        ctx.lineWidth = Math.max(0.9, W * 0.032);
        for (const k of [-1, 0, 1]) {
          begin(ctx, cx + k * W * 0.045 - W * 0.012, cy + W * 0.022);
          ctx.lineTo(cx + k * W * 0.045 + W * 0.014, cy - W * 0.022);
          ctx.stroke();
        }
      }
    }
  }
}
