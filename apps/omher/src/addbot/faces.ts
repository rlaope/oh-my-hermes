// New bot's picture: one of the built-in faces, or a picture the person uploads. A built-in face is written to the
// new bot only when it is not the face the bot would get anyway; then it goes, like an upload, through the bot's
// existing picture path (`bots.set_avatar`, Hermes' `profiles.set_asset`), which takes PNG, JPEG or WebP only, so the
// face is drawn to a 256 px PNG first.
import { faceIdFor, faceSrc, newFace, POOL, type FaceId } from "../ui/Avatar";

const SIDE = 256;

/** The face a bot first seen now would get by its name; with no valid name yet, the first face not in use. */
export function defaultFace(name: string, used: readonly FaceId[]): FaceId {
  return name ? newFace(name) : nextFace(used, null);
}

/** The first face (in pool order, after `after`) that no bot here shows; every face in use: the one after `after`. */
export function nextFace(used: readonly FaceId[], after: FaceId | null): FaceId {
  const start = after ? POOL.indexOf(after) + 1 : 0;
  const order = [...POOL.slice(start), ...POOL.slice(0, start)];
  return order.find((f) => !used.includes(f) && f !== after) ?? order[0];
}

/** The built-in faces the bots here show. */
export function facesInUse(bots: readonly string[]): FaceId[] {
  return [...new Set(bots.map((b) => faceIdFor(b)))];
}

/** A built-in face as a 256 px PNG data URL. */
export async function facePicture(id: FaceId): Promise<string> {
  const img = new Image();
  img.src = faceSrc(id);
  await img.decode();
  const c = document.createElement("canvas");
  c.width = c.height = SIDE;
  const ctx = c.getContext("2d");
  if (!ctx) throw new Error("no canvas");
  ctx.drawImage(img, 0, 0, SIDE, SIDE);
  return c.toDataURL("image/png");
}
