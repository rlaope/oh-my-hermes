// The person's own VRM files for the character, kept in this page's IndexedDB (database `omher-her`, store `models`:
// the name and the file's bytes) on this computer only, so they outlive a restart. Nothing goes to Hermes or anywhere
// else; the picker adds and removes them and the dock draws one through an object URL it revokes after the load.
import { useEffect, useSyncExternalStore } from "react";
import { isGlb, nameFromFile, ownId, ownKey } from "./characters";

const DB = "omher-her";
const STORE = "models";
/** Cap user-added VRM files at 50 MB so a huge file cannot exhaust IndexedDB or WebGL memory. */
const MAX_OWN_BYTES = 50 * 1024 * 1024;

interface Row {
  name: string;
  blob: Blob;
  added: number;
}

export interface OwnModel {
  id: string;
  name: string;
}

/** A file that is not a VRM (no `.vrm` name or no binary glTF inside). */
export class NotVrm extends Error {}

let conn: Promise<IDBDatabase> | null = null;
function db(): Promise<IDBDatabase> {
  conn ??= new Promise<IDBDatabase>((res, rej) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { autoIncrement: true });
    req.onsuccess = () => {
      const d = req.result;
      d.onclose = () => {
        conn = null;
      };
      d.onversionchange = () => {
        d.close();
        conn = null;
      };
      res(d);
    };
    req.onerror = () => rej(req.error);
    req.onblocked = () => rej(new Error("IndexedDB open blocked"));
  }).catch((e: unknown) => {
    conn = null;
    throw e;
  });
  return conn;
}

/** One request in its own transaction; resolves once the transaction is done. */
async function run<T>(mode: IDBTransactionMode, ask: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const d = await db();
  return new Promise<T>((res, rej) => {
    const tx = d.transaction(STORE, mode);
    const req = ask(tx.objectStore(STORE));
    tx.oncomplete = () => res(req.result);
    tx.onerror = () => rej(tx.error ?? req.error);
    tx.onabort = () => rej(tx.error ?? req.error);
  });
}

let list: OwnModel[] = [];
const listeners = new Set<() => void>();
let loaded = false;

async function refresh(): Promise<void> {
  const d = await db();
  const rows = await new Promise<OwnModel[]>((res, rej) => {
    const out: OwnModel[] = [];
    const tx = d.transaction(STORE, "readonly");
    const req = tx.objectStore(STORE).openCursor();
    req.onsuccess = () => {
      const c = req.result;
      if (!c) return;
      out.push({ id: ownId(Number(c.key)), name: (c.value as Row).name });
      c.continue();
    };
    tx.oncomplete = () => res(out);
    tx.onerror = () => rej(tx.error);
    tx.onabort = () => rej(tx.error ?? new Error("IndexedDB transaction aborted"));
  });
  list = rows;
  for (const fn of listeners) fn();
}

/** The person's own files, read once the first time they are asked for. A page with no IndexedDB lists none. */
export function useOwnModels(): OwnModel[] {
  useEffect(() => {
    if (loaded || typeof indexedDB === "undefined") return;
    loaded = true;
    refresh().catch((e) => {
      loaded = false;
      console.warn("oh-my-her: own models not read:", e);
    });
  }, []);
  return useSyncExternalStore(
    (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    () => list,
    () => list,
  );
}

/** Keep a VRM file the person chose; returns its id. Throws NotVrm for anything else, or the storage's own error. */
export async function addOwn(file: File): Promise<string> {
  if (!/\.vrm$/i.test(file.name) || !isGlb(new Uint8Array(await file.slice(0, 4).arrayBuffer()))) throw new NotVrm(file.name);
  if (file.size > MAX_OWN_BYTES) throw new Error(`VRM file too large (${Math.round(file.size / 1024 / 1024)} MB > 50 MB)`);
  const row: Row = { name: nameFromFile(file.name), blob: new Blob([file], { type: "model/gltf-binary" }), added: Date.now() };
  const key = await run("readwrite", (s) => s.add(row));
  await refresh();
  return ownId(Number(key));
}

export async function removeOwn(id: string): Promise<void> {
  const key = ownKey(id);
  if (key === null) return;
  await run("readwrite", (s) => s.delete(key));
  await refresh();
}

/** A kept file's bytes, or null when it is no longer there. */
export async function ownBlob(id: string): Promise<Blob | null> {
  const key = ownKey(id);
  if (key === null || typeof indexedDB === "undefined") return null;
  const row = (await run("readonly", (s) => s.get(key))) as Row | undefined;
  return row?.blob ?? null;
}
