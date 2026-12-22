// Adapted from Hermes Desktop's voice-live-utterance-hold.ts (see THIRD_PARTY_NOTICES.md).
// One clock for stop words and hand-off. Never invent a delegation or steer a running turn.
import { isVoiceStopPhrase } from "./voiceGuard";
import { CONTEXT_MAX_FRAGMENTS, CONTEXT_WINDOW_MS, delegationPrompt, type LiveTranscriptFragment } from "./voiceLive";

const DELEGATION_SETTLE_MS = 1_500;
const DELEGATION_HOLD_MAX_MS = 8_000;
const VOICE_CONTEXT_MAX = 6_000; // The bridge clips the tail. Keep the current request intact.

// Test whole user runs, not arbitrary word suffixes. An acknowledgement can
// split a cancellation itself ("st" / assistant / "op").
function interruptedStop(fragments: LiveTranscriptFragment[], handoffs?: ReadonlySet<number>): boolean {
  let suffix = "";
  let interrupted = false;
  for (let i = fragments.length - 1; i >= 0; i--) {
    const { speaker, text } = fragments[i];
    if (handoffs?.has(i + 1)) interrupted = true;
    if (speaker === "assistant") {
      interrupted = true;
      continue;
    }
    if (!text) continue;
    // An acknowledgement is not itself a word boundary ("non" / "st" / "op").
    if (interrupted && isVoiceStopPhrase(suffix) &&
        (!/[\p{L}\p{N}\p{M}]$/u.test(text) || !/^[\p{L}\p{N}\p{M}]/u.test(suffix))) return true;
    suffix = text + suffix;
    interrupted = false;
  }
  return isVoiceStopPhrase(suffix);
}

interface HoldHost {
  stop(): void;
  busy(): boolean;
  watch(listener: () => void): () => void;
  submit(id: string, request: ReturnType<typeof delegationPrompt>): void;
  repeat(id: string, busy: boolean): void;
}

export class LiveUtteranceHold {
  private readonly seen = new Set<string>();
  private disposed = false;
  private fragments: LiveTranscriptFragment[] = [];
  // Retain clarifying dialogue only since the previous claim; never replay a consumed tail.
  private unclaimed = new WeakSet<LiveTranscriptFragment>();
  private lastUserAt = 0;
  private timer: number | null = null;
  private busy = false;
  private unwatch?: () => void;
  private overflow = false;
  private discardTail = false;
  private orphan: { id: string; timer: number } | null = null;
  private held: { id: string; since: number; boundaries: Set<number>; history: LiveTranscriptFragment[]; repeatOnly: boolean } | null = null;
  private readonly host: HoldHost;

  constructor(host: HoldHost) {
    this.host = host;
  }

  heard(frag: LiveTranscriptFragment) {
    if (this.disposed) return;
    const word = frag.speaker === "user" && Boolean(frag.text.trim());
    if (!word && !this.fragments.length) {
      if (frag.speaker === "assistant" && !this.discardTail) this.unclaimed.add(frag);
      return;
    }
    const now = performance.now();
    if (word) {
      if (now - this.lastUserAt >= DELEGATION_SETTLE_MS) {
        // The timer may still be queued behind a busy renderer. Never give its id to new speech.
        if (this.timer !== null) this.arm();
        if (this.disposed) return;
        if (this.busy || this.overflow) this.unclaimed = new WeakSet();
        this.reset();
        this.discardTail = false;
      }
      this.lastUserAt = now;
      if (this.discardTail) return;
      // A typed turn can start and finish entirely between two speech events.
      if (!this.unwatch) this.unwatch = this.host.watch(() => { this.busy ||= this.host.busy(); });
      this.busy ||= this.host.busy();
    }
    this.unclaimed.add(frag);
    // Acknowledgements mark a possible stop boundary, but their length is irrelevant.
    if (frag.speaker === "assistant" && this.fragments.at(-1)?.speaker === "assistant") return;
    if (this.fragments.length < CONTEXT_MAX_FRAGMENTS) this.fragments.push(frag);
    else if (word) this.overflow = true;
    if (word) this.arm();
  }

  delegationCreated(id: string, context: LiveTranscriptFragment[]) {
    if (this.disposed || typeof id !== "string" || !id.trim()) return;
    const repeatOnly = this.orphan?.id === id;
    if (this.seen.has(id) && (!repeatOnly || !this.fragments.length)) return;
    this.seen.add(id);
    if (!this.fragments.length) {
      // A missing transcript is never authority to claim the next utterance.
      this.clearOrphan();
      if (this.discardTail || this.host.busy()) return;
      const timer = window.setTimeout(() => {
        this.orphan = null;
        if (!this.fragments.length) {
          if (!this.host.busy()) this.host.repeat(id, false);
          return;
        }
        // Reuse the quiet/stop gate and retire these words before asking again.
        this.held = { id, since: performance.now(), boundaries: new Set(), history: [], repeatOnly: true };
        this.arm();
      }, DELEGATION_HOLD_MAX_MS);
      this.orphan = { id, timer };
      return;
    }
    // A timestamp-filtered context can contain old requests. Only claim fresh speech.
    const needsMatch = this.held ? this.held.repeatOnly : !this.overflow || repeatOnly;
    if (needsMatch && !delegationPrompt(context.filter(f => this.fragments.includes(f))).prompt) return;
    this.busy ||= this.host.busy();
    if (this.held) {
      this.held.id = id;
      this.held.repeatOnly = false;
      this.held.boundaries.add(this.fragments.length);
      return;
    }
    const now = performance.now();
    if (now - this.lastUserAt >= CONTEXT_WINDOW_MS) return;
    this.clearOrphan();
    const start = context.indexOf(this.fragments[0]);
    const history = start > 0 ? context.slice(0, start).filter(f => this.unclaimed.has(f)) : [];
    this.held = { id, since: now, boundaries: new Set([this.fragments.length]), history, repeatOnly };
    this.arm();
  }

  get pending() {
    return !!this.held || !!this.orphan || this.timer !== null;
  }

  dispose() {
    this.disposed = true;
    this.clearOrphan();
    this.reset();
  }

  private clearOrphan() {
    if (this.orphan) window.clearTimeout(this.orphan.timer);
    this.orphan = null;
  }

  private reset() {
    this.unwatch?.();
    this.unwatch = undefined;
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
    this.fragments = [];
    this.overflow = false;
    this.busy = false;
    this.held = null;
  }

  private arm() {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
    const now = performance.now();
    const quiet = DELEGATION_SETTLE_MS - (now - this.lastUserAt);
    const remaining = this.held ? DELEGATION_HOLD_MAX_MS - (now - this.held.since) : Infinity;
    const wait = Math.min(quiet, remaining);
    if (wait > 0) {
      this.timer = window.setTimeout(() => this.arm(), Math.ceil(wait));
      return;
    }
    if (!this.overflow && interruptedStop(this.fragments, this.held?.boundaries)) {
      this.clearOrphan();
      return this.host.stop();
    }
    if (!this.held) return;
    const { id, history, repeatOnly } = this.held;
    // At the cap, failing closed is safer than executing a prefix or its orphaned tail.
    const { overflow } = this;
    const busy = this.busy || this.host.busy();
    // Compare deadlines, not callback time: a late timer can find both already expired.
    this.discardTail = quiet > remaining;
    const words = this.fragments.filter(f => f.speaker === "user");
    this.unclaimed = new WeakSet();
    this.reset();
    if (repeatOnly) {
      if (!busy) this.host.repeat(id, false);
      return;
    }
    if (this.discardTail || overflow || busy) return this.host.repeat(id, busy);
    const request = delegationPrompt(words);
    const room = CONTEXT_MAX_FRAGMENTS - words.length;
    const prior = room > 0 ? delegationPrompt(history.slice(-room)).context : "";
    if (request.context.length > VOICE_CONTEXT_MAX) return this.host.repeat(id, false);
    if (prior && prior.length + 1 + request.context.length <= VOICE_CONTEXT_MAX) {
      request.context = `${prior}\n${request.context}`;
    }
    this.host.submit(id, request);
  }
}
