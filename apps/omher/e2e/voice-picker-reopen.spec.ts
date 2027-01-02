import { expect, test } from "@playwright/test";
import { mockReply, mockPort, mockResetHook } from "./bridge-client";

const MOCK = mockPort();
const mock = mockReply(MOCK, "x1", "checked-result");

type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);
test.beforeEach(mockResetHook(mock));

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

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", { value: {
      getUserMedia: async () => { throw new Error("No microphone in picker tests"); },
    } });
  });
});

test.afterEach(async () => {
  expect(await calls("voice.live_session")).toHaveLength(0);
});

for (const outcome of ["success", "failure", "switch bot", "stay live"]) {
  test(`reopened picker keeps the current radio through pending save: ${outcome}`, async ({ page }) => {
    await mock("mock.voice", { info: pickerInfo });
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    let waiting = false;
    await page.routeWebSocket(url => url.port === String(MOCK), ws => {
      const server = ws.connectToServer();
      ws.onMessage(async raw => {
        if (JSON.parse(String(raw)).setting) {
          waiting = true;
          await gate;
        }
        server.send(raw);
      });
    });
    await page.goto("/");
    const open = page.getByTestId("voice-call-mode");
    const start = page.getByTestId("voice-call-start");
    const live = page.getByTestId("voice-mode-live");
    const chained = page.getByTestId("voice-mode-chained");
    await open.click();
    await page.getByTestId("live-voice").selectOption("hanul");
    await expect.poll(() => waiting).toBe(true);
    await page.getByTestId("voice-call-cancel").click();
    await open.click();
    await expect(start).toBeDisabled();
    await expect(live).toBeFocused();
    if (outcome !== "stay live") {
      await live.press("ArrowLeft");
      await expect(chained).toBeFocused();
      await expect(chained).toHaveAttribute("aria-checked", "true");
    }
    if (outcome === "failure") {
      await mock("mock.voice", { next: { op: "live_status", code: "voice_failed", message: "offline" } });
    }
    if (outcome === "switch bot") {
      await page.getByTestId("bot-friren").click();
      await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
      await expect(page.getByTestId("voice-call-card")).toHaveCount(0);
    }
    release();
    if (outcome === "switch bot") {
      await expect.poll(async () => (await calls("voice.set_mode")).length).toBe(1);
      await open.click();
      await expect(live).toBeFocused();
      await expect(live).toHaveAttribute("aria-checked", "true");
      expect(await calls("voice.live_status")).toHaveLength(2);
      return;
    }
    await expect(start).toBeEnabled();
    if (outcome !== "stay live") {
      await expect(chained).toHaveAttribute("aria-checked", "true");
      await expect(chained).toBeFocused();
      await chained.press("ArrowRight");
    }
    await expect(live).toBeFocused();
    await expect(live).toHaveAttribute("aria-checked", "true");
    if (outcome === "failure") {
      await expect(start).toBeDisabled();
      await page.getByTestId("voice-call-card").getByRole("alert").getByRole("button").click();
    }
    await expect(page.getByTestId("live-voice")).toHaveValue("hanul");
    await expect(start).toBeEnabled();
    expect(await calls("voice.set_mode")).toHaveLength(1);
  });
}

test("unavailable Live has one keyboard retry after a failed recheck", async ({ page }) => {
  await mock("mock.voice", { info: { ...pickerInfo, liveAvailable: false } });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  const card = page.getByTestId("voice-call-card");
  const retry = page.getByTestId("voice-recheck");
  const label = await retry.innerText();
  await mock("mock.voice", { next: { op: "live_status", code: "voice_failed", message: "offline" } });
  await retry.press("Enter");
  await expect(card.getByRole("alert")).toBeVisible();
  await expect(card.getByRole("button", { name: label, exact: true })).toHaveCount(1);
  await expect(page.getByTestId("voice-mode-live")).toBeFocused();
  await expect(page.getByTestId("voice-fallback-chained")).toBeVisible();
  await expect(page.getByTestId("voice-call-start")).toBeDisabled();
  await mock("mock.voice", { info: pickerInfo });
  await retry.press("Enter");
  await expect(page.getByTestId("voice-call-start")).toBeEnabled();
  await expect(page.getByTestId("voice-mode-live")).toBeFocused();
  await expect(card.getByRole("alert")).toHaveCount(0);
  expect(await calls("voice.live_status")).toHaveLength(3);
});
