// Settings › Terminal › Background › Picture: the pixels. The picked file is drawn again at most 2560 px wide or high and
// encoded as a JPEG, so the copy in the theme's folder carries nothing of the file but its picture (no camera, date,
// place or name; WebKit writes an EXIF block of its own with the colour space and size). Soften blurs a picture once,
// when it is loaded (backdrop.ts): nothing is blurred while a terminal draws.
import type { TermSoften } from "./theme-files";

export async function decodePicture(url: string): Promise<HTMLImageElement> {
  const img = new Image();
  img.src = url;
  await img.decode();
  return img;
}

/** The longest side of a picture behind the terminals, in px. */
export const MAX_SIDE = 2560;
/** A softened picture has no detail to lose, so it is smaller. */
export const SOFT_SIDE = 1280;
/** How far each blur pass reaches, in the softened picture's own px. */
const REACH: Record<Exclude<TermSoften, "none">, number> = { light: 5, strong: 18 };
const QUALITY = 0.9;

/** A JPEG by its first bytes. It is the one format taken here that holds a single picture and no transparency. */
export function isJpeg(bytes: ArrayBuffer): boolean {
  const [a, b, c] = new Uint8Array(bytes.slice(0, 3));
  return a === 0xff && b === 0xd8 && c === 0xff;
}

/** Rows read at a time, so a large picture does not need all its pixels in memory twice. */
const STRIP = 256;
/** Every pixel of a decoded picture, RGBA, a strip at a time. */
export function* pixelsOf(img: HTMLImageElement): Generator<Uint8ClampedArray> {
  const canvas = document.createElement("canvas");
  canvas.width = img.naturalWidth;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  for (let y = 0; y < img.naturalHeight; y += STRIP) {
    const h = Math.min(STRIP, img.naturalHeight - y);
    canvas.height = h; // clears it too
    ctx.drawImage(img, 0, -y);
    yield ctx.getImageData(0, 0, canvas.width, h).data;
  }
}

/** `w` by `h` no larger than `side` on its longest side, in whole px. */
export function fitWithin(w: number, h: number, side: number): [number, number] {
  const k = Math.min(1, side / Math.max(w, h));
  return [Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k))];
}

/** Three box blurs in place on RGBA pixels, which together are close to a Gaussian one; the edge repeats outward. */
export function blur(data: Uint8ClampedArray, w: number, h: number, reach: number): void {
  const line = (start: number, step: number, n: number, out: Uint8ClampedArray) => {
    const at = (i: number) => start + Math.min(n - 1, Math.max(0, i)) * step;
    for (let c = 0; c < 3; c++) {
      let sum = 0;
      for (let i = -reach; i <= reach; i++) sum += data[at(i) + c];
      for (let i = 0; i < n; i++) {
        out[i] = sum / (2 * reach + 1);
        sum += data[at(i + reach + 1) + c] - data[at(i - reach) + c];
      }
      for (let i = 0; i < n; i++) data[start + i * step + c] = out[i];
    }
  };
  const out = new Uint8ClampedArray(Math.max(w, h));
  for (let pass = 0; pass < 3; pass++) {
    for (let y = 0; y < h; y++) line(y * w * 4, 4, w, out);
    for (let x = 0; x < w; x++) line(x * 4, w * 4, h, out);
  }
}

/** The picture in `bytes` drawn again within `side` (blurred by `soften`), as a JPEG, or as a PNG where each pixel has to
 *  stay as it is. One frame of it, whatever it was. What shows through a transparent one is `behind`. */
export async function redraw(bytes: ArrayBuffer, side: number, soften: TermSoften, behind: string, type: "image/jpeg" | "image/png" = "image/jpeg"): Promise<Uint8Array> {
  const url = URL.createObjectURL(new Blob([bytes]));
  try {
    const img = await decodePicture(url);
    const [w, h] = fitWithin(img.naturalWidth, img.naturalHeight, side);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = behind;
    ctx.fillRect(0, 0, w, h);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, 0, 0, w, h);
    if (soften !== "none") {
      const px = ctx.getImageData(0, 0, w, h);
      blur(px.data, w, h, REACH[soften]);
      ctx.putImageData(px, 0, 0);
    }
    const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, type, QUALITY));
    if (!blob) throw new Error("no picture");
    return new Uint8Array(await blob.arrayBuffer());
  } finally {
    URL.revokeObjectURL(url);
  }
}
