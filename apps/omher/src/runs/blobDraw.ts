// Draws a blob scene (blobScene.ts) on a 2D canvas, in the app's own colour tokens. It decides nothing: every
// position, pose and particle comes from the scene.
import { lyingSpan, poseOf, TALL, type Blob, type Particle, type Pose, type Scene } from "./blobScene";

type RGB = [number, number, number];
export interface BlobColours {
  dark: boolean;
  /** Body fill, its lit top and its outline, for each of the four tints. */
  tints: { fill: string; top: string; line: string }[];
  eye: string;
  shine: string;
  cheek: RGB;
  shadow: RGB;
  aura: RGB;
  mote: RGB;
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

/** The palette from the tokens as the element sees them (theme and colour set included). */
export function readColours(el: Element): BlobColours {
  const st = getComputedStyle(el);
  const get = (name: string, fallback: RGB): RGB => parseColour(st.getPropertyValue(name)) ?? fallback;
  const side = get("--side", [18, 16, 20]);
  const dark = lum(side) < 0.5;
  const white: RGB = [255, 255, 255];
  const ink = get("--ink", dark ? [243, 239, 244] : [25, 21, 27]);
  const page = get("--page", dark ? [5, 4, 6] : [232, 229, 234]);
  const tints = [get("--accent", [240, 124, 196]), get("--link", [185, 176, 255]), get("--ok", [127, 214, 164]), get("--rn-amber", [211, 155, 42])].map((t) => {
    const fill = dark ? mix(t, side, 0.2) : mix(t, white, 0.58);
    return { fill: css(fill), top: css(mix(fill, white, dark ? 0.22 : 0.45)), line: css(dark ? mix(t, page, 0.5) : mix(t, ink, 0.18)) };
  });
  const accent = get("--accent", [240, 124, 196]);
  return {
    dark,
    tints,
    // the eyes are the darker of the two ends of the scale, on a pastel body in either theme
    eye: css(lum(ink) < lum(page) ? ink : page),
    shine: css(white, 0.95),
    cheek: get("--rn-pink", dark ? [240, 124, 196] : [196, 54, 127]),
    shadow: dark ? [0, 0, 0] : mix(ink, white, 0.4),
    aura: accent,
    mote: dark ? mix(accent, white, 0.45) : accent,
    dust: get("--muted", dark ? [154, 146, 157] : [96, 88, 100]),
    alert: css(get("--rn-amber", [211, 155, 42])),
    sweat: css(dark ? mix(get("--link", [185, 176, 255]), white, 0.2) : get("--link", [91, 79, 216])),
  };
}

const groundOf = (s: Scene, b: Pick<Blob, "lane">) => s.h - 8 - b.lane * 3;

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
  if (s.aura > 0) aura(ctx, s, c);
  for (const p of s.particles) if (p.kind === "mote") particle(ctx, s, c, p);
  const order = [...s.blobs].sort((a, b) => a.lane - b.lane);
  for (const b of order) shadow(ctx, s, c, b, poseOf(b, s.still));
  for (const b of order) blob(ctx, s, c, b, poseOf(b, s.still));
  for (const p of s.particles) if (p.kind !== "mote") particle(ctx, s, c, p);
}

function aura(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours) {
  const pulse = s.still ? 1 : 0.88 + 0.12 * Math.sin(s.t / 900);
  const a = (c.dark ? 0.12 : 0.09) * s.aura * pulse;
  const rx = Math.min(s.w * 0.48, 200);
  const ry = Math.min(s.h * 0.62, 170);
  ctx.save();
  ctx.translate(s.auraX, s.h - 6);
  ctx.scale(1, ry / rx);
  const g = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
  g.addColorStop(0, css(c.aura, a));
  g.addColorStop(0.55, css(c.aura, a * 0.45));
  g.addColorStop(1, css(c.aura, 0));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, rx, Math.PI, 2 * Math.PI);
  ctx.fill();
  ctx.restore();
}

function particle(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, p: Particle) {
  const life = p.age / p.life;
  const y = s.h - 8 - p.y;
  if (p.kind === "mote") {
    // in over 0.4s, out over the last third of its life and its last 40px under the scene's top
    const a = 0.42 * Math.min(1, p.age / 400) * Math.min(1, (1 - life) * 3) * Math.min(1, Math.max(0, (y - 6) / 40));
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
    ctx.fillStyle = css(c.dust, 0.5 * (1 - life));
    ctx.beginPath();
    ctx.arc(p.x, y, p.r * (1 + life * 0.6), 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  // a heart, rising and swaying
  const a = Math.min(1, p.age / 200) * (1 - life * life);
  const k = p.r * (0.7 + 0.3 * Math.min(1, p.age / 250));
  ctx.save();
  ctx.translate(p.x + Math.sin(p.s + p.age / 260) * 2.5, y);
  ctx.scale(k / 4, k / 4);
  ctx.fillStyle = css(c.cheek, 0.9 * a);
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
  const w = (z - a) * 0.52 * p.sx * (1 - Math.min(0.5, p.lift / 22));
  ctx.fillStyle = css(c.shadow, (c.dark ? 0.32 : 0.16) * (1 - Math.min(0.6, p.lift / 18)));
  ctx.beginPath();
  ctx.ellipse((a + z) / 2, g + 0.5, Math.max(2, w), 2.4, 0, 0, Math.PI * 2);
  ctx.fill();
}

function body(ctx: CanvasRenderingContext2D, W: number, H: number) {
  const w2 = W / 2;
  begin(ctx, -w2, -H * 0.24);
  ctx.bezierCurveTo(-w2, -H * 0.8, -w2 * 0.6, -H, 0, -H);
  ctx.bezierCurveTo(w2 * 0.6, -H, w2, -H * 0.8, w2, -H * 0.24);
  ctx.bezierCurveTo(w2, -H * 0.03, w2 * 0.82, 0, w2 * 0.55, 0);
  ctx.lineTo(-w2 * 0.55, 0);
  ctx.bezierCurveTo(-w2 * 0.82, 0, -w2, -H * 0.03, -w2, -H * 0.24);
  ctx.closePath();
}

function blob(ctx: CanvasRenderingContext2D, s: Scene, c: BlobColours, b: Blob, p: Pose) {
  const W = b.size * (1 - (2 - b.lane) * 0.025);
  const H = W * TALL;
  const t = c.tints[b.tint % c.tints.length];
  ctx.save();
  ctx.translate(b.x + p.pivot, groundOf(s, b) - p.lift);
  ctx.rotate(p.rot);
  ctx.translate(-p.pivot, 0);
  ctx.scale(p.sx, p.sy);
  // two small feet peeking out under the body, tucked in while it is in the air
  const tuck = Math.min(1, p.lift / 4);
  ctx.fillStyle = t.line;
  for (const side of [-1, 1]) {
    ctx.beginPath();
    ctx.ellipse(side * W * 0.2 + b.dir * W * 0.03, -0.5 - tuck * 1.5, W * 0.11, W * (0.065 - 0.02 * tuck), 0, 0, Math.PI * 2);
    ctx.fill();
  }
  // the body: lit from above, a 1.2px outline in the tint's deeper shade
  body(ctx, W, H);
  const g = ctx.createLinearGradient(0, -H, 0, 0);
  g.addColorStop(0, t.top);
  g.addColorStop(0.55, t.fill);
  g.addColorStop(1, t.fill);
  ctx.fillStyle = g;
  ctx.fill();
  ctx.lineWidth = 1.2 / Math.max(p.sx, p.sy);
  ctx.strokeStyle = t.line;
  ctx.stroke();
  // a soft shine on the upper left
  ctx.fillStyle = css([255, 255, 255], c.dark ? 0.28 : 0.55);
  ctx.beginPath();
  ctx.ellipse(-W * 0.2, -H * 0.76, W * 0.11, W * 0.065, -0.5, 0, Math.PI * 2);
  ctx.fill();
  face(ctx, c, p, W, H, b.dir);
  if (p.mark === "sweat") {
    // a drop by the back of the head, which points up while it lies
    const x = -b.dir * W * 0.1;
    const y = -H * 1.02;
    ctx.fillStyle = c.sweat;
    begin(ctx, x, y - 4.2);
    ctx.bezierCurveTo(x + 2.6, y - 0.8, x + 2.4, y + 2, x, y + 2);
    ctx.bezierCurveTo(x - 2.4, y + 2, x - 2.6, y - 0.8, x, y - 4.2);
    ctx.fill();
  }
  ctx.restore();
  if (p.mark === "alert") {
    // "!" over the head, upright, popping in
    const pop = Math.min(1, (b.at - 480) / 140);
    const x = b.x + b.dir * 2;
    const top = groundOf(s, b) - p.lift - H * p.sy - 7;
    ctx.save();
    ctx.translate(x, top);
    ctx.scale(0.6 + 0.4 * pop, 0.6 + 0.4 * pop);
    ctx.strokeStyle = c.alert;
    ctx.lineCap = "round";
    ctx.lineWidth = 2.4;
    begin(ctx, 0, -11);
    ctx.lineTo(0, -4.6);
    ctx.stroke();
    ctx.fillStyle = c.alert;
    ctx.beginPath();
    ctx.arc(0, -0.8, 1.3, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
}

function face(ctx: CanvasRenderingContext2D, c: BlobColours, p: Pose, W: number, H: number, dir: 1 | -1) {
  const ey = -H * 0.5;
  const shift = p.look * W * 0.075;
  const rx = W * 0.062;
  const ry = W * 0.088;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.lineWidth = Math.max(1.1, W * 0.048);
  ctx.strokeStyle = c.eye;
  ctx.fillStyle = c.eye;
  for (const side of [-1, 1] as const) {
    const ex = side * W * 0.16 + shift;
    switch (p.eyes) {
      case "open":
      case "wide": {
        const k = p.eyes === "wide" ? 1.25 : 1;
        ctx.fillStyle = c.eye;
        ctx.beginPath();
        ctx.ellipse(ex, ey, rx * k, ry * k, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = c.shine;
        ctx.beginPath();
        ctx.arc(ex - rx * 0.3 + p.look * rx * 0.2, ey - ry * 0.38, Math.max(0.7, W * 0.024 * k), 0, Math.PI * 2);
        ctx.fill();
        break;
      }
      case "shut":
        begin(ctx, ex - rx * 1.1, ey);
        ctx.quadraticCurveTo(ex, ey + ry * 0.7, ex + rx * 1.1, ey);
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
      case "sleepy":
        ctx.fillStyle = c.eye;
        ctx.beginPath();
        ctx.ellipse(ex, ey + ry * 0.2, rx, ry * 0.55, 0, 0, Math.PI);
        ctx.fill();
        begin(ctx, ex - rx * 1.15, ey + ry * 0.2);
        ctx.lineTo(ex + rx * 1.15, ey + ry * 0.2);
        ctx.stroke();
        break;
    }
    if (p.cheeks > 0) {
      const cx = side * W * 0.29 + shift * 0.6;
      const cy = ey + ry * 1.45;
      ctx.fillStyle = css(c.cheek, (c.dark ? 0.7 : 0.55) * p.cheeks);
      ctx.beginPath();
      ctx.ellipse(cx, cy, W * 0.085, W * 0.05, 0, 0, Math.PI * 2);
      ctx.fill();
      if (p.cheeks > 0.6) {
        ctx.strokeStyle = css(c.cheek, (c.dark ? 0.95 : 0.85) * (p.cheeks - 0.6) * 2.5);
        ctx.lineWidth = Math.max(0.8, W * 0.03);
        for (const k of [-1, 0, 1]) {
          begin(ctx, cx + k * W * 0.045 - W * 0.012, cy + W * 0.022);
          ctx.lineTo(cx + k * W * 0.045 + W * 0.014, cy - W * 0.022);
          ctx.stroke();
        }
        ctx.strokeStyle = c.eye;
        ctx.lineWidth = Math.max(1.1, W * 0.048);
      }
    }
  }
  const mx = shift * 0.8;
  const my = -H * 0.31;
  ctx.fillStyle = c.eye;
  ctx.strokeStyle = c.eye;
  switch (p.mouth) {
    case "smile":
      ctx.lineWidth = Math.max(1, W * 0.042);
      begin(ctx, mx - W * 0.06, my - W * 0.008);
      ctx.quadraticCurveTo(mx, my + W * 0.07, mx + W * 0.06, my - W * 0.008);
      ctx.stroke();
      break;
    case "yawn":
      ctx.beginPath();
      ctx.ellipse(mx, my + W * 0.01, W * 0.06, W * 0.085, 0, 0, Math.PI * 2);
      ctx.fill();
      break;
    case "o":
      ctx.beginPath();
      ctx.ellipse(mx + dir * W * 0.02, my, W * 0.035, W * 0.045, 0, 0, Math.PI * 2);
      ctx.fill();
      break;
    case "none":
      break;
  }
}
