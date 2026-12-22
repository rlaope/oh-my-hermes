import { getSessions } from "./sessions";
import { earlierTarget, queueOwner } from "./termQueue";

// Only the opaque scope is retained here. The server owns the text, even if the
// tab disappears between a successful add and the reply.
const prefix = "omher.term.queue.saved.";
const live = "omher.term.queue.open.";
const changed = "omher-queue-saved";
const ownerOf = (scope: string) => scope.slice(0, scope.lastIndexOf(":") + 1);

// A late cancellation must not clear the marker for an add still on the wire.
// Do not enqueue an action that could then run in a different terminal.
export async function mutateQueue<T>(scope: string, busy: () => Error, job: () => Promise<T>): Promise<T> {
  if (!navigator.locks) return job();
  return await navigator.locks.request("omher.term.queue.mutate." + scope, { ifAvailable: true }, lock => {
    if (!lock) throw busy();
    return job();
  });
}

// A tab can release its lock before its request reaches the server. An empty
// list on another socket cannot disprove a still unacknowledged add.
export function beginQueueAdd(scope: string) {
  const key = prefix + scope;
  const previous = localStorage.getItem(key);
  const stamp = crypto.randomUUID();
  localStorage.setItem(key, "?" + stamp);
  window.dispatchEvent(new Event(changed));
  return (accepted: boolean) => {
    try {
      if (localStorage.getItem(key) !== "?" + stamp) return;
      if (accepted && !previous?.startsWith("?")) localStorage.setItem(key, stamp);
      else if (previous) localStorage.setItem(key, previous);
      else localStorage.removeItem(key);
      window.dispatchEvent(new Event(changed));
    } catch { /* Keep the uncertain marker for later review. */ }
  };
}

export function savedQueues() {
  const saved = new Map<string, string>();
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(prefix)) continue;
      const scope = key.slice(prefix.length);
      const stamp = localStorage.getItem(key);
      if (stamp && /^term:v2:[a-f0-9]{24}:[a-f0-9]{64}$/.test(scope)) saved.set(scope, stamp);
    }
  } catch { /* No server draft can be attributed to this browser. */ }
  return saved;
}

export function forgetQueue(scope: string, stamp: string | undefined) {
  if (!stamp || stamp.startsWith("?")) return;
  try {
    if (localStorage.getItem(prefix + scope) !== stamp) return;
    localStorage.removeItem(prefix + scope);
    window.dispatchEvent(new Event(changed));
  } catch { /* An unused marker is harmless. */ }
}

export function watchSavedQueues(refresh: () => void) {
  const storage = (e: StorageEvent) => { if (!e.key || e.key.startsWith(prefix)) refresh(); };
  window.addEventListener("storage", storage);
  window.addEventListener(changed, refresh);
  return () => {
    window.removeEventListener("storage", storage);
    window.removeEventListener(changed, refresh);
  };
}

function openRows() {
  const ss = getSessions();
  return [...ss.getState().list, ...ss.closing().map(g => g.data.rec)];
}

// A terminal can outlive its chat pane. Hold a shared presence lock until actual
// close (including the undo window), or until the browser releases this tab.
const held = new Set<string>();
const closedHere = new Set<string>();
export function watchOpenQueue(scope: string, link: string) {
  const owner = ownerOf(scope);
  if (held.has(owner)) return;
  held.add(owner);
  closedHere.delete(owner);
  const untilClose = () => new Promise<void>(resolve => {
    const ss = getSessions();
    let last: ReturnType<typeof ss.getState>["list"] | undefined;
    const update = () => {
      const list = ss.getState().list;
      if (last === list) return;
      last = list;
      if (openRows().some(r => r.linkId === link)) return;
      unsubscribe();
      if (!navigator.locks?.query) closedHere.add(owner);
      resolve();
    };
    const unsubscribe = ss.subscribe(update);
    update();
  });
  const done = navigator.locks ? navigator.locks.request(live + owner, { mode: "shared" }, untilClose) : untilClose();
  void done.catch(() => undefined).finally(() => held.delete(owner));
}

export async function reviewTargets(scope: string, currentId: string) {
  const locks = await navigator.locks?.query?.();
  const owners = new Set([...(locks?.held ?? []), ...(locks?.pending ?? [])]
    .flatMap(l => l.name?.startsWith(live) ? [l.name.slice(live.length)] : []));
  const others = openRows().filter(r => r.id !== currentId);
  for (const owner of await Promise.all(others.flatMap(r => r.linkId ? [queueOwner(r.linkId)] : []))) owners.add(owner);
  return (target: string) => target !== scope && (earlierTarget(target, scope) ||
    (!owners.has(ownerOf(target)) && (!!locks || !target.startsWith("term:v2:") || closedHere.has(ownerOf(target)))));
}
