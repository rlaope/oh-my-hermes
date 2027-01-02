import { expect, test } from "@playwright/test";
import { mockPort, mockReply, mockResetHook } from "./bridge-client";

const mock = mockReply(mockPort(), "qa", "checked-result");
test.beforeEach(mockResetHook(mock));

const picker = { auth: "subscription", route: "subscription", ready: ["subscription"],
  modes: ["subscription"], voices: ["sol"], models: [] };
const info = { mode: "gpt-live", model: "fixed", voice: "sol", liveAvailable: true, picker };

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", { value: {
      getUserMedia: async () => { throw new Error("No microphone in picker tests"); },
    } });
  });
});

test("confirmed subscription model needs no selector or repair", async ({ page }) => {
  await mock("mock.voice", { info });
  await page.goto("/");
  await page.getByTestId("voice-call-mode").click();
  await expect(page.getByTestId("voice-call-start")).toBeEnabled();
  await expect(page.getByTestId("live-model")).toHaveCount(0);
  await expect(page.getByTestId("voice-live-setup")).toHaveCount(0);
  await expect(page.getByTestId("voice-call-card").getByRole("status")).toContainText(info.model);
});

for (const [lang, guidance] of [
  ["en", "Re-check or use Chained instead."],
  ["ko", "다시 확인하거나 Chained 모드를 이용하세요."],
  ["ja", "再確認するか、Chainedモードをご利用ください。"],
  ["zh", "请重新检查或改用 Chained 模式。"],
]) {
  test(`unconfirmed fixed model offers re-check or Chained without a model choice (${lang})`, async ({ page }) => {
    await page.addInitScript(language => localStorage.setItem("omher.lang", language), lang);
    await mock("mock.voice", { info: { ...info, liveAvailable: false, picker: { ...picker, model_unconfirmed: true } } });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    const setup = page.getByTestId("voice-live-setup");
    const start = page.getByTestId("voice-call-start");
    await expect(setup).toBeVisible();
    await expect(start).toBeDisabled();
    await expect(page.getByTestId("live-model")).toHaveCount(0);
    await expect(page.getByTestId("voice-fallback-chained")).toBeEnabled();
    await expect(setup).toContainText(guidance);
    await expect(setup).not.toContainText(/Choose a voice or model|다시 선택|選び直し|重新选择/);

    await mock("mock.voice", { info });
    await page.getByTestId("voice-recheck").click();
    await expect(start).toBeEnabled();
    await expect(setup).toHaveCount(0);
    const calls = (await mock("mock.calls")).calls as { op: string }[];
    expect(calls.map(c => c.op)).not.toContain("voice.set_mode");
    expect(calls.map(c => c.op)).not.toContain("voice.live_session");
  });
}
