// Realtime voice call (BOUNDARY rule 99): first-use mode selection card (Chained vs GPT-Live),
// missing OpenAI key setup hint + one-click Chained fallback, and live call strip mute/end lifecycle.
import { expect, test } from "@playwright/test";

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

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("first voice call press shows Chained vs GPT-Live mode selection card with key-needed setup hint and Chained fallback", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: async () => ({
          getTracks: () => [{ enabled: true, stop() {} }],
          getAudioTracks: () => [{ enabled: true, stop() {} }],
        }),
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
        this.state = "inactive";
        this.onstop?.();
      }
    }
    Object.defineProperty(window, "MediaRecorder", { value: FakeRecorder, configurable: true });
    Object.defineProperty(window, "AudioContext", { value: undefined, configurable: true });
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");

  // First press on Voice Call opens the mode selection card (never auto-starts)
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await expect(page.getByTestId("voice-mode-chained")).toHaveAttribute("aria-checked", "true");

  // Picking GPT-Live when OpenAI key is missing shows the setup guidance + Re-check + Chained fallback
  await page.getByTestId("voice-mode-live").click();
  await expect(page.getByTestId("voice-live-setup")).toBeVisible();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();

  // Clicking "Start with Chained instead" starts the live call strip cleanly
  await page.getByTestId("voice-fallback-chained").click();
  await expect(page.getByTestId("voice-call-card")).toBeHidden();
  await expect(page.getByTestId("voice-call-strip")).toBeVisible();
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-engine", "chained");

  // Mute and End controls work and restore idle state
  await page.getByTestId("voice-call-mute").click();
  await expect(page.getByTestId("voice-call-status")).toContainText(/Muted|음소거/);
  await page.getByTestId("voice-call-end").click();
  await expect(page.getByTestId("voice-call-strip")).toBeHidden();

  // Subsequent press remembers consent and starts directly; mode chevron still reopens selection card
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await page.getByTestId("voice-call-cancel").click();
  await expect(page.getByTestId("voice-call-card")).toBeHidden();
});
