import { expect, test } from "@playwright/test";

const port = Number(process.env.OMHER_MOCK_PORT || 5308);
const catalogs = {
  api_key: { voices: ["cedar", "marin"], models: ["first", "second"] },
  subscription: { voices: ["sol"], models: [] },
};

for (const [field, value] of [["auth", "subscription"], ["voice", "marin"], ["model", "second"]]) {
  for (const timing of ["during", "after"]) test(`reopening ${timing} ${field} save requires review on stale status`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem("omher.voice.ok", JSON.stringify({ call: ["kami"] }));
      Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia: async () => {
        throw new Error("No microphone in picker tests");
      } } });
    });
    const ready = ["subscription", "api_key"];
    const info = { mode: "gpt-live", liveAvailable: true, catalogs, voice: "cedar", model: "first",
      picker: { auth: "api_key", route: "api_key", modes: ready, ready, ...catalogs.api_key } };
    const socket = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
    const result = await new Promise<boolean>((resolve, reject) => {
      socket.onopen = () => socket.send(JSON.stringify({ id: "setup", op: "mock.voice", info }));
      socket.onerror = () => reject(new Error("mock setup failed"));
      socket.onmessage = event => {
        const msg = JSON.parse(String(event.data));
        if (msg.id === "setup") resolve(msg.ok);
      };
    });
    socket.close();
    expect(result).toBe(true);
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    const seen: string[] = [];
    const reads: string[] = [];
    let previous: unknown;
    await page.routeWebSocket(url => url.port === String(port), ws => {
      const server = ws.connectToServer();
      ws.onMessage(async raw => {
        const { id, op, setting } = JSON.parse(String(raw));
        if (op === "voice.live_status") reads.push(id);
        if (op === "voice.live_status" || op === "voice.live_session" || setting) seen.push(op);
        if (setting) await gate;
        server.send(raw);
      });
      server.onMessage(raw => {
        const reply = JSON.parse(String(raw));
        if (reply.id && reply.id === reads[0]) previous = reply.result;
        if (reply.id && reply.id === reads[1]) reply.result = previous;
        ws.send(JSON.stringify(reply));
      });
    });
    await page.goto("/");
    await page.getByTestId("voice-call-mode").click();
    const start = page.getByTestId("voice-call-start");
    await expect(start).toBeEnabled();
    await page.getByTestId(`live-${field}`).selectOption(value);
    await expect.poll(() => seen.at(-1)).toBe("voice.set_mode");
    if (timing === "after") {
      release();
      await expect(page.getByTestId(`live-${field}`)).toHaveValue(value);
    }
    await page.getByTestId("voice-call-cancel").click();
    await page.getByTestId("voice-call").click();
    if (timing === "during") {
      await expect(start).toBeDisabled();
      expect(seen).toEqual(["voice.live_status", "voice.set_mode"]);
      release();
    }
    await expect(page.getByTestId("live-auth")).toBeEnabled();
    await expect(start).toBeDisabled();
    await page.getByTestId("voice-call-card").getByRole("alert").getByRole("button").click();
    await expect(page.getByTestId(`live-${field}`)).toHaveValue(value);
    if (field !== "auth") await expect(start).toBeEnabled();
    expect(seen).not.toContain("voice.live_session");
  });
}
