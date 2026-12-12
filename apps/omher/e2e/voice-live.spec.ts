// Live voice slices with the browser's real MediaRecorder: every slice that goes to Hermes is a whole recording file of
// its own, which the browser itself can decode, and they go one at a time. A timeslice chunk after the first would have
// no container header and Hermes could not read it alone. No device is opened: getUserMedia answers with a tone made in
// the page (Web Audio), a second of sound and a second of silence in turn, so the pause detection cuts the slices.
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

test("each live slice from the real recorder is a whole file the browser decodes", async ({ page, browserName }) => {
  test.skip(browserName !== "chromium", "the fake microphone is Chromium's");
  test.setTimeout(45_000);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: async () => {
          const ctx = new AudioContext();
          const tone = ctx.createOscillator();
          const gain = ctx.createGain();
          tone.frequency.value = 220;
          tone.connect(gain);
          const out = ctx.createMediaStreamDestination();
          gain.connect(out);
          tone.start();
          // sound for 1.5 s, silence for 1 s, again and again
          for (let t = 0; t < 60; t += 2.5) {
            gain.gain.setValueAtTime(0.5, ctx.currentTime + t);
            gain.gain.setValueAtTime(0, ctx.currentTime + t + 1.5);
          }
          return out.stream;
        },
      },
    });
  });
  await mock("mock.voice", { ms: 300, transcripts: ["one", "two", "three", "four"] });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.evaluate(() => localStorage.setItem("omher.voice.ok", JSON.stringify({ mic: ["kami"], read: [] })));
  const box = page.getByTestId("composer");
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-recording")).toBeVisible();
  // the first slice ends by 8 s at the latest; its words arrive while it still records
  await expect(box).toHaveValue("one", { timeout: 12_000 });
  await expect(page.getByTestId("mic-recording")).toBeVisible();
  await page.waitForTimeout(1500);
  await page.getByTestId("mic").click();
  await expect(page.getByTestId("mic-done")).toBeVisible({ timeout: 10_000 });
  const sent = ((await mock("mock.calls")).calls as { op: string; params: Record<string, string> }[]).filter((c) => c.op === "voice.transcribe");
  expect(sent.length).toBeGreaterThanOrEqual(2);
  for (const c of sent) {
    const head = Buffer.from(c.params.data_base64, "base64").subarray(0, 4).toString("hex");
    expect(head, `slice of ${c.params.mime} starts with the EBML header`).toBe("1a45dfa3");
  }
  // and the browser decodes each one alone, with sound in it
  const decoded = await page.evaluate(async (all: string[]) => {
    const ctx = new AudioContext();
    const out: number[] = [];
    for (const b64 of all) {
      const bytes = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0));
      const buf = await ctx.decodeAudioData(bytes.buffer);
      out.push(buf.duration);
    }
    await ctx.close();
    return out;
  }, sent.map((c) => c.params.data_base64));
  for (const d of decoded) expect(d).toBeGreaterThan(0.3);
  expect((await mock("mock.voice")).busyMax).toBe(1);
  expect(await box.inputValue()).toMatch(/^one two( three)?( four)?$/);
});
