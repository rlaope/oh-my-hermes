// Both audio windows must cover the longest gap we credit between 150 ms polls.
export const MAX_POLL_GAP_MS = 200;

export class LiveStandby {
  private since?: number;
  private last = 0;

  reset() { this.since = undefined; }

  poll(now: number, quiet: boolean): boolean {
    if (!quiet || now - this.last > MAX_POLL_GAP_MS || now < this.last) this.reset();
    this.last = now;
    if (!quiet) return false;
    this.since ??= now;
    return now - this.since >= 60_000;
  }
}
