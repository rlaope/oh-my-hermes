// GPT-Live full-duplex WebRTC transport (BOUNDARY rule 99), matching Hermes v1.0.0's `speech/voice/live.py`
// and `apps/desktop/src/lib/voice-live.ts`. The OpenAI API key stays on the person's own Hermes gateway:
// omher only sends the SDP offer + bounded text history to `voice.live_session` and receives the session id, SDP and optional wire dialect.
// The call controller assembles a settled request before submitting a Hermes turn (`surface: "voice-live"`). Its answer
// streams back over the negotiated data channel for the live voice to paraphrase aloud.
import type { VoiceLiveHistoryMessage, VoiceLiveSessionResult } from "../../lib/protocol";
import { setLiveSpeechTap } from "./speech";
import { MAX_POLL_GAP_MS } from "./liveStandby";

export interface LiveTranscriptFragment {
  speaker: "assistant" | "user";
  text: string;
  startMs: number;
  endMs: number;
}

interface LiveServerEvent {
  type: string;
  event_id?: string;
  item?: { type?: unknown; target?: unknown; id?: unknown; text?: unknown };
  delta?: string;
  start_ms?: number;
  end_ms?: number;
  delegation?: { id: string; type: string; target: string };
  error?: { type?: string; code?: string | null; message?: string };
  usage?: { seconds?: number };
  reason?: string;
  session?: { id: string };
}

export interface VoiceLiveHandlers {
  onReady?: () => void;
  onDelegation: (delegationId: string, context: LiveTranscriptFragment[]) => void;
  onError: (message: string, fatal: boolean) => void;
  onClosed: (reason: string, usageSeconds: number | null) => void;
  onTranscript?: (fragment: LiveTranscriptFragment) => void;
  onSpeakingChange?: (speaking: boolean) => void;
}

const CLOSE_TIMEOUT_MS = 15_000;
const CHANNEL_OPEN_TIMEOUT_MS = 15_000;
const ICE_GATHER_TIMEOUT_MS = 10_000;
const APPEND_CHAR_LIMIT = 1_400;
export const CONTEXT_WINDOW_MS = 5 * 60_000;
export const CONTEXT_MAX_FRAGMENTS = 80;

/** Split a reply into append-sized chunks on sentence boundaries (under OpenAI Live's 500-token cap). */
export function chunkForCommentary(text: string, limit = APPEND_CHAR_LIMIT): string[] {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return [];
  if (clean.length <= limit) return [clean];
  const chunks: string[] = [];
  let current = "";
  for (const sentence of clean.split(/(?<=[.!?。！？])\s+/)) {
    if (sentence.length > limit) {
      if (current) {
        chunks.push(current);
        current = "";
      }
      for (let i = 0; i < sentence.length; i += limit) chunks.push(sentence.slice(i, i + limit));
      continue;
    }
    const candidate = current ? `${current} ${sentence}` : sentence;
    if (candidate.length > limit) {
      chunks.push(current);
      current = sentence;
    } else {
      current = candidate;
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

/** Seed history for a new GPT-Live session from the open chat's recent plain-text turns. */
export function toLiveHistory(
  turns: Array<{ role: "assistant" | "user"; text: string }>,
  maxMessages = 24,
  maxChars = 6_000,
): VoiceLiveHistoryMessage[] {
  const out: VoiceLiveHistoryMessage[] = [];
  let budget = maxChars;
  for (const turn of [...turns].reverse()) {
    const text = turn.text.replace(/\s+/g, " ").trim().slice(0, 1_200);
    if (!text) continue;
    if (out.length >= maxMessages || budget - text.length < 0) break;
    budget -= text.length;
    out.unshift({
      type: "message",
      role: turn.role,
      content: [{ type: turn.role === "assistant" ? "output_text" : "input_text", text }],
    });
  }
  return out;
}

/** Turn recent transcript fragments into the Hermes turn's user bubble (`prompt`) and per-turn `voice_context`. */
export function delegationPrompt(context: LiveTranscriptFragment[]): { context: string; prompt: string } {
  const turns: Array<{ speaker: "assistant" | "user"; text: string }> = [];
  for (const fragment of context) {
    const last = turns[turns.length - 1];
    if (last && last.speaker === fragment.speaker) last.text += fragment.text;
    else turns.push({ speaker: fragment.speaker, text: fragment.text });
  }
  const lastUser = [...turns].reverse().find((t) => t.speaker === "user");
  const prompt = (lastUser?.text ?? "").replace(/\s+/g, " ").trim();
  const transcript = turns
    .map((t) => `${t.speaker === "user" ? "User" : "Voice assistant"}: ${t.text.replace(/\s+/g, " ").trim()}`)
    .filter((line) => !line.endsWith(": "))
    .join("\n");
  return { context: transcript, prompt };
}

// Codex limits each context append to 500 UTF-8 bytes, not characters.
function splitFrameless(text: string): string[] {
  const encoder = new TextEncoder();
  const parts: string[] = [];
  let start = 0;
  let offset = 0;
  let bytes = 0;
  for (const point of text) {
    const size = encoder.encode(point).length;
    if (bytes + size > 500) {
      parts.push(text.slice(start, offset));
      start = offset;
      bytes = 0;
    }
    offset += point.length;
    bytes += size;
  }
  parts.push(text.slice(start));
  return parts;
}

function waitForIceGathering(connection: RTCPeerConnection, signal: AbortSignal): Promise<void> {
  if (connection.iceGatheringState === "complete" || signal.aborted) return Promise.resolve();
  return new Promise<void>((resolve) => {
    const done = () => {
      window.clearTimeout(timer);
      connection.removeEventListener("icegatheringstatechange", onState);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const onState = () => {
      if (connection.iceGatheringState === "complete") done();
    };
    const timer = window.setTimeout(done, ICE_GATHER_TIMEOUT_MS);
    connection.addEventListener("icegatheringstatechange", onState);
    signal.addEventListener("abort", done);
  });
}

function audioContextConstructor() {
  return globalThis.AudioContext || (globalThis as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
}

function releaseProbe(context: AudioContext | null, ...nodes: (AudioNode | null)[]): void {
  // Optional Web Audio teardown must never prevent the live mic tracks from stopping.
  for (const node of nodes) {
    try { node?.disconnect(); } catch { /* already detached */ }
  }
  try { void context?.close().catch(() => {}); } catch { /* unavailable */ }
}

function idleWindow(context: AudioContext) {
  // Overlap reads even across audio render quanta. Never truncate a high-rate input.
  const samples = context.sampleRate * MAX_POLL_GAP_MS / 1000 + 256;
  if (!(samples > 256 && samples <= 32768)) throw new Error("Unsupported standby sample rate");
  const analyser = context.createAnalyser();
  if (typeof analyser.getByteTimeDomainData !== "function") throw new Error("Audio sensing unavailable");
  analyser.fftSize = 2 ** Math.ceil(Math.log2(samples));
  return { analyser, buffer: new Uint8Array(analyser.fftSize) };
}

function quietWindow(analyser: AnalyserNode, buffer: Uint8Array<ArrayBuffer>): boolean {
  try {
    analyser.getByteTimeDomainData(buffer);
    return buffer.length > 0 && buffer.every((sample) => Math.abs(sample - 128) <= 2);
  } catch {
    return false;
  } finally {
    buffer.fill(0); // Discard samples; a partial or missing next read cannot look like silence (128).
  }
}

export class VoiceLiveSession {
  readonly audio: HTMLAudioElement;
  private readonly handlers: VoiceLiveHandlers;
  private readonly exchangeSdp: (sdp: string, history: VoiceLiveHistoryMessage[]) => Promise<VoiceLiveSessionResult>;
  private peer: RTCPeerConnection | null = null;
  private events: RTCDataChannel | null = null;
  private microphone: MediaStream | null = null;
  private muted = false;
  private closeTimer: number | null = null;
  // Abort media and negotiation immediately; keep the channel for session.closed usage.
  private readonly lifetime = new AbortController();
  private finalized = false;
  private ready = false;
  private frameless = false;
  private eventCounter = 0;
  private transcript: LiveTranscriptFragment[] = [];
  private speakingProbe: number | null = null;
  private analyser: AnalyserNode | null = null;
  private audioContext: AudioContext | null = null;
  private lastSpeaking: boolean | null = null;
  private idleOutput: ReturnType<typeof idleWindow> | null = null;
  private idleProbe: {
    context: AudioContext;
    track: MediaStreamTrack;
    source: MediaStreamAudioSourceNode;
    analyser: AnalyserNode;
    buffer: Uint8Array<ArrayBuffer>;
  } | null = null;
  sessionId: string | null = null;
  activeDelegationId: string | null = null;

  constructor(
    handlers: VoiceLiveHandlers,
    exchangeSdp: (sdp: string, history: VoiceLiveHistoryMessage[]) => Promise<VoiceLiveSessionResult>,
  ) {
    this.handlers = handlers;
    this.exchangeSdp = exchangeSdp;
    this.audio = new Audio();
    this.audio.autoplay = true;
  }

  get connected(): boolean {
    return !this.lifetime.signal.aborted && this.ready && this.events?.readyState === "open";
  }

  private nextEventId(prefix: string): string {
    this.eventCounter += 1;
    return `${prefix}_${this.eventCounter}`;
  }

  private send(event: Record<string, unknown>): boolean {
    if (!this.events || this.events.readyState !== "open") return false;
    try {
      this.events.send(JSON.stringify(event));
      return true;
    } catch {
      return false;
    }
  }

  contextWindow(): LiveTranscriptFragment[] {
    const last = this.transcript[this.transcript.length - 1];
    if (!last) return [];
    const floor = last.endMs - CONTEXT_WINDOW_MS;
    return this.transcript.filter((f) => f.endMs >= floor).slice(-CONTEXT_MAX_FRAGMENTS);
  }

  async start(history: VoiceLiveHistoryMessage[]): Promise<void> {
    if (this.peer || this.lifetime.signal.aborted) throw new Error("GPT-Live session already started");
    if (!navigator.mediaDevices?.getUserMedia || typeof RTCPeerConnection !== "function") {
      throw new DOMException("WebRTC voice is unavailable in this window", "NotSupportedError");
    }

    const connection = new RTCPeerConnection();
    this.peer = connection;
    try {
      await this.connect(connection, history);
    } catch (error) {
      if (this.lifetime.signal.aborted) return;
      // start's caller reports the actual failure; don't also signal a remote hangup.
      this.dispose();
      throw error;
    }
  }

  private async connect(connection: RTCPeerConnection, history: VoiceLiveHistoryMessage[]): Promise<void> {
    const { signal } = this.lifetime;
    connection.addEventListener("track", (event) => {
      if (signal.aborted) return;
      const stream = new MediaStream([event.track]);
      this.audio.srcObject = stream;
      void this.audio.play().catch(() => {
        if (!signal.aborted && this.audio.srcObject === stream) {
          this.handlers.onError("Voice playback failed. Please check the chat.", true);
        }
      });
      this.armSpeakingProbe(stream);
    });
    connection.addEventListener("connectionstatechange", () => {
      if (connection.connectionState === "failed" || connection.connectionState === "disconnected") {
        this.finish("connection_lost", null);
      }
    });

    const microphone = await navigator.mediaDevices.getUserMedia({
      audio: { autoGainControl: true, echoCancellation: true, noiseSuppression: true },
    });
    if (signal.aborted) {
      microphone.getTracks().forEach((track) => track.stop());
      return;
    }
    this.microphone = microphone;
    const micEnded = () => {
      if (!signal.aborted) this.finish("connection_lost", null);
    };
    for (const track of microphone.getAudioTracks()) {
      track.addEventListener("ended", micEnded, { signal });
      if (track.readyState === "ended") return micEnded();
      if (this.muted) track.enabled = false;
      connection.addTrack(track, microphone);
    }

    const events = connection.createDataChannel("oai-events");
    this.events = events;

    events.addEventListener("message", ({ data }) => this.handleEvent(String(data)));
    events.addEventListener("close", () => {
      if (!this.finalized) this.finish("connection_lost", null);
    });

    const offer = await connection.createOffer();
    if (signal.aborted) return;
    await connection.setLocalDescription(offer);
    if (signal.aborted) return;
    await waitForIceGathering(connection, signal);
    if (signal.aborted) return;

    const sdp = connection.localDescription?.sdp;
    if (!sdp) throw new Error("Missing local SDP offer");

    const response = await this.exchangeSdp(sdp, history);
    if (signal.aborted) return;
    if (!response?.sdp) throw new Error("GPT-Live session creation failed");
    this.frameless = response.protocol === "frameless_bidi";
    this.sessionId = response.session_id || null;
    await connection.setRemoteDescription({ sdp: response.sdp, type: "answer" });
    if (signal.aborted) return;

    // Open can race the SDP promise, and not every dialect emits session.started.
    let timer: number | undefined;
    const cancelStartup = () => {
      if (timer !== undefined) window.clearTimeout(timer);
      events.removeEventListener("open", onOpen);
      signal.removeEventListener("abort", cancelStartup);
    };
    const onOpen = () => {
      if (signal.aborted || events.readyState !== "open") return;
      cancelStartup();
      this.ready = true;
      if (this.muted) this.setMuted(true);
      this.handlers.onReady?.();
    };
    if (events.readyState === "open") return onOpen();
    timer = window.setTimeout(() => this.finish("connection_lost", null), CHANNEL_OPEN_TIMEOUT_MS);
    signal.addEventListener("abort", cancelStartup);
    events.addEventListener("open", onOpen);
  }

  /** Called from the opt-in click. Tap the existing mic only; no playback or speech tap. */
  enableIdleProbe(): boolean {
    if (!this.connected || !this.microphone) return false;
    if (this.idleProbe) return true;
    // A MediaStreamAudioSourceNode observes only one track. Don't infer silence for other inputs.
    const tracks = this.microphone.getAudioTracks();
    if (tracks.length !== 1 || tracks[0].readyState !== "live") return false;
    let context: AudioContext | null = null;
    try {
      const AC = audioContextConstructor();
      if (!AC) return false;
      if (this.audioContext?.state === "suspended") void this.audioContext.resume().catch(() => {});
      context = new AC();
      if (context.state === "suspended") void context.resume().catch(() => {});
      const source = context.createMediaStreamSource(this.microphone);
      const local = idleWindow(context);
      source.connect(local.analyser);
      this.idleProbe = { context, track: tracks[0], source, ...local };
      this.armIdleOutput();
      return true;
    } catch {
      releaseProbe(context);
      return false;
    }
  }

  // Keep the small lip-sync analyser unchanged. The remote track may arrive after opt-in.
  private armIdleOutput(): void {
    if (!this.idleProbe || !this.analyser || !this.audioContext) return;
    try {
      const output = idleWindow(this.audioContext);
      this.analyser.connect(output.analyser);
      this.idleOutput = output;
    } catch { /* With a remote track, missing output samples block standby. */ }
  }

  private stopIdleOutput(): void {
    if (!this.idleOutput) return;
    try { this.analyser?.disconnect(this.idleOutput.analyser); } catch { /* already detached */ }
    releaseProbe(null, this.idleOutput.analyser);
    this.idleOutput = null;
  }

  disableIdleProbe(): void {
    this.stopIdleOutput();
    const probe = this.idleProbe;
    if (!probe) return;
    this.idleProbe = null;
    releaseProbe(probe.context, probe.source, probe.analyser);
  }

  isQuietForStandby(): boolean {
    const probe = this.idleProbe;
    if (!this.connected || !probe || probe.context.state !== "running") return false;
    const tracks = this.microphone?.getAudioTracks();
    if (tracks?.length !== 1 || tracks[0] !== probe.track || probe.track.readyState !== "live") return false;
    const localQuiet = this.muted ? !probe.track.enabled
      : probe.track.enabled && !probe.track.muted && quietWindow(probe.analyser, probe.buffer);
    if (!localQuiet) return false;

    // No remote track yet is fine. Once attached, require both the speaking tail and a fresh sample.
    const stream = this.audio.srcObject;
    if (!stream) return true;
    if (!this.analyser || this.audioContext?.state !== "running" || this.lastSpeaking !== false) return false;
    if (!(stream instanceof MediaStream)) return false;
    const output = stream.getAudioTracks?.();
    if (output?.length !== 1 || output[0].readyState !== "live" || !output[0].enabled || output[0].muted) return false;
    return !!this.idleOutput && quietWindow(this.analyser, probe.buffer.subarray(0, this.analyser.fftSize)) &&
      quietWindow(this.idleOutput.analyser, this.idleOutput.buffer);
  }

  private armSpeakingProbe(stream: MediaStream): void {
    this.stopSpeakingProbe(); // Never use a previous track's silence for a replacement.
    try {
      const AC = audioContextConstructor();
      if (!AC) return;
      const context = new AC();
      this.audioContext = context;
      if (context.state === "suspended") void context.resume().catch(() => {});
      const source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      this.analyser = analyser;
      this.armIdleOutput();
      setLiveSpeechTap(analyser);
      const buffer = new Uint8Array(analyser.frequencyBinCount);
      let quietFrames = 0;

      this.speakingProbe = window.setInterval(() => {
        try {
          analyser.getByteTimeDomainData(buffer);
        } catch {
          this.lastSpeaking = null;
          return;
        }
        let peak = 0;
        for (let i = 0; i < buffer.length; i += 1) peak = Math.max(peak, Math.abs(buffer[i] - 128));
        const loud = peak > 6;
        quietFrames = loud ? 0 : quietFrames + 1;
        const speaking = loud || quietFrames < 4;
        if (speaking !== this.lastSpeaking) {
          this.lastSpeaking = speaking;
          this.handlers.onSpeakingChange?.(speaking);
        }
      }, 100);
    } catch {
      this.stopSpeakingProbe();
      /* speaking indicator and lip-sync are optional */
    }
  }

  private handleEvent(raw: string): void {
    let event: LiveServerEvent;
    try {
      event = JSON.parse(raw) as LiveServerEvent;
    } catch {
      return;
    }
    if (this.finalized || (this.lifetime.signal.aborted && event?.type !== "session.closed")) return;
    if (!event || typeof event.type !== "string") return;
    if (this.frameless) {
      const item = event.item;
      if (event.type === "delegation.created") {
        if (item?.type !== "delegation" || item.target !== "client" || typeof item.id !== "string" || !item.id.trim()) return;
        event = { type: "session.delegation.created", delegation: { type: "delegation", target: "client", id: item.id } };
      } else if (event.type === "input_transcript.added" || event.type === "output_transcript.added") {
        if (typeof item?.text !== "string") return;
        event.type = event.type === "input_transcript.added" ? "session.input_transcript.delta" : "session.output_transcript.delta";
        event.delta = item.text;
      }
    }
    switch (event.type) {
      case "session.started":
        this.sessionId = event.session?.id ?? this.sessionId;
        return;
      case "session.input_transcript.delta":
      case "session.output_transcript.delta": {
        if (typeof event.delta !== "string") return;
        const fragment: LiveTranscriptFragment = {
          speaker: event.type === "session.input_transcript.delta" ? "user" : "assistant",
          text: event.delta,
          startMs: event.start_ms ?? 0,
          endMs: event.end_ms ?? Date.now(),
        };
        this.transcript.push(fragment);
        if (this.transcript.length > 2_000) this.transcript.splice(0, this.transcript.length - 1_500);
        this.handlers.onTranscript?.(fragment);
        return;
      }
      case "session.delegation.created": {
        const id = event.delegation?.id;
        const target = event.delegation?.target;
        if (typeof id === "string" && id.trim() && (target === undefined || target === "client")) {
          this.activeDelegationId = id;
          this.handlers.onDelegation(id, this.contextWindow());
        }
        return;
      }
      case "error": {
        if ((event.error?.code ?? "") === "context_injection_incomplete") return;
        this.handlers.onError(event.error?.message ?? "GPT-Live error", false);
        return;
      }
      case "session.closed":
        this.finish(event.reason ?? "closed", event.usage?.seconds ?? null);
        return;
      default:
        return;
    }
  }

  // Mirror Hermes Desktop's voice-live-wire.ts contract without importing its Electron app.
  // Split before the legacy UTF-16 slicing so a surrogate pair cannot straddle two frames.
  private append(delegationId: string | null, content: string, progress: boolean): boolean {
    const text = content.replace(/\s+/g, " ").trim();
    if (!text || this.lifetime.signal.aborted) return false;
    const chunks = this.frameless ? splitFrameless(text)
      : progress ? [text.slice(0, APPEND_CHAR_LIMIT)] : chunkForCommentary(text);
    for (const chunk of chunks) {
      const event_id = this.nextEventId(progress ? "think" : "say");
      const sent = this.frameless
        ? this.send({
          ...(delegationId ? { type: "delegation.context.append", delegation_item_id: delegationId }
            : { type: "session.context.append" }),
          event_id,
          channel: progress ? "commentary" : "speakable",
          content: [{ type: "input_text", text: chunk }],
        })
        : this.send({
          type: progress ? "session.thinking.append" : "session.commentary.append",
          event_id, delegation_id: delegationId, content: chunk,
        });
      if (!sent) return false;
    }
    return true;
  }

  think(delegationId: string | null, content: string): boolean {
    return this.append(delegationId, content, true);
  }

  speak(delegationId: string | null, content: string): boolean {
    return this.append(delegationId, content, false);
  }

  setMuted(muted: boolean): void {
    if (this.lifetime.signal.aborted) return;
    this.muted = muted;
    for (const track of this.microphone?.getAudioTracks() ?? []) track.enabled = !muted;
    this.send({
      type: this.frameless ? (muted ? "input_audio.pause" : "input_audio.resume")
        : (muted ? "session.input_audio.mute" : "session.input_audio.unmute"),
      event_id: this.nextEventId(muted ? "mute" : "unmute"),
    });
  }

  close(): void {
    if (this.lifetime.signal.aborted) return;
    this.stopMedia();
    if (!this.send({ type: "session.close" })) {
      this.finish("close_requested", null);
      return;
    }
    if (!this.finalized) {
      this.closeTimer = window.setTimeout(() => this.finish("close_requested", null), CLOSE_TIMEOUT_MS);
    }
  }

  private stopSpeakingProbe(): void {
    this.stopIdleOutput();
    this.lastSpeaking = null;
    if (this.speakingProbe !== null) {
      window.clearInterval(this.speakingProbe);
      this.speakingProbe = null;
    }
    if (this.analyser) setLiveSpeechTap(null);
    releaseProbe(this.audioContext, this.analyser);
    this.analyser = null;
    this.audioContext = null;
  }

  private stopMedia(): void {
    if (this.lifetime.signal.aborted) return;
    this.lifetime.abort();
    this.disableIdleProbe();
    this.stopSpeakingProbe();
    this.microphone?.getTracks().forEach((tr) => tr.stop());
    this.microphone = null;
    this.audio.srcObject = null;
    this.audio.pause();
  }

  private dispose(): void {
    this.finalized = true;
    this.stopMedia();
    if (this.closeTimer !== null) {
      window.clearTimeout(this.closeTimer);
      this.closeTimer = null;
    }
    this.events?.close();
    this.events = null;
    this.peer?.close();
    this.peer = null;
  }

  private finish(reason: string, usageSeconds: number | null): void {
    if (this.finalized) return;
    this.dispose();
    this.handlers.onClosed(reason, usageSeconds);
  }
}