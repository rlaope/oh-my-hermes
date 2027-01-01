// Realtime voice call (BOUNDARY rule 99): first-use mode selection card (Chained vs GPT-Live),
// missing OpenAI key setup hint + one-click Chained fallback, live call strip mute/end lifecycle,
// keyboard accessibility, Web Audio failure reporting, barge-in race safety, and streaming STT error fallback.
import { expect, test, type Page } from "@playwright/test";
import { openKami } from "./chat-actions";
import { mockReply, mockPort, mockResetHook } from "./bridge-client";

const MOCK = mockPort();
const mock = mockReply(MOCK, "x1", "checked-result");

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

test.beforeEach(mockResetHook(mock));

for (const theme of ["dark", "light"] as const) {
  test(`live picker uses Core choices without opening a call (${theme})`, async ({ page }) => {
    await installVoiceStubs(page);
    await page.addInitScript((value) => localStorage.setItem("omher.theme", value), theme);
    await mock("mock.voice", { info: { catalogs, liveAvailable: true, picker: {
      auth: "subscription", route: "subscription", ready: ["subscription", "api_key"],
      modes: ["subscription", "api_key"], voices: ["sol", "hanul"], models: [],
    } } });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    await page.getByTestId("voice-mode-live").click();
    await expect(page.getByTestId("live-model")).toHaveCount(0);
    await page.getByTestId("live-voice").selectOption("hanul", { timeout: 4000 });
    await expect(page.getByTestId("live-voice")).toHaveValue("hanul");
    await page.getByTestId("live-auth").selectOption("api_key");
    await expect(page.getByTestId("live-voice").locator("option[value=hanul]")).toHaveCount(0);
    await page.getByTestId("live-model").selectOption("next");
    await expect(page.getByTestId("live-model")).toHaveValue("next");
    expect((await calls("voice.set_mode")).map(c => c.params.setting)).toEqual([
      { field: "voice", value: "hanul", route: "subscription" },
      { field: "auth", value: "api_key", route: "subscription" },
      { field: "model", value: "next", route: "api_key" },
    ]);
    expect(await calls("voice.live_session")).toHaveLength(0);
  });
}

const catalogs = {
  subscription: { voices: ["sol", "hanul"], models: [] },
  api_key: { voices: ["cedar"], models: ["next"] },
};

const pickerInfo = {
  catalogs,
  mode: "gpt-live", liveAvailable: true, voice: "sol", model: "fixed",
  picker: { auth: "subscription", route: "subscription", ready: ["subscription", "api_key"],
    modes: ["subscription", "api_key"], voices: ["sol", "hanul"], models: [] },
};

test("ambiguous live settings suggest repair instead of sign-in", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: { ...pickerInfo, liveAvailable: false, voice: "custom…" } });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("live-voice")).toBeEnabled();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  const setup = page.getByTestId("voice-live-setup");
  await expect(setup).toContainText("Choose a voice or model");
  await expect(setup).not.toContainText("OPENAI_API_KEY");
});

for (const field of ["auth", "voice"] as const) {
  test(`pending ${field} save survives dismissal and blocks quick start`, async ({ page }) => {
    await installVoiceStubs(page);
    await page.addInitScript(() => localStorage.setItem("omher.voice.ok", JSON.stringify({ call: ["kami"] })));
    await mock("mock.voice", { info: pickerInfo });
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    const seen: string[] = [];
    await page.routeWebSocket(url => url.port === String(MOCK), ws => {
      const server = ws.connectToServer();
      ws.onMessage(async raw => {
        const { op, setting } = JSON.parse(String(raw));
        if (op === "voice.live_status" || setting) seen.push(op);
        if (setting) await gate;
        server.send(raw);
      });
    });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    await page.getByTestId(`live-${field}`).selectOption(field === "auth" ? "api_key" : "hanul");
    await expect.poll(() => seen.at(-1)).toBe("voice.set_mode");
    if (field === "auth") await page.getByTestId("voice-call-cancel").click();
    else await page.getByTestId("voice-call-cancel").press("Escape");
    await page.getByTestId("voice-call").click();
    await expect(page.getByTestId("voice-call-start")).toBeDisabled();
    expect(seen.at(-1)).toBe("voice.set_mode");
    release();
    await expect.poll(() => seen.at(-1)).toBe("voice.live_status");
    if (field === "auth") {
      await expect(page.getByTestId("live-auth")).toHaveValue("api_key");
      await expect(page.getByTestId("voice-call-start")).toBeDisabled();
      await page.getByTestId("live-voice").selectOption("cedar");
    }
    await expect(page.getByTestId("live-voice")).toHaveValue(field === "auth" ? "cedar" : "hanul");
    await expect(page.getByTestId("voice-call-start")).toBeEnabled();
    expect(await calls("voice.live_session")).toHaveLength(0);
  });
}

test("saved Auto with prior consent cannot start even on an older picker", async ({ page }) => {
  await installVoiceStubs(page);
  await page.addInitScript(() => localStorage.setItem("omher.voice.ok", JSON.stringify({ call: ["kami"] })));
  await mock("mock.voice", { info: { ...pickerInfo, picker: { ...pickerInfo.picker,
    auth: "auto", modes: ["auto", "subscription", "api_key", "nous"] } } });
  await page.goto("/");
  await page.getByTestId("voice-call").click();
  const auth = page.getByTestId("live-auth");
  await expect(auth).toBeVisible();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  await expect(auth.locator("option:enabled")).toHaveText([/ChatGPT/, /OpenAI API/]);
  await expect(auth.locator("option:checked")).toBeDisabled();
  expect(await calls("voice.set_mode")).toHaveLength(0);
  expect(await calls("voice.live_session")).toHaveLength(0);
  expect(await page.evaluate(() => (window as any).__voiceCallStub.liveTracks)).toBe(0);
  await auth.selectOption("subscription");
  await expect(auth).toHaveValue("subscription");
  await expect(page.getByTestId("voice-call-start")).toBeEnabled();
  expect((await calls("voice.set_mode")).map(c => c.params.setting)).toEqual([
    { field: "auth", value: "subscription", route: "subscription" },
  ]);
  expect(await calls("voice.live_session")).toHaveLength(0);
});

for (const [lang, needed, ready] of [
  ["en", "Setup needed", "Ready"], ["ko", "설정 필요", "준비됨"],
  ["ja", "設定が必要", "準備完了"], ["zh", "需要设置", "就绪"],
]) {
  test(`picker setup ignores unsupported advice and requires an explicit credential (${lang})`, async ({ page }) => {
    await installVoiceStubs(page);
    await page.addInitScript(value => localStorage.setItem("omher.lang", value), lang);
    const empty = { ...pickerInfo.picker, auth: "auto", choose_auth: true, route: null, ready: [], voices: [] };
    await mock("mock.voice", { info: { ...pickerInfo, picker: empty, voice: "", liveAvailable: false,
      reason: "Sign in to Nous to use voice" } });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    const badge = page.getByTestId("voice-mode-live").locator(".voice-mode-tag");
    const setup = page.getByTestId("voice-live-setup");
    const start = page.getByTestId("voice-call-start");
    const auth = page.getByTestId("live-auth");
    await expect(badge).toHaveText(needed);
    await expect(start).toBeDisabled();
    await expect(setup).toContainText("OPENAI_API_KEY");
    expect(await setup.innerText()).not.toContain("Nous");
    await mock("mock.voice", { info: { liveAvailable: true, picker: { ...empty, ready: ["nous"], route: "nous" } } });
    await page.getByTestId("voice-recheck").click();
    await expect(auth).toBeEnabled();
    await expect(setup).toHaveCount(0);
    await expect(badge).toHaveText(needed);
    await expect(start).toBeDisabled();
    expect(await calls("voice.set_mode")).toHaveLength(0);
    await auth.selectOption("api_key");
    await expect(auth).toHaveValue("api_key");
    await expect(start).toBeDisabled();
    await expect(setup).toBeVisible();
    await mock("mock.voice", { info: { liveAvailable: true, picker: { ...empty, auth: "api_key",
      choose_auth: false, ready: ["api_key"], route: "api_key", voices: ["cedar"] } } });
    await page.getByTestId("voice-recheck").click();
    await expect(badge).toHaveText(ready);
    await expect(start).toBeEnabled();
    await expect(setup).toHaveCount(0);
    expect(await calls("voice.live_session")).toHaveLength(0);
  });
}

test("picker focus survives keyboard save and Escape restores the call button", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: pickerInfo });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("voice-mode-live")).toBeFocused();
  await page.keyboard.press("Tab");
  const auth = page.getByTestId("live-auth");
  await expect(auth).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(auth).toHaveValue("api_key");
  await expect(auth).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("voice-call")).toBeFocused();
});

test("stale billing preference cannot launch twice or open the mic", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: pickerInfo });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  const start = page.getByTestId("voice-call-start");
  await expect(start).toBeEnabled();
  const before = (await calls("voice.live_status")).length;
  await mock("mock.voice", { info: { picker: { ...pickerInfo.picker, auth: "auto" } } });
  await start.focus();
  await start.evaluate(el => { el.click(); el.click(); });
  await expect(page.getByTestId("live-auth")).toHaveValue("auto");
  await expect(page.getByTestId("voice-mode-live")).toBeFocused();
  expect(await calls("voice.live_status")).toHaveLength(before + 1);
  expect(await calls("voice.live_session")).toHaveLength(0);
  expect(await page.evaluate(() => (window as any).__voiceCallStub.liveTracks)).toBe(0);
});

test("unreleased billing routes and uncertain writes require review", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: { ...pickerInfo, picker: { ...pickerInfo.picker,
    choose_auth: true, auth: "nous", route: "nous", modes: ["subscription", "api_key"] } } });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  await expect(page.getByTestId("voice-mode-live").locator(".voice-mode-tag")).toHaveText("Setup needed");
  await mock("mock.voice", { next: { op: "set_mode", code: "voice_failed", message: "readback failed" } });
  await page.getByTestId("live-auth").selectOption("api_key");
  await expect(page.getByTestId("voice-call-card").getByRole("alert")).toBeVisible();
  await page.getByTestId("voice-call-cancel").click();
  await mock("mock.voice", { info: pickerInfo });
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("live-auth")).toHaveValue("subscription");
  await expect(page.getByTestId("voice-call-start")).toBeEnabled();
});

test("subscription rejects an API ID even if an older picker omits choose_voice", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: pickerInfo });
  await page.routeWebSocket(url => url.port === String(MOCK), ws => {
    const server = ws.connectToServer();
    server.onMessage(raw => {
      const reply = JSON.parse(String(raw));
      if (reply.result?.picker) reply.result.voice = "voice_private_demo";
      ws.send(JSON.stringify(reply));
    });
  });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("live-auth")).toHaveValue("subscription");
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  await expect(page.getByTestId("voice-mode-live").locator(".voice-mode-tag")).toHaveText("Setup needed");
  await expect(page.getByTestId("live-voice")).not.toContainText("voice_private_demo");
});

test("retry after failed save keeps Escape in the dialog", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: pickerInfo, next: { op: "set_mode", code: "voice_failed", message: "uncertain" } });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await page.getByTestId("live-voice").selectOption("hanul");
  await page.getByTestId("voice-call-card").getByRole("alert").getByRole("button").press("Enter");
  await expect(page.getByTestId("voice-call-start")).toBeEnabled();
  await expect(page.getByTestId("voice-mode-live")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("voice-call")).toBeFocused();
});

test("narrow picker wraps the controls without clipping Start", async ({ page }) => {
  await installVoiceStubs(page);
  await page.setViewportSize({ width: 480, height: 640 });
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  await mock("mock.voice", { info: { ...pickerInfo, model: "future-" + "x".repeat(73), voice: "marin",
    picker: { ...pickerInfo.picker, auth: "api_key", route: "api_key", voices: ["marin"], models: ["next"] } } });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  const start = page.getByTestId("voice-call-start");
  await start.focus();
  expect(await page.getByTestId("voice-call-card").evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  expect(await start.evaluate(el => el.scrollHeight <= el.clientHeight)).toBe(true);
});

test("changing mode cancels pending live admission and preserves keyboard focus", async ({ page }) => {
  await installVoiceStubs(page);
  await mock("mock.voice", { info: pickerInfo });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  const start = page.getByTestId("voice-call-start");
  await expect(start).toBeEnabled();
  await mock("mock.voice", { ms: 850 });
  await start.press("Enter");
  await expect(start).toBeDisabled();
  const chained = page.getByTestId("voice-mode-chained");
  await chained.click();
  await expect(chained).toHaveAttribute("aria-checked", "true");
  await expect(start).toBeEnabled();
  await expect(chained).toBeFocused();
  // A subsequent request is answered after the first check has settled.
  await page.getByTestId("voice-mode-live").click();
  await page.getByTestId("live-voice").selectOption("hanul");
  await page.getByTestId("voice-call-cancel").focus();
  await expect(page.getByTestId("live-voice")).toHaveValue("hanul");
  await expect(page.getByTestId("voice-call-cancel")).toBeFocused();
  expect(await calls("voice.live_session")).toHaveLength(0);
  expect(await page.evaluate(() => (window as any).__voiceCallStub.liveTracks)).toBe(0);
});

test("first voice call press shows Chained vs GPT-Live mode selection card with keyboard navigation, setup hint, Chained fallback, and solid matte badge", async ({ page }) => {
  await installVoiceStubs(page);

  await openKami(page);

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
  for (const id of ["voice-call", "voice-mode-live", "voice-fallback-chained"]) await page.getByTestId(id).click();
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

  await openKami(page);

  for (const id of ["voice-call", "voice-call-start"]) await page.getByTestId(id).click();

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

  await openKami(page);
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

  await openKami(page);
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
