/** A clock with timers run by hand. */
export function manualClock(start: number) {
  let now = start;
  let n = 0;
  const q: { at: number; id: number; fn: () => void }[] = [];
  const flush = async () => {
    for (let i = 0; i < 20; i++) await Promise.resolve();
  };
  return {
    now: () => now,
    later: (fn: () => void, ms: number) => {
      q.push({ at: now + ms, id: ++n, fn });
      return n;
    },
    cancel: (id: unknown) => {
      const i = q.findIndex((x) => x.id === id);
      if (i >= 0) q.splice(i, 1);
    },
    async run(ms: number) {
      const end = now + ms;
      await flush();
      for (;;) {
        q.sort((a, b) => a.at - b.at || a.id - b.id);
        const next = q[0];
        if (!next || next.at > end) break;
        q.shift();
        now = next.at;
        next.fn();
        await flush();
      }
      now = end;
    },
  };
}
