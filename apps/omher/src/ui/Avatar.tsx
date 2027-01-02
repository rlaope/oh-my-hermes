import { saveLocalJson } from "../lib/localPrefs";
import { useEffect, useState, useSyncExternalStore } from "react";
import blob from "../assets/avatars/face-blob.svg";
import ghost from "../assets/avatars/face-ghost.svg";
import mochi from "../assets/avatars/face-mochi.svg";
import star from "../assets/avatars/face-star.svg";
import drop from "../assets/avatars/face-drop.svg";
import bean from "../assets/avatars/face-bean.svg";
import mushroom from "../assets/avatars/face-mushroom.svg";
import pebble from "../assets/avatars/face-pebble.svg";
import kitty from "../assets/avatars/face-kitty.svg";
import pudding from "../assets/avatars/face-pudding.svg";
import cloud from "../assets/avatars/face-cloud.svg";
import tangerine from "../assets/avatars/face-tangerine.svg";
import dumpling from "../assets/avatars/face-dumpling.svg";
import antenna from "../assets/avatars/face-antenna.svg";
import { getStore } from "../state/store";

/** The first four built-in faces, the whole pool before the ten new ones: bots that existed then keep their face. */
export const LEGACY_POOL = ["blob", "ghost", "mochi", "star"] as const;
/** Every built-in face: the four, THEN the ten new ones (appended, never reordered). */
export const POOL = [...LEGACY_POOL, "drop", "bean", "mushroom", "pebble", "kitty", "pudding", "cloud", "tangerine", "dumpling", "antenna"] as const;
export type FaceId = (typeof POOL)[number];

const SRC: Record<FaceId, string> = { blob, ghost, mochi, star, drop, bean, mushroom, pebble, kitty, pudding, cloud, tangerine, dumpling, antenna };
/** Known bots keep a fixed face; others get one by name. */
const KNOWN: Record<string, FaceId> = { kami: "blob", friren: "ghost", default: "mochi", hermes: "mochi" };

export const faceSrc = (id: FaceId): string => SRC[id];
export const isFaceId = (v: unknown): v is FaceId => typeof v === "string" && (POOL as readonly string[]).includes(v);

function hash(bot: string): number {
  let h = 0;
  for (const ch of bot) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h;
}

/** The face a bot had before the ten new faces: the name hash over the first four. */
export function legacyFace(bot: string): FaceId {
  return KNOWN[bot.toLowerCase()] ?? LEGACY_POOL[hash(bot) % LEGACY_POOL.length];
}

/** The face a bot made or first seen from now on gets: the name hash over all fourteen. */
export function newFace(bot: string): FaceId {
  return KNOWN[bot.toLowerCase()] ?? POOL[hash(bot) % POOL.length];
}

// Which face each bot got, kept in this computer's storage for the app (`omher.faceSeed`, name -> face id), so that
// adding the ten faces changed no existing bot's face: the first time this version sees the bot list, every bot in
// it is written down with its old face; a bot first seen after that gets one of all fourteen. No entry and no list
// yet (the bridge has not answered): the old face, written down nothing.
export const FACE_SEED_KEY = "omher.faceSeed";
export type FaceSeed = Record<string, FaceId>;

/** The seed after seeing `names`: with no seed yet, each with its old face; else the new ones added with a new face. */
export function seedFaces(seed: FaceSeed | null, names: readonly string[]): FaceSeed {
  const out: FaceSeed = { ...(seed ?? {}) };
  for (const n of names) if (!(n in out)) out[n] = seed ? newFace(n) : legacyFace(n);
  return out;
}

/** The built-in face of `bot` under `seed` (null = nothing written down yet). */
export function faceOf(bot: string, seed: FaceSeed | null): FaceId {
  return seed?.[bot] ?? (seed ? newFace(bot) : legacyFace(bot));
}

let seedMem: FaceSeed | null | undefined;

function readSeed(): FaceSeed | null {
  try {
    const raw = JSON.parse(localStorage.getItem(FACE_SEED_KEY) ?? "null");
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    return Object.fromEntries(Object.entries(raw).filter(([, v]) => isFaceId(v))) as FaceSeed;
  } catch {
    return null;
  }
}

function writeSeed(seed: FaceSeed): void {
  /* storage refused: the faces still follow the name, only not written down */
  saveLocalJson(FACE_SEED_KEY, seed);
}

/** The faces written down so far, seeded from the store's bot list once it has one. */
export function faceSeed(): FaceSeed | null {
  if (seedMem === undefined) seedMem = typeof localStorage === "undefined" ? null : readSeed();
  if (!seedMem && typeof window !== "undefined") {
    const names = getStore().getState().bots.map((b) => b.name);
    if (names.length) {
      seedMem = seedFaces(null, names);
      writeSeed(seedMem);
    }
  }
  return seedMem;
}

/** Take a deleted bot out of the faces written down (Delete bot, rule 76): a new bot of that name draws again. */
export function forgetFace(bot: string): void {
  const seed = faceSeed();
  if (!seed || !(bot in seed)) return;
  const { [bot]: _gone, ...rest } = seed;
  seedMem = rest;
  writeSeed(rest);
}

/** The built-in face id of a bot, writing a bot first seen now down with its new face. */
export function faceIdFor(bot: string): FaceId {
  const seed = faceSeed();
  if (seed && !(bot in seed)) {
    seedMem = seedFaces(seed, [bot]);
    writeSeed(seedMem);
  }
  return faceOf(bot, seedMem ?? null);
}

export function avatarFor(bot: string): string {
  return SRC[faceIdFor(bot)];
}

// The bot's own picture (Hermes keeps it in the profile as assets/avatar.*), fetched once per revision
// and shared by every <Avatar> of that bot.
const cache = new Map<string, Promise<string | null>>();
const ready = new Map<string, string | null>();

function pictureOf(bot: string, rev: number): Promise<string | null> {
  const key = `${bot}:${rev}`;
  let p = cache.get(key);
  if (!p) {
    p = getStore()
      .actions.avatarOf(bot)
      .then((r) => r.data)
      .catch(() => null)
      .then((d) => {
        ready.set(key, d);
        return d;
      });
    cache.set(key, p);
  }
  return p;
}

export function useAvatar(bot: string): { src: string; own: boolean } {
  // subscribe to this bot's picture revision only: a face beside every bubble must not re-render on
  // each streamed token the way a whole-store subscription does
  const st = getStore();
  const revOf = () => st.getState().bots.find((b) => b.name === bot)?.avatar_rev ?? null;
  const rev = useSyncExternalStore(st.subscribeBots, revOf, revOf);
  const [, refresh] = useState(0);
  const own = rev === null ? null : ready.get(`${bot}:${rev}`);
  useEffect(() => {
    if (rev === null || own !== undefined) return;
    let live = true;
    void pictureOf(bot, rev).then(() => {
      if (live) refresh(n => n + 1);
    });
    return () => {
      live = false;
    };
  }, [bot, rev, own]);
  return own ? { src: own, own: true } : { src: avatarFor(bot), own: false };
}

/** The sizes a face comes in: beside a word, in a dense row, in a header or a row, in the bot list, on a card, on a
 *  page's head, and alone on a page. */
export const AV = { xs: 16, sm: 20, md: 28, list: 34, lg: 40, xl: 64, hero: 112 } as const;

export function Avatar({ bot, size = AV.md, className }: { bot: string; size?: number; className?: string }) {
  const { src, own } = useAvatar(bot);
  return (
    <img
      className={`ui-av${className ? ` ${className}` : ""}`}
      src={src}
      width={size}
      height={size}
      style={{ width: size, height: size }}
      alt=""
      draggable={false}
      data-own={own ? "1" : undefined}
    />
  );
}
