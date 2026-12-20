import { afterEach, expect, it, vi } from "vitest";
import { VoiceLiveSession } from "./voiceLive";

afterEach(() => { vi.unstubAllGlobals(); });

async function openCall(protocol?: "frameless_bidi") {
  const sent: string[] = [];
  const events = Object.assign(new EventTarget(), {
    readyState: "open", send: (data: string) => sent.push(data),
  });
  vi.stubGlobal("Audio", class {});
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: async () => ({ getAudioTracks: () => [] }) } });
  vi.stubGlobal("RTCPeerConnection", class extends EventTarget {
    iceGatheringState = "complete";
    localDescription = { sdp: "offer" };
    createDataChannel() { return events; }
    async createOffer() { return this.localDescription; }
    async setLocalDescription() {}
    async setRemoteDescription() {}
  });
  const onDelegation = vi.fn();
  const session = new VoiceLiveSession({ onDelegation, onError: vi.fn(), onClosed: vi.fn() },
    async () => ({ sdp: "answer", session_id: "test", protocol }));
  await session.start([]);
  const receive = (frame: unknown) => events.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(frame) }));
  return { session, receive, onDelegation, frames: () => sent.map((s) => JSON.parse(s)) };
}

const item = { type: "delegation", target: "client", id: "d" };

it("routes only client delegations and carries frameless transcript context", async () => {
  const { receive, onDelegation } = await openCall("frameless_bidi");
  receive({ type: "input_transcript.added", item: { text: "조회" } });
  receive({ type: "delegation.created", item: { ...item, target: "server" } });
  receive({ type: "delegation.created", item: { ...item, id: 1 } });
  receive({ type: "delegation.created", item });
  expect(onDelegation).toHaveBeenCalledTimes(1);
  expect(onDelegation).toHaveBeenCalledWith("d", [expect.objectContaining({ speaker: "user", text: "조회" })]);
});

it("preserves both transcript roles and outer event timestamps", async () => {
  const { receive, onDelegation } = await openCall("frameless_bidi");
  receive({ type: "input_transcript.added", item: { text: "hi" }, start_ms: 0, end_ms: 20 });
  receive({ type: "output_transcript.added", item: { text: "hello" }, start_ms: 21, end_ms: 42 });
  receive({ type: "delegation.created", item });
  expect(onDelegation).toHaveBeenCalledWith("d", [
    { speaker: "user", text: "hi", startMs: 0, endMs: 20 },
    { speaker: "assistant", text: "hello", startMs: 21, endMs: 42 },
  ]);
});

it("keeps API mute and quiet progress frames separate from a subscription", async () => {
  const { session, frames } = await openCall();
  session.setMuted(true);
  session.setMuted(false);
  session.think("d", "checking");
  expect(frames().map(f => f.type)).toEqual(["session.input_audio.mute", "session.input_audio.unmute", "session.thinking.append"]);
  expect(frames()[2]).toMatchObject({ delegation_id: "d", content: "checking" });
});

it("keeps progress quiet and returns UTF-8 safe speakable results on the same delegation", async () => {
  const { session, frames } = await openCall("frameless_bidi");
  const reply = "한글🙂".repeat(72);
  session.think("d", "checking");
  session.speak("d", reply);
  const [progress, ...parts] = frames();
  expect(progress).toMatchObject({ type: "delegation.context.append", channel: "commentary" });
  expect(new Set(parts.map(p => p.event_id)).size).toBe(parts.length);
  for (const part of parts) {
    expect(part).toMatchObject({ type: "delegation.context.append", delegation_item_id: "d", channel: "speakable" });
    expect(new TextEncoder().encode(part.content[0].text).length).toBeLessThanOrEqual(500);
  }
  expect(parts.map(p => p.content[0].text).join("")).toBe(reply);
});

it("maps subscription mute and session-level speech", async () => {
  const { session, frames } = await openCall("frameless_bidi");
  session.setMuted(true);
  session.setMuted(false);
  session.speak(null, "hello");
  expect(frames().map(f => f.type)).toEqual(["input_audio.pause", "input_audio.resume", "session.context.append"]);
});

it("retains the original API exchange when the gateway omits protocol", async () => {
  const { session, receive, onDelegation, frames } = await openCall();
  receive({ type: "session.delegation.created", delegation: item });
  expect(onDelegation).toHaveBeenCalledWith("d", []);
  session.speak("d", "result");
  expect(frames()).toEqual([{ type: "session.commentary.append", delegation_id: "d", event_id: "say_1", content: "result" }]);
});
