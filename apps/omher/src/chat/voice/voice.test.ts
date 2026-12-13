import { describe, expect, it } from "vitest";
import {
  allowVoice,
  canRecord,
  clock,
  insertTranscript,
  micFailure,
  osOf,
  pickMime,
  RECORD_MAX_BYTES,
  RECORD_MAX_MS,
  RECORD_TYPES,
  rms,
  serial,
  SLICE_HOLD_MS,
  SLICE_MAX_MS,
  SLICE_MIN_MS,
  SLICE_PLAIN_MS,
  SLICE_QUIET_MS,
  sliceDue,
  VOICE_OK_KEY,
  voiceAllowed,
  voiceDestination,
  voiceFailure,
} from "./voice";
import { readAloud, stopSpeech, voiceInfoOnce } from "./speech";
import type { VoiceInfo, VoiceSpeech } from "../../lib/protocol";

const memory = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m };
};

describe("live slices", () => {
  it("a slice ends at the first pause after the minimum, or at the maximum", () => {
    expect(sliceDue(SLICE_MIN_MS - 1, SLICE_QUIET_MS * 4)).toBe(false); // too short, however quiet
    expect(sliceDue(SLICE_MIN_MS, SLICE_QUIET_MS - 1)).toBe(false); // still speaking
    expect(sliceDue(SLICE_MIN_MS, SLICE_QUIET_MS)).toBe(true);
    expect(sliceDue(SLICE_MAX_MS - 1, 0)).toBe(false);
    expect(sliceDue(SLICE_MAX_MS, 0)).toBe(true); // no pause: cut anyway, so the draft keeps filling
  });
  it("a slice held past its length by a slow request ends at the first pause once that request is back", () => {
    const long = SLICE_MAX_MS * 2;
    expect(sliceDue(long, 0, 0)).toBe(false); // just back, still speaking: not cut mid-word
    expect(sliceDue(long, SLICE_QUIET_MS, 0)).toBe(true); // the first pause after
    expect(sliceDue(long, 0, SLICE_HOLD_MS)).toBe(true); // no pause for a while: cut anyway
    expect(sliceDue(SLICE_MAX_MS - 1, SLICE_QUIET_MS, 0)).toBe(true); // a slice within its length keeps its rule
    expect(sliceDue(SLICE_PLAIN_MS, null, 0)).toBe(true); // no level: by time, as before
  });
  it("without a sound level the slices are cut by time", () => {
    expect(sliceDue(SLICE_PLAIN_MS - 1, null)).toBe(false);
    expect(sliceDue(SLICE_PLAIN_MS, null)).toBe(true);
  });
  it("the level is the root mean square of the samples", () => {
    expect(rms([])).toBe(0);
    expect(rms([0, 0, 0])).toBe(0);
    expect(rms([0.5, -0.5, 0.5, -0.5])).toBeCloseTo(0.5);
  });
  it("one lane: a task starts only after the one before it ended, a failure included, in order", async () => {
    const run = serial();
    const log: string[] = [];
    let busy = 0;
    let most = 0;
    const task = (name: string, ms: number, fail = false) => () =>
      new Promise<string>((res, rej) => {
        busy += 1;
        most = Math.max(most, busy);
        log.push(`start ${name}`);
        setTimeout(() => {
          busy -= 1;
          log.push(`end ${name}`);
          if (fail) rej(new Error(name));
          else res(name);
        }, ms);
      });
    const a = run(task("a", 20));
    const b = run(task("b", 5, true));
    const c = run(task("c", 1));
    expect(await a).toBe("a");
    await expect(b).rejects.toThrow("b");
    expect(await c).toBe("c");
    expect(most).toBe(1);
    expect(log).toEqual(["start a", "end a", "start b", "end b", "start c", "end c"]);
  });
});

describe("the recording type", () => {
  it("takes the first type the webview records, in Hermes Desktop's order", () => {
    expect(RECORD_TYPES).toEqual(["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus", "audio/ogg", "audio/wav"]);
    expect(pickMime(() => true)).toBe("audio/webm;codecs=opus");
    // WKWebView on macOS records AAC in MP4
    expect(pickMime((t) => t === "audio/mp4")).toBe("audio/mp4");
    expect(pickMime((t) => t.startsWith("audio/ogg"))).toBe("audio/ogg;codecs=opus");
    expect(pickMime(() => false)).toBe("");
    expect(
      pickMime(() => {
        throw new Error("no");
      }),
    ).toBe("");
  });

  it("can record only with both getUserMedia and MediaRecorder", () => {
    const nav = (gum: unknown) => ({ mediaDevices: gum ? { getUserMedia: gum } : undefined }) as unknown as Navigator;
    expect(canRecord({ navigator: nav(() => null), MediaRecorder: function MediaRecorder() {} })).toBe(true);
    expect(canRecord({ navigator: nav(undefined), MediaRecorder: function MediaRecorder() {} })).toBe(false);
    expect(canRecord({ navigator: nav(() => null) })).toBe(false);
    expect(canRecord({})).toBe(false);
  });

  it("stops at 3 minutes or 20 MB, under Hermes' 25 MB", () => {
    expect(RECORD_MAX_MS).toBe(180_000);
    expect(RECORD_MAX_BYTES).toBe(20 * 1024 * 1024);
    expect(RECORD_MAX_BYTES).toBeLessThan(25 * 1024 * 1024);
    expect(clock(0)).toBe("0:00");
    expect(clock(65_400)).toBe("1:05");
    expect(clock(RECORD_MAX_MS)).toBe("3:00");
  });
});

describe("a transcript in the draft", () => {
  it("goes in at the caret with a space where words would run together", () => {
    expect(insertTranscript("", 0, 0, " hello there ")).toEqual({ insert: "hello there", text: "hello there", caret: 11 });
    expect(insertTranscript("Please", 6, 6, "check the logs")).toEqual({ insert: " check the logs", text: "Please check the logs", caret: 21 });
    expect(insertTranscript("Please  now", 7, 7, "check").text).toBe("Please check now");
    expect(insertTranscript("Please now", 6, 6, "check")).toEqual({ insert: " check", text: "Please check now", caret: 12 });
    expect(insertTranscript("startend", 5, 5, "middle").text).toBe("start middle end");
    // over a selection, which it replaces
    expect(insertTranscript("say THIS please", 4, 8, "that").text).toBe("say that please");
    // no space before closing punctuation, none beside a line break
    expect(insertTranscript("Done", 4, 4, ".").text).toBe("Done.");
    expect(insertTranscript("one\n", 4, 4, "two").text).toBe("one\ntwo");
    expect(insertTranscript("hi", 0, 0, "Oh").text).toBe("Oh hi");
  });

  it("puts no space between Japanese or Chinese characters, and a space in Korean", () => {
    expect(insertTranscript("今日は", 3, 3, "晴れです").text).toBe("今日は晴れです");
    expect(insertTranscript("我想", 2, 2, "问一下").text).toBe("我想问一下");
    expect(insertTranscript("안녕하세요", 5, 5, "반가워요").text).toBe("안녕하세요 반가워요");
  });

  it("keeps a caret outside the text inside it", () => {
    expect(insertTranscript("abc", 99, 99, "d").text).toBe("abc d");
    expect(insertTranscript("abc", -3, -3, "z").text).toBe("z abc");
  });
});

describe("the first-use notice", () => {
  const local = { mode: "local" } as const;
  const primary = { mode: "remote", host: "me@primary", label: "Primary", port: null } as const;
  const bot = { name: "kami" };
  const extra = { name: "p:kami", host: { kind: "ssh" as const, peer: "p", host: "me@extra", label: "Extra" } };

  it("keeps local, primary, and additional SSH consent separate, including primary ports", () => {
    const store = memory();
    const first = voiceDestination(bot, primary);
    allowVoice("mic", first.scope, store);
    expect(first.serverName).toBe("Primary");
    expect(voiceAllowed("mic", voiceDestination(bot, { ...primary, label: "Renamed" }).scope, store)).toBe(true);
    for (const other of [
      voiceDestination(bot, local),
      voiceDestination(bot, { ...primary, host: "me@other" }),
      voiceDestination(bot, { ...primary, port: 2222 }),
      voiceDestination({ name: "other" }, primary),
      voiceDestination(extra, primary),
    ]) {
      expect(voiceAllowed("mic", other.scope, store)).toBe(false);
    }
  });

  it("identifies the bot's own server and permits only direct remote connections for SSH bots", () => {
    expect(voiceDestination(extra, local).off).toBe("voice.offPeer");
    expect(voiceDestination(extra, primary)).toMatchObject({ serverName: "Extra", off: null });
    expect(voiceDestination(bot, primary)).toMatchObject({ serverName: "Primary", off: null });
    expect(voiceDestination(bot, { ...primary, port: undefined }).off).toBe("voice.checkingServer");
  });

  it("is remembered per bot and per use on this computer", () => {
    const store = memory();
    expect(voiceAllowed("mic", "kami", store)).toBe(false);
    allowVoice("mic", "kami", store);
    expect(voiceAllowed("mic", "kami", store)).toBe(true);
    expect(voiceAllowed("read", "kami", store)).toBe(false);
    expect(voiceAllowed("mic", "friren", store)).toBe(false);
    allowVoice("mic", "kami", store);
    expect(JSON.parse(store.m.get(VOICE_OK_KEY)!)).toEqual({ mic: ["kami"], read: [], call: [] });
  });

  it("reads a broken entry as nothing allowed, and a storage that refuses keeps nothing", () => {
    const store = memory();
    store.m.set(VOICE_OK_KEY, "{not json");
    expect(voiceAllowed("read", "kami", store)).toBe(false);
    store.m.set(VOICE_OK_KEY, JSON.stringify({ read: "kami", mic: [3, "kami"] }));
    expect(voiceAllowed("read", "kami", store)).toBe(false);
    expect(voiceAllowed("mic", "kami", store)).toBe(true);
    const refusing = { getItem: () => null, setItem: () => { throw new Error("quota"); } };
    expect(() => allowVoice("read", "kami", refusing)).not.toThrow();
    expect(voiceAllowed("read", "kami", null)).toBe(false);
  });
});

describe("what a failure says", () => {
  it("puts the bridge's code under its own headline and keeps Hermes' words", () => {
    expect(voiceFailure({ code: "voice_no_provider", message: "No STT provider available. Install faster-whisper" })).toEqual({
      head: "voice.errNoProvider",
      said: "No STT provider available. Install faster-whisper",
    });
    expect(voiceFailure({ code: "voice_disabled", message: "x" }).head).toBe("voice.errDisabled");
    expect(voiceFailure({ code: "voice_not_ready", message: "x" }).head).toBe("voice.errNotReady");
    expect(voiceFailure({ code: "voice_unsupported", message: "x" }).head).toBe("voice.errUnsupported");
    expect(voiceFailure({ code: "voice_too_large", message: "x" }).head).toBe("voice.errTooLarge");
    expect(voiceFailure({ code: "voice_https", message: "x" }).head).toBe("voice.errHttps");
    expect(voiceFailure({ code: "voice_timeout", message: "x" }).head).toBe("voice.errTimeout");
    expect(voiceFailure({ code: "remote_only", message: "x" }).head).toBe("voice.offRemote");
    expect(voiceFailure({ code: "something_new", message: "x" }).head).toBe("voice.errFailed");
    expect(voiceFailure("boom")).toEqual({ head: "voice.errFailed", said: "" });
  });

  it("says where to allow the microphone on each system", () => {
    const denied = { name: "NotAllowedError" };
    expect(micFailure(denied, "mac")).toEqual({ head: "voice.micDenied", hint: "voice.micAllowMac" });
    expect(micFailure(denied, "windows")).toEqual({ head: "voice.micDenied", hint: "voice.micAllowWindows" });
    expect(micFailure(denied, "linux")).toEqual({ head: "voice.micDenied", hint: "voice.micAllowLinux" });
    expect(micFailure({ name: "NotFoundError" }, "mac").head).toBe("voice.micNone");
    expect(micFailure({ name: "NotReadableError" }, "mac").head).toBe("voice.micBusy");
    expect(micFailure({ name: "NotSupportedError" }, "mac").head).toBe("voice.noApi");
    expect(micFailure(new Error("x"), "mac").head).toBe("voice.micFailed");
    expect(osOf("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15")).toBe("mac");
    expect(osOf("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/131.0")).toBe("windows");
    expect(osOf("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15")).toBe("linux");
  });

  it("tells Android, iPhone and iPad (desktop-class user agent included) apart from the desktops", () => {
    const denied = { name: "NotAllowedError" };
    expect(micFailure(denied, "android")).toEqual({ head: "voice.micDenied", hint: "voice.micAllowAndroid" });
    expect(micFailure(denied, "ios")).toEqual({ head: "voice.micDenied", hint: "voice.micAllowIos" });
    expect(micFailure({ name: "SecurityError" }, "ios").hint).toBe("voice.micAllowIos");
    const android = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0 Mobile Safari/537.36; wv";
    const iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
    const ipad = "Mozilla/5.0 (iPad; CPU OS 17_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
    const desktopClass = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)";
    expect(osOf(android, 5)).toBe("android");
    expect(osOf(iphone, 5)).toBe("ios");
    expect(osOf(ipad, 5)).toBe("ios");
    // iPadOS WKWebView and Safari send a Mac user agent; only the touch screen tells it from a Mac.
    expect(osOf(desktopClass, 5)).toBe("ios");
    expect(osOf(desktopClass, 0)).toBe("mac");
    expect(osOf(desktopClass, 1)).toBe("mac");
    expect(osOf("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/131.0", 10)).toBe("windows");
    expect(osOf("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15", 10)).toBe("linux");
  });
});

describe("voice.info", () => {
  it("keeps provider configuration separate for the same bot on different servers", async () => {
    const first = { supported: true, stt: { provider: "first" } } as VoiceInfo;
    const second = { supported: true, stt: { provider: "second" } } as VoiceInfo;
    expect(await voiceInfoOnce("kami", async () => first, "ssh-one:kami")).toBe(first);
    expect(await voiceInfoOnce("kami", async () => second, "ssh-two:kami")).toBe(second);
  });

  it("is asked once per bot, and again after a failed ask", async () => {
    const info = { supported: true } as VoiceInfo;
    let asked = 0;
    const ask = async () => {
      asked += 1;
      if (asked === 1) throw { code: "disconnected" };
      return info;
    };
    await expect(voiceInfoOnce("solo", ask)).rejects.toEqual({ code: "disconnected" });
    await Promise.resolve();
    expect(await voiceInfoOnce("solo", ask)).toBe(info);
    expect(await voiceInfoOnce("solo", ask)).toBe(info);
    expect(asked).toBe(2);
  });
});

describe("reading aloud", () => {
  it("asks for each part in order and stops fetching when stopped", async () => {
    const asked: number[] = [];
    const speak = (_text: string, part: number): Promise<VoiceSpeech> => {
      asked.push(part);
      // empty parts: nothing to play, so no audio element is needed here
      return Promise.resolve({ part, parts: 3, cut: false, text_max: 20000, empty: true });
    };
    const run = readAloud("text", speak, () => {});
    await run.done;
    expect(asked).toEqual([0, 1, 2]);

    asked.length = 0;
    let release: () => void = () => {};
    const slow = (_text: string, part: number): Promise<VoiceSpeech> => {
      asked.push(part);
      return new Promise((res) => (release = () => res({ part, parts: 5, cut: false, text_max: 20000, empty: true })));
    };
    const second = readAloud("text", slow, () => {});
    stopSpeech();
    release();
    await second.done;
    expect(asked).toEqual([0]);
  });

  it("a second read aloud stops the first", async () => {
    const asked: string[] = [];
    let release: () => void = () => {};
    const first = readAloud("one", (text, part) => {
      asked.push(`${text}:${part}`);
      return new Promise((res) => (release = () => res({ part, parts: 4, cut: false, text_max: 20000, empty: true })));
    }, () => {});
    const second = readAloud("two", (text, part) => {
      asked.push(`${text}:${part}`);
      return Promise.resolve({ part, parts: 1, cut: false, text_max: 20000, empty: true });
    }, () => {});
    release();
    await Promise.all([first.done, second.done]);
    expect(asked).toEqual(["one:0", "two:0"]);
  });

  it("passes the bridge's refusal on", async () => {
    const run = readAloud("x", () => Promise.reject({ code: "voice_no_provider", message: "No TTS provider available." }), () => {});
    await expect(run.done).rejects.toEqual({ code: "voice_no_provider", message: "No TTS provider available." });
  });
});
