import { readPreference, saveLocalJson } from "../lib/localPrefs";
import { randomId } from "../lib/randomId";

const STORAGE = "omher.swarm.pending";
type Pending = { digest: string; key: string };
let pending: Pending | undefined;

function restore(): Pending | undefined {
  return readPreference(STORAGE, raw => {
    const record = raw && JSON.parse(raw);
    if (typeof record?.digest !== "string" || !/^[a-f0-9]{64}$/.test(record.digest) ||
        typeof record.key !== "string" || !/^[a-f0-9]{32}$/.test(record.key)) return undefined;
    return {digest: record.digest, key: record.key};
  }, () => undefined);
}

// Only a digest and one random request ID survive a lost acknowledgement.
// Keep the prompt in the normal draft store, never in local preferences.
export async function startKey(text: string, team: string[], hosts: Map<string, string>): Promise<string> {
  const input = JSON.stringify([text, team.map(name => [name, hosts.get(name)])]);
  const digest = crypto.subtle
    ? Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(input))),
      byte => byte.toString(16).padStart(2, "0")).join("")
    : input; // Non-secure local development webviews can only retry in memory.
  pending ??= restore();
  if (pending?.digest !== digest) {
    pending = {digest, key: randomId()};
    saveLocalJson(STORAGE, crypto.subtle ? pending : {});
  }
  return pending.key;
}

export function clearStart(key?: string) {
  const current = pending ?? restore();
  if (!current || (key && current.key !== key)) return;
  pending = undefined;
  saveLocalJson(STORAGE, {});
}
