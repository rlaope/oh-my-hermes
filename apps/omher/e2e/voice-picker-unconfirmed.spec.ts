import { expect, test } from "@playwright/test";
import { mockPort, mockReply, mockResetHook } from "./bridge-client";

const mock = mockReply(mockPort(), "qa", "checked-result");
test.beforeEach(mockResetHook(mock));

type Call = { op: string; params: { setting?: unknown } };
const calls = async (op: string) => ((await mock("mock.calls")).calls as Call[]).filter(c => c.op === op);

for (const field of ["model", "voice"] as const) {
  test(`keyboard confirms the only ${field} even when its value matches the unconfirmed status`, async ({ page }) => {
    const info = { mode: "gpt-live", model: "gpt-live-1", voice: "cedar" };
    const picker = { auth: "api_key", route: "api_key", ready: ["api_key"], modes: ["api_key"],
      models: [info.model], voices: [info.voice] };
    const flag = `${field}_unconfirmed`;
    await mock("mock.voice", { info: { ...info, liveAvailable: false, picker: { ...picker, [flag]: true } } });
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "mediaDevices", { value: {
        getUserMedia: async () => { throw new Error("No microphone in picker tests"); },
      } });
    });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    const select = page.getByTestId(`live-${field}`);
    const other = field === "model" ? "voice" : "model";
    const start = page.getByTestId("voice-call-start");
    const summary = page.getByTestId("voice-call-card").getByRole("status");
    await expect(start).toBeDisabled();
    await expect(page.getByTestId(`live-${other}`)).toHaveValue(info[other]);
    await expect(select.locator("option:enabled")).toHaveCount(1);
    expect.soft(await select.inputValue()).toBe("");
    expect.soft(await select.locator("option:checked").textContent()).toBe(`Choose a ${field}`);
    if (field === "model") expect.soft(await summary.innerText()).not.toContain(info.model);
    expect(await calls("voice.set_mode")).toHaveLength(0);

    // The next write returns confirmed status. selectOption would synthesize a change even for the same value.
    await mock("mock.voice", { info: { ...info, liveAvailable: true, picker: { ...picker, [flag]: false } } });
    await select.focus();
    await page.keyboard.press("Alt+ArrowDown");
    await page.keyboard.press("End");
    await page.keyboard.press("Enter");
    await expect(start).toBeEnabled();
    await expect(select).toHaveValue(info[field]);
    await expect(summary).toContainText(info.model);
    expect((await calls("voice.set_mode")).map(c => c.params.setting)).toEqual([
      { field, value: info[field], route: "api_key" },
    ]);
    expect(await calls("voice.live_session")).toHaveLength(0);
  });
}
