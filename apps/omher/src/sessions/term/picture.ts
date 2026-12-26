// Settings › Terminal › Background › Picture: what the person's clicks do. The picked file is drawn again at most
// 2560 px wide or high and encoded as a JPEG, so the copy carries nothing of the file but its picture (no EXIF, no
// place, no name); the shell keeps that copy (../picture-host.ts) and the settings keep its id.
//
// Soften blurs the copy once, here, and keeps the blurred one: nothing is blurred while a terminal draws. The clear copy
// stays beside it (`source`) so Soften can be changed or turned off without picking the file again.
//
// A new copy is saved and in the settings before the old one is removed, so whatever stops half way leaves a picture
// that shows.
import { decodePicture, forgetPicture, loadPicture } from "./backdrop";
import { pictureHost, type PictureHost } from "../picture-host";
import { readTermSettings, termSaveStatus, writeTermSettings, type TermBackground, type TermSoften } from "./settings";

/** The copy's longest side, in px. */
export const MAX_SIDE = 2560;
/** A softened copy has no detail to lose, so it is smaller. */
const SOFT_SIDE = 1280;
/** How far each blur pass reaches, in the softened copy's own px. */
const REACH: Record<Exclude<TermSoften, "none">, number> = { light: 5, strong: 18 };
const QUALITY = 0.9;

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

/** The picture in `bytes` drawn again within `side` (blurred by `soften`), as a JPEG. What shows through a
 *  transparent one is `behind`, as a JPEG has no transparency. */
async function redraw(bytes: ArrayBuffer, side: number, soften: TermSoften, behind: string): Promise<Uint8Array> {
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
    const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, "image/jpeg", QUALITY));
    if (!blob) throw new Error("no picture");
    return new Uint8Array(await blob.arrayBuffer());
  } finally {
    URL.revokeObjectURL(url);
  }
}

const now = () => readTermSettings().background;
export const setBackground = (patch: Partial<TermBackground>): void => void writeTermSettings({ background: { ...now(), ...patch } });

/** A copy that would not go stays on disk; nothing names it any more. */
async function drop(host: PictureHost, ids: string[]): Promise<void> {
  for (const id of ids) {
    if (!id) continue;
    forgetPicture(id);
    await host.remove(id).catch(() => undefined);
  }
}

/** Put `next`'s copies in the settings in place of `was`'s, then remove those left over on either side. False: the
 *  settings moved on meanwhile or could not be saved, and `next`'s new copies are gone again. */
async function swap(host: PictureHost, was: TermBackground, next: Pick<TermBackground, "image" | "source"> & Partial<TermBackground>): Promise<boolean> {
  // loaded first, so the terminals go from one picture to the next and not through none
  if (next.image) await loadPicture(next.image);
  const still = now().image === was.image && now().source === was.source;
  if (still) setBackground(next);
  const taken = still && termSaveStatus() !== "failed";
  const [keep, lose] = taken ? [next, was] : [was, next];
  await drop(host, [lose.image, lose.source].filter((id) => id !== keep.image && id !== keep.source));
  return taken;
}

/** Save the clear copy, and the softened one when Soften is on. */
async function keep(host: PictureHost, clear: string, bytes: ArrayBuffer, soften: TermSoften, behind: string): Promise<Pick<TermBackground, "image" | "source">> {
  if (soften === "none") return { image: clear, source: "" };
  return { image: await host.save(await redraw(bytes, SOFT_SIDE, soften, behind)), source: clear };
}

/** Choose picture…: false when the person closed the dialog. Throws when the file could not be used. */
export async function choosePicture(title: string, behind: string): Promise<boolean> {
  const host = pictureHost();
  const bytes = await host?.pick(title);
  if (!host || !bytes) return false;
  const was = now();
  const copy = await redraw(bytes, MAX_SIDE, "none", behind);
  const clear = await host.save(copy);
  try {
    return await swap(host, was, { kind: "image", ...(await keep(host, clear, copy.buffer as ArrayBuffer, was.soften, behind)) });
  } catch (e) {
    await drop(host, [clear]);
    throw e;
  }
}

/** Soften: the picture in force is made again from its clear copy. Throws when that copy could not be read. */
export async function softenPicture(soften: TermSoften): Promise<void> {
  const host = pictureHost();
  const was = now();
  const clear = was.source || was.image;
  if (!host || !clear) return setBackground({ soften });
  const bytes = soften === "none" ? new ArrayBuffer(0) : await host.read(clear);
  await swap(host, was, { ...(await keep(host, clear, bytes, soften, "#000000")), soften });
}

/** Remove picture: back to no background, and its copies are deleted. */
export async function removePicture(): Promise<void> {
  const host = pictureHost();
  if (host) await swap(host, now(), { kind: "none", image: "", source: "" });
}
