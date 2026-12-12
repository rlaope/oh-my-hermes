// Keystrokes to the session, in order. One write is in flight at a time; bytes typed meanwhile wait and go out
// together as the next write. Bytes typed before the session id arrives wait for it.

export type WriteFn = (id: number, bytes: Uint8Array) => Promise<void>;

function concat(parts: Uint8Array[]): Uint8Array {
  if (parts.length === 1) return parts[0];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

export class WriteQueue {
  private pending: Uint8Array[] = [];
  private inFlight = false;
  private id: number | null = null;
  private closed = false;

  constructor(private readonly write: WriteFn) {}

  /** The session is open: send what waited, in order. */
  setId(id: number) {
    this.id = id;
    void this.pump();
  }

  /** The channel went away and another is opening: what is typed meanwhile waits for its id. */
  detach() {
    this.id = null;
  }

  push(bytes: Uint8Array) {
    if (this.closed || bytes.length === 0) return;
    this.pending.push(bytes);
    void this.pump();
  }

  /** The screen is going away: nothing more is sent. */
  close() {
    this.closed = true;
    this.pending = [];
  }

  private async pump(): Promise<void> {
    if (this.inFlight || this.id === null || this.closed || this.pending.length === 0) return;
    this.inFlight = true;
    const chunk = concat(this.pending);
    this.pending = [];
    try {
      await this.write(this.id, chunk);
    } catch {
      // a closed session refuses writes; the screen shows the session's end on its own
    } finally {
      this.inFlight = false;
    }
    return this.pump();
  }
}
