/**
 * 키 단위 비동기 요청과 최신 응답을 TTL 동안 공유하는 메모리 캐시를 생성한다.
 */
export function createTtlCache<K, T>(ttlMs: number, fetcher: (key: K) => Promise<T>) {
  const cache = new Map<K, { at: number; p: Promise<T>; data?: T }>();
  return {
    load(key: K, fresh = false): Promise<T> {
      const hit = cache.get(key);
      if (hit && !fresh && Date.now() - hit.at < ttlMs) return hit.p;
      const p = fetcher(key).then((res) => {
        const entry = cache.get(key);
        if (entry && entry.p === p) entry.data = res;
        return res;
      });
      cache.set(key, { at: Date.now(), p });
      p.catch(() => cache.get(key)?.p === p && cache.delete(key));
      return p;
    },
    peek(key: K): T | null {
      const hit = cache.get(key);
      return hit?.data && Date.now() - hit.at < ttlMs ? hit.data : null;
    },
  };
}
