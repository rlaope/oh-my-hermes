/** Adapt the scenario's own map without installing or retaining any global state. */
export function mapStorage(disk: Map<string, string>) {
  return {
    getItem: (k: string) => disk.get(k) ?? null,
    setItem: (k: string, v: string) => void disk.set(k, v),
    removeItem: (k: string) => void disk.delete(k),
  };
}
