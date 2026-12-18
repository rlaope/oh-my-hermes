// Realtime voice call (BOUNDARY rule 99): first-use mode selection card (Chained vs GPT-Live),
// missing OpenAI key setup hint + one-click Chained fallback, live call strip mute/end lifecycle,
// keyboard accessibility, Web Audio failure reporting, barge-in race safety, and streaming STT error fallback.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);

async function installVoiceStubs(page: Page, opts: { noAudioContext?: boolean; recordBytes?: boolean } = {}) {
  await page.addInitScript((o: { noAudioContext?: boolean; recordBytes?: boolean }) => {
    const w = window as unknown as Record<string, any>;
    const state = (w.__voiceCallStub = {
      liveTracks: 0,
      processors: [] as Array<{ onaudioprocess: ((ev: any) => void) | null }>,
      pushRms(rms: number, frames = 1) {
        const samples = new Float32Array(2048);
        samples.fill(rms);
        for (let i = 0; i < frames; i += 1) {
          for (const proc of state.processors) {
            proc.onaudioprocess?.({ inputBuffer: { getChannelData: () => samples } });
          }
        }
      },
    });
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: async () => {
          let stopped = false;
          state.liveTracks += 1;
          const track = {
            enabled: true,
            stop() {
              if (stopped) return;
              stopped = true;
              state.liveTracks -= 1;
            },
          };
          return {
            getTracks: () => [track],
            getAudioTracks: () => [track],
          };
        },
      },
    });
    class FakeRecorder {
      static isTypeSupported() {
        return true;
      }
      state = "inactive";
      mimeType = "audio/webm";
      ondataavailable: ((e: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      onerror: ((e: Event) => void) | null = null;
      start() {
        this.state = "recording";
      }
      stop() {
        if (this.state === "inactive") return;
        this.state = "inactive";
        if (o.recordBytes) {
          this.ondataavailable?.({ data: new Blob(["HDR|fake audio bytes"], { type: this.mimeType }) });
        }
        this.onstop?.();
      }
    }
    Object.defineProperty(window, "MediaRecorder", { value: FakeRecorder, configurable: true });
    if (o.noAudioContext) {
      Object.defineProperty(window, "AudioContext", { value: undefined, configurable: true });
    } else {
      class FakeAudioContext {
        sampleRate = 16000;
        destination = {};
        audioWorklet = null;
        createMediaStreamSource() {
          return { connect() {}, disconnect() {} };
        }
        createAnalyser() {
          return {
            fftSize: 1024,
            connect() {},
            getFloatTimeDomainData(buf: Float32Array) {
              buf.fill(0.01);
            },
          };
        }
        createScriptProcessor() {
          const proc = {
            onaudioprocess: null as ((ev: any) => void) | null,
            connect() {},
            disconnect() {
              const idx = state.processors.indexOf(proc);
              if (idx >= 0) state.processors.splice(idx, 1);
            },
          };
          state.processors.push(proc);
          return proc;
        }
        createOscillator() {
          return { connect() {}, start() {}, stop() {}, frequency: { value: 440 } };
        }
        createGain() {
          return { connect() {}, gain: { value: 0, setValueAtTime() {}, linearRampToValueAtTime() {} } };
        }
        resume() {
          return Promise.resolve();
        }
        close() {
          return Promise.resolve();
        }
      }
      Object.defineProperty(window, "AudioContext", { value: FakeAudioContext, configurable: true });
    }
  }, opts);
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("first voice call press shows Chained vs GPT-Live mode selection card with keyboard navigation, setup hint, Chained fallback, and solid matte badge", async ({ page }) => {
  await installVoiceStubs(page);

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");

  // First press on Voice Call opens the mode selection card (never auto-starts)
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await expect(page.getByTestId("voice-mode-chained")).toHaveAttribute("aria-checked", "true");

  // Keyboard ArrowRight switches radio to GPT-Live and shows the setup hint + disabled primary button
  await page.getByTestId("voice-mode-chained").focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("voice-mode-live")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("voice-live-setup")).toBeVisible();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  const disabledBg = await page.getByTestId("voice-call-start").evaluate((el) => getComputedStyle(el).backgroundImage);
  expect(disabledBg).toBe("none");

  // Escape dismisses the mode card and restores focus to the Voice Call button
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("voice-call-card")).toBeHidden();
  await expect(page.getByTestId("voice-call")).toBeFocused();

  // Reopen, pick GPT-Live, then use one-click Chained fallback
  await page.getByTestId("voice-call").click();
  await page.getByTestId("voice-mode-live").click();
  await page.getByTestId("voice-fallback-chained").click();
  await expect(page.getByTestId("voice-call-card")).toBeHidden();
  await expect(page.getByTestId("voice-call-strip")).toBeVisible();
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-engine", "chained");

  // Badge resolves to a real opaque matte token (never transparent undefined --active)
  const badgeBg = await page.locator(".voice-call-badge").evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(badgeBg).not.toBe("rgba(0, 0, 0, 0)");

  // Mute and End controls work, set accessible state, and restore idle state
  await page.getByTestId("voice-call-mute").click();
  await expect(page.getByTestId("voice-call-mute")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-muted", "true");
  await expect(page.getByTestId("voice-call-status")).toContainText(/Muted|음소거/);
  await page.getByTestId("voice-call-end").click();
  await expect(page.getByTestId("voice-call-strip")).toBeHidden();

  // Subsequent press remembers consent and starts directly; mode chevron still reopens selection card
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await page.getByTestId("voice-call-cancel").click();
  await expect(page.getByTestId("voice-call-card")).toBeHidden();
});

test("Chained call fails cleanly with an error instead of hanging in Listening when Web Audio is unavailable", async ({ page }) => {
  await installVoiceStubs(page, { noAudioContext: true });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");

  await page.getByTestId("voice-call").click();
  await page.getByTestId("voice-call-start").click();

  await expect(page.getByTestId("voice-call-error")).toBeVisible();
  await expect(page.getByTestId("voice-call-error")).toContainText(/Web Audio/);
  await expect(page.getByTestId("voice-call-strip")).toBeHidden();
  const liveTracks = await page.evaluate(() => (window as any).__voiceCallStub.liveTracks);
  expect(liveTracks).toBe(0);
});

test("Chained barge-in while openTtsStream is in flight does not replay an older assistant answer via fallback", async ({ page }) => {
  await installVoiceStubs(page, { recordBytes: true });
  await mock("mock.voice", {
    info: { ttsStream: true },
    transcript: "tell me the status",
    ms: 350,
  });
  await mock("mock.manual", { bot: "kami", on: true });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.evaluate(() => localStorage.setItem("omher.voice.ok", JSON.stringify({ mic: ["kami"], read: [], call: ["kami"] })));

  // Start Chained voice call directly (consent already saved)
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-status", "listening");

  // Push loud speech (>250ms) then silence (>1500ms) to submit a voice turn
  await page.evaluate(async () => {
    const stub = (window as any).__voiceCallStub;
    for (let i = 0; i < 6; i += 1) {
      stub.pushRms(0.08);
      await new Promise((r) => setTimeout(r, 70));
    }
    for (let i = 0; i < 24; i += 1) {
      stub.pushRms(0.001);
      await new Promise((r) => setTimeout(r, 80));
    }
  });

  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-status", "thinking", { timeout: 6000 });

  // Stream the first assistant delta so openTtsStream() starts (delayed 350ms by mock.voice ms)
  await mock("mock.emit", {
    events: [{ event: "delta", bot: "kami", text: "First sentence streaming now." }],
  });
  // Wait long enough for the 140ms poll timer to invoke openTtsStream(), plus BARGE_GRACE_MS (450ms)
  // Actually trigger barge-in right after voice.tts.start has been sent and before it resolves!
  await expect
    .poll(async () => (await calls("voice.tts.start")).length, { timeout: 3000 })
    .toBe(1);

  // Immediately barge in while openTtsStream is still in-flight
  await page.evaluate(async () => {
    const stub = (window as any).__voiceCallStub;
    // Ensure we are past BARGE_GRACE_MS and push sustained barge-in audio
    for (let i = 0; i < 12; i += 1) {
      stub.pushRms(0.12);
      await new Promise((r) => setTimeout(r, 70));
    }
  });

  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-status", "listening", { timeout: 3000 });

  // Wait past voiceMs (350ms) + fallback event so the late openTtsStream resolution runs
  await page.waitForTimeout(700);
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-status", "listening");
  expect((await calls("voice.speak")).length).toBe(0);

  await page.getByTestId("voice-call-end").click();
});

test("live streaming dictation falls back to voice.transcribe and releases lease when voice.stt.error arrives after Stop", async ({ page }) => {
  await installVoiceStubs(page, { recordBytes: true });
  await mock("mock.voice", {
    info: { stt: { enabled: true, provider: "deepgram", where: "online", streaming: true } },
    transcript: "recovered after live stt error",
    provider: "whisper",
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.evaluate(() => localStorage.setItem("omher.voice.ok", JSON.stringify({ mic: ["kami"], read: [] })));

  const box = page.getByTestId("composer");
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-recording")).toBeVisible();
  await expect
    .poll(async () => (await calls("voice.stt.start")).length, { timeout: 3000 })
    .toBe(1);

  // Wait until the browser has received `voice.stt.start`'s reply and armed `k.liveStt` (proven by a streamed chunk).
  await expect
    .poll(
      async () => {
        await page.evaluate(() => (window as any).__voiceCallStub.pushRms(0.05));
        return (await calls("voice.stt.chunk")).length;
      },
      { timeout: 3000 },
    )
    .toBeGreaterThanOrEqual(1);

  // Press Stop: voice.stt.stop resolves {} immediately, leaving dictation waiting for final/error
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-transcribing")).toBeVisible();
  await expect
    .poll(async () => (await calls("voice.stt.stop")).length, { timeout: 3000 })
    .toBe(1);

  // Server reports async live STT error -> must fall back to voice.transcribe with buffered recording
  await mock("mock.emit", {
    events: [{ event: "voice.stt.error", stream_id: "mock-stt-1", message: "upstream closed" }],
  });

  await expect(box).toHaveValue("recovered after live stt error", { timeout: 5000 });
  await expect(page.getByTestId("mic-done")).toBeVisible();
  expect((await calls("voice.transcribe")).length).toBe(1);
  const releases = (await calls("voice.lease")).filter((c) => c.params.kind === "stt" && c.params.active === false);
  expect(releases.length).toBeGreaterThanOrEqual(1);
});
