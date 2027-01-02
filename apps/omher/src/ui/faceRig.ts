import type { FaceId } from "./Avatar";

// Only the bundled SVGs enter this loader. Keep each drawing's gradients and clip paths
// in its own image document; no shared DOM ids or injected markup.
const assets = import.meta.glob<string>("../assets/avatars/face-*.svg", { query: "?raw", import: "default", eager: true });
const image = (markup: string) => "data:image/svg+xml," + encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">${markup}</svg>`,
);

function split(svg: string) {
  // The clipped body ends before the eyes. Mochi has two curves instead of ellipses.
  const cut = svg.lastIndexOf("</g>") + 4;
  const eyes = svg.slice(cut, svg.lastIndexOf("</svg>"));
  const points = [...eyes.matchAll(/<ellipse cx="([\d.]+)" cy="([\d.]+)"[^>]*fill="#14151c"/g)];
  const curved = eyes.includes('stroke="#14151c"');
  const colors = [...svg.matchAll(/stop-color="(#[\da-f]+)"/gi)];
  if (cut <= 3 || colors.length < 3 || (!curved && points.length !== 2)) return;
  const x = curved ? 50 : (+points[0][1] + +points[1][1]) / 2;
  const y = curved ? 60 : +points[0][2];
  const gap = curved ? 24 : Math.abs(+points[1][1] - +points[0][1]);
  return {
    body: image(svg.slice(svg.indexOf(">") + 1, cut)), eyes: image(eyes), x, y, gap, curved,
    skin: colors[1][1], shadow: colors[2][1], adjust: Math.min(5, Math.max(-3, (y - 55) / 2)),
  };
}

export type Rig = NonNullable<ReturnType<typeof split>>;
const cache = new Map<FaceId, Rig>();
export function faceRig(id: FaceId) {
  const svg = assets[`../assets/avatars/face-${id}.svg`];
  const rig = cache.get(id) ?? (svg && split(svg));
  if (rig) cache.set(id, rig);
  return rig || undefined;
}
