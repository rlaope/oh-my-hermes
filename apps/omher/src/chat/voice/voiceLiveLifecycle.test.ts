import { afterEach, expect, it, vi } from "vitest";
import { setSpeechTap } from "./speech";
import { VoiceLiveSession } from "./voiceLive";

afterEach(() => {
  setSpeechTap(null);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function call(protocol?: "frameless_bidi") {
  vi.stubGlobal("window", globalThis);
  vi.stubGlobal("Audio", class {
    pause = vi.fn();
    play = vi.fn(async () => {});
  });
  vi.stubGlobal("MediaStream", class {});
  const tracks = Array.from({ length: 2 }, () => Object.assign(new EventTarget(), {
    readyState: "live", enabled: true, stop: vi.fn(),
  }));
  const stream = { getTracks: () => tracks, getAudioTracks: () => tracks };
  const mic = vi.fn(async () => stream);
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: mic } });
  const channel = Object.assign(new EventTarget(), {
    readyState: "connecting", send: vi.fn(), close: vi.fn(),
  });
  const peer = Object.assign(new EventTarget(), {
    iceGatheringState: "complete", localDescription: { sdp: "offer" },
    addTrack: vi.fn(), createDataChannel: vi.fn(() => channel), close: vi.fn(),
    createOffer: vi.fn(async () => ({ sdp: "offer" })),
    setLocalDescription: vi.fn(async () => {}), setRemoteDescription: vi.fn(async () => {}),
  });
  vi.stubGlobal("RTCPeerConnection", class { constructor() { return peer; } });
  const answer = { sdp: "answer", session_id: "id", protocol };
  const exchange = vi.fn(async () => answer);
  const handlers = { onReady: vi.fn(), onClosed: vi.fn(), onDelegation: vi.fn(), onTranscript: vi.fn(), onError: vi.fn() };
  const session = new VoiceLiveSession(handlers, exchange);
  const receive = (frame: unknown) => channel.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(frame) }));
  function openChannel() {
    channel.readyState = "open";
    channel.dispatchEvent(new Event("open"));
  }
  async function open() {
    await session.start([]);
    openChannel();
    receive({ type: "session.started" });
  }
  return { session, mic, stream, tracks, peer, channel, exchange, answer, handlers, receive, open, openChannel };
}

it.each([undefined, "frameless_bidi"] as const)("signals readiness once without session.started (%s)", async (protocol) => {
  vi.useFakeTimers();
  const { session, handlers, openChannel, receive, channel } = call(protocol);
  await session.start([]);
  channel.dispatchEvent(new Event("open")); // still connecting
  expect(handlers.onReady).not.toHaveBeenCalled();
  openChannel();
  expect(handlers.onReady).toHaveBeenCalledOnce();
  expect(session.connected).toBe(true);
  openChannel();
  receive({ type: "session.started" });
  expect(handlers.onReady).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
  receive({ type: "session.closed" });
});

it.each([true, false])("waits for SDP when the channel opens first (hangup=%s)", async (hangup) => {
  vi.useFakeTimers();
  const { session, peer, handlers, openChannel, receive } = call("frameless_bidi");
  const applied = deferred<void>();
  peer.setRemoteDescription.mockReturnValueOnce(applied.promise);
  const starting = session.start([]);
  await vi.advanceTimersByTimeAsync(0);
  expect(peer.setRemoteDescription).toHaveBeenCalledOnce();
  openChannel();
  receive({ type: "session.started" });
  expect(handlers.onReady).not.toHaveBeenCalled();
  expect(session.connected).toBe(false);
  if (hangup) session.close();
  applied.resolve();
  await starting;
  expect(handlers.onReady).toHaveBeenCalledTimes(hangup ? 0 : 1);
  receive({ type: "session.closed" });
  expect(vi.getTimerCount()).toBe(0);
});

it.each([true, false])("bounds channel startup and ignores late open (hangup=%s)", async (hangup) => {
  vi.useFakeTimers();
  const { session, handlers, tracks, peer, channel, openChannel } = call();
  await session.start([]);
  vi.advanceTimersByTime(14_999);
  expect(handlers.onClosed).not.toHaveBeenCalled();
  if (hangup) session.close();
  vi.advanceTimersByTime(1);
  expect(handlers.onClosed).toHaveBeenCalledExactlyOnceWith(hangup ? "close_requested" : "connection_lost", null);
  openChannel();
  expect(handlers.onReady).not.toHaveBeenCalled();
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
  expect(peer.close).toHaveBeenCalledOnce();
  expect(channel.close).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});

it("rejects an already ended mic before negotiating and releases every track", async () => {
  const { session, tracks, handlers, peer, exchange } = call();
  tracks[1].readyState = "ended";
  await session.start([]);
  expect(handlers.onClosed).toHaveBeenCalledExactlyOnceWith("connection_lost", null);
  expect(peer.createDataChannel).not.toHaveBeenCalled();
  expect(exchange).not.toHaveBeenCalled();
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
});

it.each([true, false])("ends once on mic loss, not temporary mute (ready=%s)", async (ready) => {
  vi.useFakeTimers();
  const { session, tracks, handlers, peer, channel, openChannel } = call("frameless_bidi");
  await session.start([]);
  session.setMuted(true);
  if (ready) openChannel();
  tracks[0].dispatchEvent(new Event("mute"));
  expect(handlers.onClosed).not.toHaveBeenCalled();
  tracks[1].dispatchEvent(new Event("ended"));
  tracks[0].dispatchEvent(new Event("ended"));
  openChannel();
  expect(handlers.onReady).toHaveBeenCalledTimes(ready ? 1 : 0);
  expect(handlers.onClosed).toHaveBeenCalledExactlyOnceWith("connection_lost", null);
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
  expect(peer.close).toHaveBeenCalledOnce();
  expect(channel.close).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});

it("stops every track granted after immediate hangup without starting negotiation", async () => {
  const { session, mic, stream, tracks, peer, exchange, handlers } = call();
  const permission = deferred<typeof stream>();
  mic.mockReturnValueOnce(permission.promise);
  const starting = session.start([]);
  session.close();
  permission.resolve(stream);
  await starting;
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
  expect(peer.addTrack).not.toHaveBeenCalled();
  expect(peer.createDataChannel).not.toHaveBeenCalled();
  expect(exchange).not.toHaveBeenCalled();
  expect(peer.close).toHaveBeenCalledOnce();
  expect(handlers.onClosed).toHaveBeenCalledOnce();
});

it("honors mute requested before microphone permission resolves", async () => {
  const { session, tracks, peer } = call();
  const starting = session.start([]);
  session.setMuted(true);
  await starting;
  expect(peer.addTrack).toHaveBeenCalledTimes(tracks.length);
  for (const track of tracks) expect(track).toMatchObject({ enabled: false });
  session.close();
});

it("ignores malformed transcripts and non-client delegation events", async () => {
  const { handlers, receive, open, session } = call();
  await open();
  receive({ type: "session.input_transcript.delta", delta: {} });
  receive({ type: "session.delegation.created", delegation: { id: "d", target: "server" } });
  expect(handlers.onTranscript).not.toHaveBeenCalled();
  expect(handlers.onDelegation).not.toHaveBeenCalled();
  receive({ type: "session.delegation.created", delegation: { id: "old" } });
  expect(handlers.onDelegation).toHaveBeenCalledExactlyOnceWith("old", []);
  receive({ type: "session.closed" });
  session.close();
});

it("discards a late offer", async () => {
  const { session, peer, exchange } = call();
  const offer = deferred<{ sdp: string }>();
  peer.createOffer.mockReturnValueOnce(offer.promise);
  const starting = session.start([]);
  await vi.waitFor(() => expect(peer.createOffer).toHaveBeenCalledOnce());
  session.close();
  offer.resolve({ sdp: "late" });
  await starting;
  expect(peer.setLocalDescription).not.toHaveBeenCalled();
  expect(exchange).not.toHaveBeenCalled();
});

it("cancels ICE gathering without waiting for the timeout", async () => {
  vi.useFakeTimers();
  const { session, peer, exchange } = call();
  peer.iceGatheringState = "gathering";
  const starting = session.start([]);
  await vi.advanceTimersByTimeAsync(0);
  expect(vi.getTimerCount()).toBe(1);
  session.close();
  expect(vi.getTimerCount()).toBe(0);
  await starting;
  expect(exchange).not.toHaveBeenCalled();
});

it("discards a late answer", async () => {
  const { session, peer, exchange, answer } = call();
  const response = deferred<typeof answer>();
  exchange.mockReturnValueOnce(response.promise);
  const starting = session.start([]);
  await vi.waitFor(() => expect(exchange).toHaveBeenCalledOnce());
  session.close();
  response.resolve(answer);
  await starting;
  expect(peer.setRemoteDescription).not.toHaveBeenCalled();
  expect(session.sessionId).toBeNull();
});

it("releases capture once, ignores late activity and still accepts close usage once", async () => {
  vi.useFakeTimers();
  const { session, open, tracks, channel, handlers, receive, peer } = call();
  await open();
  session.close();
  tracks[0].dispatchEvent(new Event("ended"));
  session.close();
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
  expect(session.connected).toBe(false);
  expect(handlers.onClosed).not.toHaveBeenCalled();
  const late = () => {
    receive({ type: "session.started", session: { id: "late" } });
    receive({ type: "session.input_transcript.delta", delta: "late" });
    receive({ type: "session.delegation.created", delegation: { id: "late" } });
    receive({ type: "error" });
    peer.dispatchEvent(new Event("track"));
  };
  late();
  expect(session.think(null, "late")).toBe(false);
  session.setMuted(false);
  expect(channel.send).toHaveBeenCalledTimes(1);
  expect(channel.send).toHaveBeenCalledWith(JSON.stringify({ type: "session.close" }));
  receive({ type: "session.closed", reason: "done", usage: { seconds: 7 } });
  late();
  channel.dispatchEvent(new Event("close"));
  expect(session.audio.play).not.toHaveBeenCalled();
  expect(session.sessionId).toBe("id");
  expect(handlers.onTranscript).not.toHaveBeenCalled();
  expect(handlers.onDelegation).not.toHaveBeenCalled();
  expect(handlers.onError).not.toHaveBeenCalled();
  expect(handlers.onClosed).toHaveBeenCalledExactlyOnceWith("done", 7);
  expect(vi.getTimerCount()).toBe(0);
});

it("does not clear the replacement speech tap when the old close times out", async () => {
  vi.useFakeTimers();
  const tap = vi.fn();
  setSpeechTap(tap);
  vi.stubGlobal("AudioContext", class {
    createMediaStreamSource() { return { connect: vi.fn() }; }
    createAnalyser() { return { disconnect: vi.fn(), getByteTimeDomainData: vi.fn(), frequencyBinCount: 1 }; }
    async close() {}
  });
  const old = call();
  await old.open();
  old.peer.dispatchEvent(new Event("track"));
  old.session.close();
  const next = call();
  await next.open();
  next.peer.dispatchEvent(new Event("track"));
  vi.advanceTimersByTime(15_000);
  expect(old.handlers.onClosed).toHaveBeenCalledExactlyOnceWith("close_requested", null);
  expect(tap).toHaveBeenLastCalledWith({ analyser: expect.anything() });
  next.receive({ type: "session.closed" });
  expect(tap).toHaveBeenLastCalledWith(null);
});

it.each(["think", "speak"] as const)("%s reports local handoff only for complete sends", async (method) => {
  const { session, channel, open } = call("frameless_bidi");
  await open();
  const text = "a".repeat(1001);
  expect(session[method]("d", text)).toBe(true);
  expect(channel.send).toHaveBeenCalledTimes(3);
  channel.send.mockClear().mockImplementationOnce(() => {}).mockImplementationOnce(() => { throw new Error("full"); });
  expect(session[method]("d", text)).toBe(false);
  expect(channel.send).toHaveBeenCalledTimes(2);
  channel.send.mockClear().mockImplementationOnce(() => { channel.readyState = "closed"; });
  expect(session[method]("d", text)).toBe(false);
  expect(session[method]("d", "closed")).toBe(false);
  expect(channel.send).toHaveBeenCalledOnce();
  session.close();
});

it("reports legacy send failures and falls back to local cleanup if close throws", async () => {
  const { session, channel, open, handlers, tracks } = call();
  await open();
  expect(session.speak(null, "  ")).toBe(false);
  expect(session.think(null, "ok")).toBe(true);
  channel.send.mockImplementation(() => { throw new Error("closed"); });
  expect(session.speak(null, "failed")).toBe(false);
  session.close();
  expect(handlers.onClosed).toHaveBeenCalledExactlyOnceWith("close_requested", null);
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
});

it("releases devices and propagates a startup failure to the caller", async () => {
  const { session, exchange, tracks, peer, channel } = call();
  exchange.mockRejectedValueOnce(new Error("exchange failed"));
  await expect(session.start([])).rejects.toThrow("exchange failed");
  for (const track of tracks) expect(track.stop).toHaveBeenCalledOnce();
  expect(peer.close).toHaveBeenCalledOnce();
  expect(channel.close).toHaveBeenCalledOnce();
});

it.each([false, true])("reports blocked playback only while the track is current (closed=%s)", async (closed) => {
  vi.useFakeTimers();
  const { peer, session, open, handlers } = call("frameless_bidi");
  await open();
  const play = vi.spyOn((session as unknown as { audio: HTMLAudioElement }).audio, "play");
  play.mockRejectedValueOnce(new DOMException("blocked", "NotAllowedError"));
  peer.dispatchEvent(Object.assign(new Event("track"), { track: {} }));
  if (closed) session.close();
  await Promise.resolve();
  expect(handlers.onError).toHaveBeenCalledTimes(closed ? 0 : 1);
  if (!closed) session.close();
});

function probeCall(initialState = "running") {
  vi.useFakeTimers();
  const live = call();
  live.tracks.splice(1); // getUserMedia({ audio: ... }) supplies one audio track
  const track = Object.assign(live.tracks[0], { muted: false });
  const contexts: ProbeContext[] = [];
  class ProbeContext {
    state = initialState;
    sampleRate = 32_000;
    sample = 128;
    resume = vi.fn(async () => {});
    close = vi.fn(async () => {});
    source = { connect: vi.fn(), disconnect: vi.fn() };
    analyser = {
      fftSize: 512, frequencyBinCount: 256, disconnect: vi.fn(), connect: vi.fn(),
      getByteTimeDomainData: vi.fn((data: Uint8Array) => {
        data.fill(128);
        data[data.length - 1] = this.sample;
      }),
    };
    createMediaStreamSource = vi.fn((_stream: MediaStream) => this.source);
    idleOutput = { ...this.analyser, disconnect: vi.fn(), getByteTimeDomainData: vi.fn((data: Uint8Array) => data.fill(128)) };
    createAnalyser = vi.fn().mockReturnValueOnce(this.analyser).mockImplementation(() => this.idleOutput);
    constructor() { contexts.push(this); }
  }
  vi.stubGlobal("AudioContext", ProbeContext);
  vi.stubGlobal("MediaStream", class {
    constructor(private tracks: MediaStreamTrack[]) {}
    getAudioTracks() { return this.tracks; }
  });
  function remoteTrack() {
    const output = { readyState: "live", enabled: true, muted: false };
    live.peer.dispatchEvent(Object.assign(new Event("track"), { track: output }));
    return output;
  }
  return { ...live, contexts, track, ProbeContext, remoteTrack };
}

it.each([44_100, 48_000, 96_000])("covers the poll interval on both tracks at %i Hz without resizing the speaking tap", async rate => {
  const { session, open, contexts, remoteTrack, ProbeContext, receive } = probeCall();
  vi.stubGlobal("AudioContext", class extends ProbeContext { sampleRate = rate; });
  await open();
  expect(session.enableIdleProbe()).toBe(true);
  remoteTrack();
  const [local, remote] = contexts;
  vi.advanceTimersByTime(400);
  expect(session.isQuietForStandby()).toBe(true);
  expect(remote.analyser.fftSize).toBe(512);
  for (const node of [local.analyser, remote.idleOutput]) {
    expect(node.fftSize).toBeGreaterThanOrEqual(rate * 0.2);
    expect(node.getByteTimeDomainData.mock.calls[0][0]).toHaveLength(node.fftSize);
  }
  remote.idleOutput.getByteTimeDomainData.mockImplementationOnce(data => { data.fill(128); data[42] = 192; return data; });
  expect(session.isQuietForStandby()).toBe(false);
  session.disableIdleProbe();
  expect(remote.idleOutput.disconnect).toHaveBeenCalledOnce();
  receive({ type: "session.closed" });
});

it("only probes the existing mic on demand and stops observing without stopping the call", async () => {
  const { session, open, contexts, stream, mic, channel, track, receive } = probeCall();
  const tap = vi.fn();
  setSpeechTap(tap);
  expect(session.enableIdleProbe()).toBe(false);
  await open();
  expect(session.isQuietForStandby()).toBe(false);
  expect(contexts).toHaveLength(0);
  expect(session.enableIdleProbe()).toBe(true);
  expect(session.enableIdleProbe()).toBe(true);
  expect(contexts).toHaveLength(1);
  const [local] = contexts;
  expect(local.createMediaStreamSource).toHaveBeenCalledExactlyOnceWith(stream);
  expect(local.source.connect).toHaveBeenCalledExactlyOnceWith(local.analyser);
  expect(local.analyser.connect).not.toHaveBeenCalled();
  expect(tap).not.toHaveBeenCalled();
  expect(session.isQuietForStandby()).toBe(true);
  expect(local.analyser.getByteTimeDomainData.mock.calls[0][0]).toHaveLength(8192);
  local.sample = 96;
  expect(session.isQuietForStandby()).toBe(false);
  session.setMuted(true);
  expect(session.isQuietForStandby()).toBe(true);
  session.setMuted(false);
  expect(session.isQuietForStandby()).toBe(false);
  local.sample = 128;
  expect(session.isQuietForStandby()).toBe(true);
  session.disableIdleProbe();
  session.disableIdleProbe();
  expect(session.isQuietForStandby()).toBe(false);
  expect(local.source.disconnect).toHaveBeenCalledOnce();
  expect(local.analyser.disconnect).toHaveBeenCalledOnce();
  expect(local.close).toHaveBeenCalledOnce();
  expect(track.stop).not.toHaveBeenCalled();
  expect(session.connected).toBe(true);
  expect(channel.send).toHaveBeenCalledTimes(2); // only mute/unmute
  expect(session.enableIdleProbe()).toBe(true);
  expect(mic).toHaveBeenCalledOnce();
  session.close();
  expect(contexts[1].close).toHaveBeenCalledOnce();
  expect(session.isQuietForStandby()).toBe(false);
  expect(session.enableIdleProbe()).toBe(false);
  receive({ type: "session.closed" });
  expect(vi.getTimerCount()).toBe(0);
});

it("requests resume on opt-in but never counts a suspended context as silence", async () => {
  const { session, contexts, open, receive } = probeCall("suspended");
  await open();
  expect(session.enableIdleProbe()).toBe(true);
  const [local] = contexts;
  expect(local.resume).toHaveBeenCalledOnce();
  await Promise.resolve();
  expect(session.isQuietForStandby()).toBe(false);
  local.state = "running";
  expect(session.isQuietForStandby()).toBe(true);
  local.state = "suspended";
  expect(session.isQuietForStandby()).toBe(false);
  receive({ type: "session.closed" });
  expect(local.close).toHaveBeenCalledOnce();
});

it("does not mistake missing, interrupted or stale mic samples for silence", async () => {
  const { session, contexts, track, open, receive } = probeCall();
  await open();
  expect(session.enableIdleProbe()).toBe(true);
  const read = contexts[0].analyser.getByteTimeDomainData;
  expect(session.isQuietForStandby()).toBe(true);
  read.mockImplementationOnce(() => {});
  expect(session.isQuietForStandby()).toBe(false);
  read.mockImplementationOnce(() => { throw new Error("unavailable"); });
  expect(session.isQuietForStandby()).toBe(false);
  track.muted = true;
  expect(session.isQuietForStandby()).toBe(false);
  track.muted = false;
  track.enabled = false;
  expect(session.isQuietForStandby()).toBe(false);
  track.enabled = true;
  expect(session.isQuietForStandby()).toBe(true);
  track.readyState = "ended";
  expect(session.isQuietForStandby()).toBe(false);
  receive({ type: "session.closed" });
});

it("fails closed without Web Audio or with partial setup, leaving the live mic alone", async () => {
  const { session, open, track, contexts, ProbeContext, receive } = probeCall();
  await open();
  vi.stubGlobal("AudioContext", undefined);
  vi.stubGlobal("webkitAudioContext", undefined);
  expect(session.enableIdleProbe()).toBe(false);
  expect(session.isQuietForStandby()).toBe(false);
  vi.stubGlobal("webkitAudioContext", class extends ProbeContext {
    constructor() {
      super();
      this.source.connect.mockImplementation(() => { throw new Error("unsupported"); });
    }
  });
  expect(session.enableIdleProbe()).toBe(false);
  expect(contexts[0].close).toHaveBeenCalledOnce();
  expect(session.isQuietForStandby()).toBe(false);
  expect(track.stop).not.toHaveBeenCalled();
  expect(session.connected).toBe(true);
  receive({ type: "session.closed" });
});

it("checks remote output between speaking ticks and during the speaking tail even with explicit mic mute", async () => {
  const { session, open, contexts, remoteTrack, receive } = probeCall();
  await open();
  const output = remoteTrack();
  const [remote] = contexts;
  remote.state = "suspended";
  session.setMuted(true);
  expect(session.enableIdleProbe()).toBe(true);
  expect(remote.resume).toHaveBeenCalledOnce();
  expect(session.isQuietForStandby()).toBe(false);
  remote.state = "running";
  vi.advanceTimersByTime(400);
  expect(session.isQuietForStandby()).toBe(true);
  remote.sample = 161;
  expect(session.isQuietForStandby()).toBe(false);
  vi.advanceTimersByTime(100);
  remote.sample = 128;
  expect(session.isQuietForStandby()).toBe(false);
  vi.advanceTimersByTime(400);
  expect(session.isQuietForStandby()).toBe(true);
  output.muted = true;
  expect(session.isQuietForStandby()).toBe(false);
  output.muted = false;
  remote.analyser.getByteTimeDomainData.mockImplementationOnce(() => { throw new Error("lost"); });
  expect(session.isQuietForStandby()).toBe(false);
  session.disableIdleProbe();
  expect(remote.close).not.toHaveBeenCalled();
  receive({ type: "session.closed" });
  expect(remote.close).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});

it("never trusts a prior quiet stream when a replacement has no working monitor", async () => {
  const { session, open, contexts, remoteTrack, receive } = probeCall();
  await open();
  expect(session.enableIdleProbe()).toBe(true);
  remoteTrack();
  vi.advanceTimersByTime(400);
  expect(session.isQuietForStandby()).toBe(true);
  vi.stubGlobal("AudioContext", undefined);
  vi.stubGlobal("webkitAudioContext", undefined);
  remoteTrack();
  expect(session.isQuietForStandby()).toBe(false);
  expect(contexts[1].close).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
  receive({ type: "session.closed" });
});

it("still releases the mic on hangup if an idle node cannot disconnect", async () => {
  const { session, open, contexts, track, receive } = probeCall();
  await open();
  expect(session.enableIdleProbe()).toBe(true);
  contexts[0].source.disconnect.mockImplementation(() => { throw new Error("already disconnected"); });
  session.close();
  expect(contexts[0].close).toHaveBeenCalledOnce();
  expect(track.stop).toHaveBeenCalledOnce();
  receive({ type: "session.closed" });
});
