// GPT-Live full-duplex WebRTC transport (BOUNDARY rule 99), matching Hermes v1.0.0's `speech/voice/live.py`
// and `apps/desktop/src/lib/voice-live.ts`. The OpenAI API key stays on the person's own Hermes gateway:
// omher only sends the SDP offer + bounded text history to `voice.live_session` and receives `{ session_id, sdp }`.
// Every `session.delegation.created` becomes a normal Hermes turn (`surface: "voice-live"`) and Hermes' answer
// streams back via `session.commentary.append` for the live voice to paraphrase aloud.
import type { VoiceLiveHistoryMessage, VoiceLiveSessionResult } from "../../lib/protocol";
import { setLiveSpeechTap } from "./speech";

export interface LiveTranscriptFragment {
  speaker: "assistant" | "user";
  text: string;
  startMs: number;
  endMs: number;
}

interface LiveServerEvent {
  type: string;
  event_id?: string;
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
  onDelegation: (delegationId: string, context: LiveTranscriptFragment[]) => void;
  onError: (message: string, fatal: boolean) => void;
  onClosed: (reason: string, usageSeconds: number | null) => void;
  onTranscript?: (fragment: LiveTranscriptFragment) => void;
  onSpeakingChange?: (speaking: boolean) => void;
}

const ICE_GATHER_TIMEOUT_MS = 10_000;
const APPEND_CHAR_LIMIT = 1_400;
const CONTEXT_WINDOW_MS = 5 * 60_000;
const CONTEXT_MAX_FRAGMENTS = 80;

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
  return { context: transcript, prompt: prompt || transcript.slice(-400) };
}

async function waitForIceGathering(connection: RTCPeerConnection, signal: AbortSignal): Promise<void> {
  if (connection.iceGatheringState === "complete" || signal.aborted) return;
  await new Promise<void>((resolve, reject) => {
    const cleanup = () => {
      window.clearTimeout(timer);
      connection.removeEventListener("icegatheringstatechange", onState);
      signal.removeEventListener("abort", onAbort);
      connection.removeEventListener("connectionstatechange", onConnection);
    };
    const onAbort = () => {
      cleanup();
      resolve();
    };
    const timer = window.setTimeout(onAbort, ICE_GATHER_TIMEOUT_MS);
    const onState = () => {
      if (connection.iceGatheringState === "complete") onAbort();
    };
    const onConnection = () => {
      if (connection.connectionState === "failed") {
        cleanup();
        reject(new Error("WebRTC connection failed"));
      }
    };
    signal.addEventListener("abort", onAbort, { once: true });
    connection.addEventListener("icegatheringstatechange", onState);
    connection.addEventListener("connectionstatechange", onConnection);
  });
}

export class VoiceLiveSession {
  readonly audio: HTMLAudioElement;
  private readonly handlers: VoiceLiveHandlers;
  private readonly exchangeSdp: (sdp: string, history: VoiceLiveHistoryMessage[]) => Promise<VoiceLiveSessionResult>;
  private peer: RTCPeerConnection | null = null;
  private events: RTCDataChannel | null = null;
  private microphone: MediaStream | null = null;
  private readonly controller = new AbortController();
  private finalized = false;
  private started = false;
  private eventCounter = 0;
  private transcript: LiveTranscriptFragment[] = [];
  private speakingProbe: number | null = null;
  private analyser: AnalyserNode | null = null;
  private audioContext: AudioContext | null = null;
  private lastSpeaking = false;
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
    return this.started && this.events?.readyState === "open";
  }

  private nextEventId(prefix: string): string {
    this.eventCounter += 1;
    return `${prefix}_${this.eventCounter}`;
  }

  private send(event: Record<string, unknown>): boolean {
    if (!this.events || this.events.readyState !== "open") return false;
    this.events.send(JSON.stringify(event));
    return true;
  }

  contextWindow(): LiveTranscriptFragment[] {
    const last = this.transcript[this.transcript.length - 1];
    if (!last) return [];
    const floor = last.endMs - CONTEXT_WINDOW_MS;
    return this.transcript.filter((f) => f.endMs >= floor).slice(-CONTEXT_MAX_FRAGMENTS);
  }

  async start(history: VoiceLiveHistoryMessage[]): Promise<void> {
    if (this.finalized) return;
    if (this.peer) throw new Error("GPT-Live session already started");
    if (!navigator.mediaDevices?.getUserMedia || typeof RTCPeerConnection !== "function") {
      throw new DOMException("WebRTC voice is unavailable in this window", "NotSupportedError");
    }

    const connection = new RTCPeerConnection();
    this.peer = connection;

    connection.addEventListener("track", (event) => {
      if (this.finalized) return;
      const stream = new MediaStream([event.track]);
      this.audio.srcObject = stream;
      void this.audio.play().catch(() => {});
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
    if (this.finalized) {
      microphone.getTracks().forEach((track) => track.stop());
      return;
    }
    this.microphone = microphone;
    for (const track of microphone.getAudioTracks()) {
      connection.addTrack(track, microphone);
    }

    const events = connection.createDataChannel("oai-events");
    this.events = events;
    events.addEventListener("message", ({ data }) => this.handleEvent(String(data)));
    events.addEventListener("close", () => {
      if (!this.finalized) this.finish("connection_lost", null);
    });

    const offer = await connection.createOffer();
    if (this.finalized) return;
    await connection.setLocalDescription(offer);
    await waitForIceGathering(connection, this.controller.signal);
    if (this.finalized) return;

    const sdp = connection.localDescription?.sdp;
    if (!sdp) throw new Error("Missing local SDP offer");

    const response = await this.exchangeSdp(sdp, history);
    if (this.finalized) return;
    if (!response?.sdp) throw new Error("GPT-Live session creation failed");
    this.sessionId = response.session_id || null;
    await connection.setRemoteDescription({ sdp: response.sdp, type: "answer" });
  }

  private armSpeakingProbe(stream: MediaStream): void {
    try {
      const AC =
        (globalThis as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext }).AudioContext ||
        (globalThis as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AC) return;
      const context = new AC();
      if (context.state === "suspended") void context.resume().catch(() => {});
      const source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      this.audioContext = context;
      this.analyser = analyser;
      setLiveSpeechTap(analyser);
      const buffer = new Uint8Array(analyser.frequencyBinCount);
      let quietFrames = 0;

      this.speakingProbe = window.setInterval(() => {
        analyser.getByteTimeDomainData(buffer);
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
      /* speaking indicator and lip-sync are optional */
    }
  }

  private handleEvent(raw: string): void {
    if (this.finalized) return;
    let event: LiveServerEvent;
    try {
      event = JSON.parse(raw) as LiveServerEvent;
    } catch {
      return;
    }
    switch (event.type) {
      case "session.started":
        this.started = true;
        this.sessionId = event.session?.id ?? this.sessionId;
        return;
      case "session.input_transcript.delta":
      case "session.output_transcript.delta": {
        const fragment: LiveTranscriptFragment = {
          speaker: event.type === "session.input_transcript.delta" ? "user" : "assistant",
          text: event.delta ?? "",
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
        if (id) {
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

  think(delegationId: string | null, content: string): void {
    const text = content.replace(/\s+/g, " ").trim().slice(0, APPEND_CHAR_LIMIT);
    if (text) {
      this.send({
        type: "session.thinking.append",
        event_id: this.nextEventId("think"),
        delegation_id: delegationId,
        content: text,
      });
    }
  }

  speak(delegationId: string | null, content: string): void {
    for (const chunk of chunkForCommentary(content)) {
      this.send({
        type: "session.commentary.append",
        event_id: this.nextEventId("say"),
        delegation_id: delegationId,
        content: chunk,
      });
    }
  }

  setMuted(muted: boolean): void {
    for (const track of this.microphone?.getAudioTracks() ?? []) track.enabled = !muted;
    this.send({
      type: muted ? "session.input_audio.mute" : "session.input_audio.unmute",
      event_id: this.nextEventId(muted ? "mute" : "unmute"),
    });
  }

  close(): void {
    if (this.finalized) return;
    try {
      this.send({ type: "session.close" });
    } catch {
      // The connection may have closed as the call ended.
    } finally {
      this.finish("close_requested", null);
    }
  }

  private finish(reason: string, usageSeconds: number | null): void {
    if (this.finalized) return;
    this.finalized = true;
    this.controller.abort();
    if (this.speakingProbe !== null) {
      window.clearInterval(this.speakingProbe);
      this.speakingProbe = null;
    }
    setLiveSpeechTap(null);
    this.analyser?.disconnect();
    this.analyser = null;
    void this.audioContext?.close().catch(() => {});
    this.audioContext = null;
    this.microphone?.getTracks().forEach((tr) => tr.stop());
    this.microphone = null;
    this.events?.close();
    this.events = null;
    this.peer?.close();
    this.peer = null;
    this.audio.srcObject = null;
    this.audio.pause();
    this.handlers.onClosed(reason, usageSeconds);
  }
}
