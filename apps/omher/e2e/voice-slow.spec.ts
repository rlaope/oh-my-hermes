// Live voice when Hermes transcribes slower than the person speaks (a busy gateway): the page clock runs 15 s of
// recording in no time while each transcription takes STT_MS of real time, so slices fall due far faster than the
// answers come. No backlog may build: while a slice is with Hermes the next one keeps recording instead of being cut,
// so at most one request is on its way and one slice records; the draft fills before the stop, and the stop waits for
// what is on its way plus one transcription, never for a queue. The recording API is faked in the page (no device).
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
/** One simulated transcription, real time. */
const STT_MS = 2200;
/** The slice length without a sound level (voice.ts SLICE_PLAIN_MS). */
const SLICE_MS = 5000;
/** Room for the page, the bridge frame and the fake recorder's own delay. */
const SLACK_MS = 800;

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

const requests = async (): Promise<number> =>
  ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => c.op === "voice.transcribe").length;
const pageNow = (page: Page) => page.evaluate(() => Date.now());

/** A recording in this window with no sound level (so slices are cut by time), already allowed for Kami. */
async function start(page: Page) {
  await page.clock.install();
  await page.addInitScript(() => {
    localStorage.setItem("omher.voice.ok", JSON.stringify({ mic: ["kami"], read: [] }));
    Object.defineProperty(window, "AudioContext", { value: undefined, configurable: true });
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) },
    });
    class Recorder {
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
        setTimeout(() => {
          this.ondataavailable?.({ data: new Blob(["slice"], { type: this.mimeType }) });
          this.onstop?.();
        }, 10);
      }
    }
    Object.defineProperty(window, "MediaRecorder", { value: Recorder, configurable: true });
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-recording")).toBeVisible();
  return pageNow(page);
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.voice", { ms: STT_MS, transcripts: ["one", "two", "three", "four", "five"] });
});

test("slow transcription: the draft fills while it records and a stop waits about one transcription", async ({ page }) => {
  const box = page.getByTestId("composer");
  const t0 = await start(page);
  // 15 s of speech in no time: three slices fall due before the first answer is back, yet only the first goes out
  await page.clock.runFor(15_100);
  await expect.poll(requests).toBe(1);
  // its words are in the draft while it still records
  await expect(box).toHaveValue("one", { timeout: STT_MS + 3000 });
  await expect(page.getByTestId("mic-recording")).toBeVisible();
  // the slice held meanwhile goes as soon as that answer is back, alone
  await expect.poll(requests).toBe(2);
  // stop half way through that request
  await page.waitForTimeout(STT_MS / 2);
  const clip = (await pageNow(page)) - t0;
  const before = await requests();
  const t = Date.now();
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-transcribing")).toBeVisible();
  await expect(box).toHaveValue("one two three", { timeout: 4 * STT_MS });
  await expect(page.getByTestId("mic-done")).toBeVisible();
  const wait = Date.now() - t;
  const total = await requests();
  const most = (await mock("mock.voice")).busyMax;
  console.log(`stop_to_text_ms=${wait} requests_before_stop=${before} total_requests=${total} server_concurrency=${most} clip_ms=${clip} stt_ms=${STT_MS}`);
  expect(total).toBeLessThanOrEqual(Math.ceil(clip / SLICE_MS) + 1);
  expect(wait).toBeLessThanOrEqual(1.5 * STT_MS + SLACK_MS);
  expect(most).toBe(1);
});

test("slow transcription: a stop just after a slice went out waits for it and the last slice, not for a queue", async ({ page }) => {
  const box = page.getByTestId("composer");
  const t0 = await start(page);
  await page.clock.runFor(15_100);
  await expect.poll(requests).toBe(1);
  const clip = (await pageNow(page)) - t0;
  // the worst moment: a whole transcription still to go, and 10 s recorded behind it
  const t = Date.now();
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-transcribing")).toBeVisible();
  await expect(box).toHaveValue("one two", { timeout: 6 * STT_MS });
  await expect(page.getByTestId("mic-done")).toBeVisible();
  const wait = Date.now() - t;
  const total = await requests();
  const most = (await mock("mock.voice")).busyMax;
  console.log(`stop_to_text_ms=${wait} requests_before_stop=1 total_requests=${total} server_concurrency=${most} clip_ms=${clip} stt_ms=${STT_MS}`);
  expect(total).toBe(2);
  expect(wait).toBeLessThanOrEqual(2 * STT_MS + SLACK_MS);
  expect(most).toBe(1);
});
