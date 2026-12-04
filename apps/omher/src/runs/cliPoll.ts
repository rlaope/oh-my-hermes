// The Plans tab's CLI agents' list re-read (`runs.cli`): one read at a time, the next planned only after an answer
// came, and only while that answer still shows a live run. A cold `runs.cli` can take longer than the poll interval;
// a timer that fires on its own beat and drops the read still out would never let a slow answer land.

export interface PollOpts<T> {
  /** ms from an answer to the next read */
  every: number;
  /** whether an answer still has a live run (the poll goes on) */
  live: (runs: T) => boolean;
  /** a hidden window reads nothing; it looks again `every` ms later */
  hidden: () => boolean;
  /** each answer, null for a failed read (the poll then goes on as the last answer said) */
  onRuns: (runs: T | null) => void;
}

/** Read now, then again `every` ms after each answer while it is live. Returns a stop that also drops an answer still
 *  out. */
export function pollAfterAnswer<T>(read: () => Promise<T | null>, o: PollOpts<T>): () => void {
  let stopped = false;
  let live = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const later = () => {
    if (!stopped) timer = setTimeout(go, o.every);
  };
  const answered = (runs: T | null) => {
    if (stopped) return;
    o.onRuns(runs);
    if (runs !== null) live = o.live(runs);
    if (live) later();
  };
  function go() {
    if (stopped) return;
    if (o.hidden()) return later();
    read().then(answered, () => answered(null));
  }
  go();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
