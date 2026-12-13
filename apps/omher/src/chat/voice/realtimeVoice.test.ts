import { describe, expect, it, vi } from "vitest";
import type { BridgeEvent } from "../../lib/protocol";
import { float32ToS16leBase64, startPcmCapture } from "./pcmCapture";
import { decodeS16leBase64, openTtsStream } from "./pcmPlayer";
import { AudibleWindow, isTtsEcho, isVoiceStopPhrase, unsentReplyDelta } from "./voiceGuard";
import { chunkForCommentary, delegationPrompt, toLiveHistory, VoiceLiveSession } from "./voiceLive";
import { allowVoice, callConsentScope, voiceAllowed } from "./voice";
import { mouthFromSamples } from "../../her/lipsync";

const memory = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
};

describe("PCM s16le encode/decode", () => {
  it("round-trips Float32 samples through s16le base64 within 16-bit quantization error", () => {
    const src = new Float32Array([-1, -0.5, 0, 0.25, 0.75, 1]);
    const b64 = float32ToS16leBase64(src);
    const out = decodeS16leBase64(b64);
    expect(out.length).toBe(src.length);
    for (let i = 0; i < src.length; i += 1) {
      expect(Math.abs(out[i] - src[i])).toBeLessThan(0.001);
    }
  });

  it("closes a capture immediately while its audio context is resuming", async () => {
    let resume!: () => void;
    const resuming = new Promise<void>((resolve) => { resume = resolve; });
    const close = vi.fn(async () => {});
    vi.stubGlobal("AudioContext", class {
      state = "suspended";
      resume = () => resuming;
      close = close;
    });
    try {
      const abort = new AbortController();
      const opening = startPcmCapture({} as MediaStream, vi.fn(), abort.signal);
      abort.abort();
      expect(close).toHaveBeenCalledOnce();
      resume();
      expect(await opening).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("voice stop phrase & speaker echo guard", () => {
  it("matches bare English and Korean stop phrases, never real requests", () => {
    for (const s of ["stop", "Stop!", "  goodbye. ", "그만", "대화 종료!", "종료"]) {
      expect(isVoiceStopPhrase(s)).toBe(true);
    }
    for (const s of ["stop the server", "cancel the build", "그만하고 이거 수정해줘", "hello"]) {
      expect(isVoiceStopPhrase(s)).toBe(false);
    }
  });

  it("drops spoken reply echoes while preserving short genuine answers and unrelated speech", () => {
    const audible = "The deployment finished cleanly on production with zero errors.";
    expect(isTtsEcho("deployment finished cleanly on production", audible)).toBe(true);
    expect(isTtsEcho("yes", "Yes.")).toBe(false);
    expect(isTtsEcho("네", "네, 알겠습니다.")).toBe(false);
    expect(isTtsEcho("please check the database migration logs", audible)).toBe(false);
    expect(isTtsEcho("서버 배포가 정상적으로 완료되었습니다", "방금 서버 배포가 정상적으로 완료되었습니다.")).toBe(true);
  });

  it("AudibleWindow tracks initial and appended spoken text only within the active window", () => {
    const w = new AudibleWindow();
    const h1 = w.markStart("first reply spoken", 1000);
    h1.append("and second sentence");
    h1.end(3000);
    const h2 = w.markStart("third reply spoken", 8000);
    expect(w.audibleBetween(2000, 4000)).toContain("first reply");
    expect(w.audibleBetween(2000, 4000)).toContain("second sentence");
    expect(w.audibleBetween(2000, 4000)).not.toContain("third reply");
    expect(w.audibleBetween(9000, 10000)).toContain("third reply");
    h2.end(9500);
    expect(w.audibleBetween(12000, 13000)).toBe("");
  });
});

describe("GPT-Live commentary, history and delegation helpers", () => {
  it("stops microphone tracks delivered after the session was closed", async () => {
    const stop = vi.fn();
    const peerClose = vi.fn();
    const onClosed = vi.fn();
    const exchange = vi.fn();
    let grant!: (stream: unknown) => void;
    const capture = new Promise((resolve) => { grant = resolve; });
    vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: () => capture } });
    vi.stubGlobal("RTCPeerConnection", class extends EventTarget { close = peerClose; });
    vi.stubGlobal("Audio", class { pause() {} });
    try {
      const session = new VoiceLiveSession({ onClosed, onDelegation: vi.fn(), onError: vi.fn() }, exchange);
      const starting = session.start([]);
      session.close();
      expect(peerClose).toHaveBeenCalledOnce();
      expect(onClosed).toHaveBeenCalledWith("close_requested", null);
      grant({ getTracks: () => [{ stop }] });
      await starting;
      expect(stop).toHaveBeenCalledOnce();
      expect(exchange).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("chunks long commentary on sentence boundaries under the vendor limit", () => {
    const text = "First sentence here. Second sentence here. Third sentence here.";
    const chunks = chunkForCommentary(text, 44);
    expect(chunks.length).toBe(2);
    expect(chunks.every((c) => c.length <= 44)).toBe(true);
    expect(chunks.join(" ")).toBe(text);
  });

  it("builds bounded Live history newest-preserving", () => {
    const h = toLiveHistory(
      [
        { role: "user", text: "old" },
        { role: "assistant", text: "middle" },
        { role: "user", text: "latest" },
      ],
      2,
    );
    expect(h).toHaveLength(2);
    expect(h[0].role).toBe("assistant");
    expect(h[1].role).toBe("user");
    expect(h[1].content[0]).toEqual({ type: "input_text", text: "latest" });
  });

  it("merges consecutive transcript fragments into delegation prompt and context", () => {
    const out = delegationPrompt([
      { speaker: "user", text: "Check ", startMs: 0, endMs: 100 },
      { speaker: "user", text: "the logs", startMs: 100, endMs: 200 },
      { speaker: "assistant", text: "Sure, checking.", startMs: 200, endMs: 300 },
      { speaker: "user", text: "Only errors", startMs: 300, endMs: 400 },
    ]);
    expect(out.prompt).toBe("Only errors");
    expect(out.context).toContain("User: Check the logs");
    expect(out.context).toContain("Voice assistant: Sure, checking.");
    expect(out.context).toContain("User: Only errors");
  });
});

describe("voice call first-use consent memory & live lip-sync", () => {
  it("remembers voice call consent independently per bot and mode", () => {
    const store = memory();
    const chained = callConsentScope("kami", "chained");
    expect(voiceAllowed("call", chained, store)).toBe(false);
    allowVoice("call", chained, store);
    expect(voiceAllowed("call", chained, store)).toBe(true);
    expect(voiceAllowed("mic", chained, store)).toBe(false);
    expect(voiceAllowed("call", callConsentScope("kami", "gpt-live"), store)).toBe(false);
    expect(voiceAllowed("call", callConsentScope("other", "chained"), store)).toBe(false);
  });

  it("computes closed mouth on silence and open mouth on loud speech samples", () => {
    expect(mouthFromSamples(new Float32Array(256))).toEqual({ aa: 0, ih: 0, oh: 0 });
    const loud = new Float32Array(256);
    for (let i = 0; i < loud.length; i += 1) loud[i] = Math.sin(i * 0.15) * 0.4;
    const m = mouthFromSamples(loud);
    expect(m.aa + m.ih + m.oh).toBeGreaterThan(0.2);
  });
});

describe("TTS stream isolation and cancellation", () => {
  const fake = () => {
    let receive = (_event: BridgeEvent) => {};
    let start!: (result: { stream_id: string }) => void;
    const opening = new Promise<{ stream_id: string }>((r) => { start = r; });
    const unsubscribe = vi.fn();
    return {
      start,
      receive: (event: BridgeEvent) => receive(event),
      unsubscribe,
      bridge: {
        voiceTtsStart: () => opening,
        voiceTtsFeed: vi.fn(async () => ({})),
        voiceTtsFinish: vi.fn(async () => ({})),
        voiceTtsStop: vi.fn(async () => ({})),
        onBridgeEvent: (fn: typeof receive) => {
          receive = fn;
          return unsubscribe;
        },
      },
    };
  };

  it("ignores another server's event even when its stream id matches", async () => {
    const f = fake();
    const opening = openTtsStream("extra:kami", f.bridge);
    f.receive({ event: "voice.tts.end", bot: "other:kami", stream_id: "same" });
    f.start({ stream_id: "same" });
    const session = await opening;
    expect(f.unsubscribe).not.toHaveBeenCalled();
    f.receive({ event: "voice.tts.end", bot: "extra:kami", stream_id: "same" });
    expect(await session?.done).toBe("fallback");
    expect(f.unsubscribe).toHaveBeenCalledOnce();
  });

  it("detaches immediately on abort and stops a relay whose id arrives later", async () => {
    const f = fake();
    const abort = new AbortController();
    const opening = openTtsStream("extra:kami", f.bridge, undefined, abort.signal);
    abort.abort();
    expect(f.unsubscribe).toHaveBeenCalledOnce();
    f.start({ stream_id: "late" });
    expect(await opening).toBeNull();
    expect(f.bridge.voiceTtsStop).toHaveBeenCalledWith("extra:kami", "late");
  });
});

describe("unsentReplyDelta streaming-to-final alignment", () => {
  it("appends cleanly on monotonic streaming without altering spacing", () => {
    expect(unsentReplyDelta("Hello ", "Hello world.")).toBe("world.");
    expect(unsentReplyDelta("", "First sentence.")).toBe("First sentence.");
    expect(unsentReplyDelta("Done.", "Done.")).toBe("");
  });

  it("avoids mid-word slicing when whitespace or markdown changes on final commit", () => {
    expect(unsentReplyDelta("\n\nHello world. ", "Hello world. The build passed.")).toBe("The build passed.");
    expect(unsentReplyDelta("Line one.\n\nLine two.", "Line one. Line two.")).toBe("");
    expect(unsentReplyDelta("Checking... **Done**!", "Done! All 3 tests passed.")).toBe("All 3 tests passed.");
    expect(unsentReplyDelta("Checking... **Done**!", "Done!")).toBe("");
  });

  it("speaks the full final reply when interim streaming text was completely replaced", () => {
    expect(unsentReplyDelta("Running tests...", "All 42 unit tests passed.")).toBe("All 42 unit tests passed.");
    expect(unsentReplyDelta("Checking the", "The build passed.")).toBe("The build passed.");
  });

  it("handles Korean and unspaced CJK markdown reformatting cleanly", () => {
    expect(unsentReplyDelta("네, 확인했어요.", "확인했어요. 배포가 완료됐습니다.")).toBe("배포가 완료됐습니다.");
    expect(unsentReplyDelta("**完了**しました", "完了しました。次の手順です。")).toBe("次の手順です。");
  });
});
