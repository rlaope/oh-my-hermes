// Real composer, chat store and ordered WebRTC channel, with a silent microphone
// and the mock bridge. A second peer answers the offer without a provider or ICE servers.
import { expect, test, type Page } from "@playwright/test";

const port = Number(process.env.OMHER_MOCK_PORT || 5308);
const bot = "kami";

async function mock(op: string, params: Record<string, unknown> = {}) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
  try {
    await new Promise<void>((resolve, reject) => {
      ws.onerror = () => reject(new Error(`mock bridge failed: ${op}`));
      ws.onopen = () => ws.send(JSON.stringify({ id: "voice", op, ...params }));
      ws.onmessage = ({ data }) => {
        const reply = JSON.parse(String(data));
        if (reply.id === "voice") reply.ok ? resolve() : reject(new Error(`mock rejected ${op}`));
      };
    });
  } finally {
    ws.close();
  }
}

type Frame = { type: string; channel?: string; [key: string]: unknown };
declare global {
  interface Window {
    livePeer: { peer: RTCPeerConnection; mic: MediaStreamTrack; channel?: RTCDataChannel; frames: Frame[] };
  }
}

async function connect(page: Page, bidi: boolean, picker = false) {
  await mock("mock.reset");
  await mock("mock.voice", { info: { mode: "gpt-live", liveAvailable: true,
    ...(picker ? { voice: "sol", model: "fixed", picker: { auth: "subscription", route: "subscription",
      ready: ["subscription"], modes: ["subscription"], voices: ["sol"], models: [] } } : {}) } });
  await mock("mock.manual", { bot, on: true });
  await page.clock.install();
  await page.addInitScript(() => {
    const audio = new AudioContext();
    const getUserMedia = async () => {
      window.livePeer?.peer.close();
      const { stream } = audio.createMediaStreamDestination();
      const peer = new RTCPeerConnection();
      const live: Window["livePeer"] = { peer, mic: stream.getAudioTracks()[0], frames: [] };
      window.livePeer = live;
      peer.ondatachannel = ({ channel }) => {
        live.channel = channel;
        channel.onmessage = ({ data }) => live.frames.push(JSON.parse(data));
      };
      return stream;
    };
    Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia } });
    window.addEventListener("pagehide", () => { window.livePeer?.peer.close(); void audio.close(); });
  });
  const sends: unknown[] = [];
  const admissions: unknown[] = [];
  const histories: unknown[][] = [];
  await page.routeWebSocket(url => url.port === String(port), ws => {
    const server = ws.connectToServer();
    ws.onMessage(async raw => {
      const request = JSON.parse(String(raw));
      if (request.op === "chat.send") sends.push(request);
      if (request.op !== "voice.live_session") return server.send(raw);
      admissions.push(request.expected);
      histories.push(request.history ?? []);
      const sdp = await page.evaluate(async (offer: string) => {
        const { peer } = window.livePeer;
        await peer.setRemoteDescription({ type: "offer", sdp: offer });
        await peer.setLocalDescription(await peer.createAnswer());
        if (peer.iceGatheringState !== "complete") {
          await new Promise<void>(resolve => {
            peer.onicegatheringstatechange = () => { if (peer.iceGatheringState === "complete") resolve(); };
          });
        }
        return peer.localDescription!.sdp;
      }, request.sdp);
      const result = { sdp, session_id: "local", protocol: bidi ? "frameless_bidi" : undefined };
      ws.send(JSON.stringify({ id: request.id, ok: true, result }));
    });
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("voice-call").click();
  if (picker) await page.getByTestId("voice-call-start").evaluate(el => { el.click(); el.click(); });
  else await page.getByTestId("voice-call-start").click();
  const strip = page.getByTestId("voice-call-strip");
  await expect(strip).toHaveAttribute("data-engine", "gpt-live");
  await expect(strip).toHaveAttribute("data-status", "listening");
  await page.waitForFunction(() => window.livePeer.channel?.readyState === "open");
  expect(await page.evaluate(() => window.livePeer.channel!.label)).toBe("oai-events");
  const send = (...events: Frame[]) => page.evaluate(frames => {
    for (const frame of frames) window.livePeer.channel!.send(JSON.stringify(frame));
  }, events);
  const words = (text: string) => bidi ? { type: "input_transcript.added", item: { text } }
    : { type: "session.input_transcript.delta", delta: text };
  const item = { type: "delegation", target: "client", id: "task-1" };
  const delegate = bidi ? { type: "delegation.created", item } : { type: "session.delegation.created", delegation: item };
  const speech = () => page.evaluate(() => window.livePeer.frames.filter(f =>
    f.type === "session.commentary.append" || f.channel === "speakable"));
  return { send, words, delegate, sends, speech, strip, histories, admissions };
}

test("double Start sends a single confirmed picker snapshot with the local offer", async ({ page }) => {
  const { admissions } = await connect(page, false, true);
  expect(admissions).toEqual([{ auth: "subscription", route: "subscription", ready: ["subscription"],
    voice: "sol", model: "fixed" }]);
  await hangUp(page);
});

async function hangUp(page: Page, acknowledge = true) {
  await page.getByTestId("voice-call-end").click();
  await expect(page.getByTestId("voice-call-strip")).toBeHidden();
  await expect.poll(() => page.evaluate(() => window.livePeer.frames.at(-1)?.type)).toBe("session.close");
  await expect.poll(() => page.evaluate(() => window.livePeer.mic.readyState)).toBe("ended");
  // The client releases media immediately but allows 15 s for the usage receipt.
  if (acknowledge) {
    await page.evaluate(() => window.livePeer.channel!.send(JSON.stringify({ type: "session.closed", reason: "close_requested" })));
  } else {
    await page.clock.fastForward(16_000);
  }
  await expect.poll(() => page.evaluate(() => window.livePeer.channel!.readyState)).toBe("closed");
}

for (const bidi of [false, true]) {
  const wire = bidi ? "frameless_bidi" : "live";
  test(`${wire}: one voice request, no draft speech and one matching result after a long tool turn`, async ({ page }) => {
    const { send, words, delegate, sends, speech, strip } = await connect(page, bidi);
    await send(words("Check A."), delegate, words(" No, B only."), delegate);
    await expect.poll(() => sends.length).toBe(1);
    expect(sends[0]).toMatchObject({ bot, text: "Check A. No, B only.", surface: "voice-live", voice_context: "User: Check A. No, B only." });
    await mock("mock.emit", { events: [{ event: "delta", bot, text: "Approved.\n" }] });
    await expect(page.getByTestId("bubble-streaming")).toContainText("Approved.");
    await page.clock.fastForward(1000);
    await mock("mock.emit", { events: [{ event: "tool.start", bot, tool_id: "t", name: "terminal", detail: "check" }] });
    await expect.poll(() => page.evaluate(() => window.livePeer.frames.some(f => f.type === "session.thinking.append" || f.channel === "commentary"))).toBe(true);
    await page.clock.fastForward(45_000);
    expect(await speech()).toEqual([]);
    await mock("mock.emit", { events: [
      { event: "tool.end", bot, tool_id: "t", name: "terminal", ok: false, ms: 45_000 },
      { event: "message", bot, id: "result", text: "Denied." },
    ] });
    await mock("mock.endTurn", { bot, outcome: "done" });
    await expect.poll(speech).toEqual([expect.objectContaining(bidi
      ? { type: "delegation.context.append", delegation_item_id: "task-1", channel: "speakable", content: [{ type: "input_text", text: "Denied." }] }
      : { type: "session.commentary.append", delegation_id: "task-1", content: "Denied." })]);
    await expect(strip).toHaveAttribute("data-status", "listening");
    await hangUp(page);
    expect(sends).toHaveLength(1);
    expect(await speech()).toHaveLength(1);
  });

  test(`${wire}: a transcript without a delegation cannot start a task; hangup cancels a pending request`, async ({ page }) => {
    const { send, words, delegate, sends, speech } = await connect(page, bidi);
    const caption = page.getByTestId("voice-call-caption");
    await send(words("Not delegated."));
    await expect(caption).toContainText("Not delegated.");
    // Freeze the next request's settlement timer so a slow click cannot race it.
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 9000));
    expect(sends).toEqual([]);
    // The last fragment is an ordered barrier: the app has seen the handoff.
    await send(words("Check."), delegate, words(" Pending."));
    await expect(caption).toContainText("Pending.");
    await hangUp(page, false);
    expect(sends).toEqual([]);
    expect(await speech()).toEqual([]);
  });

  test(`${wire}: an early delegation asks once for a repeat, never executing later speech`, async ({ page }) => {
    const { send, words, delegate, sends, speech } = await connect(page, bidi);
    await send(delegate, words("Check later."));
    await expect(page.getByTestId("voice-call-caption")).toContainText("Check later.");
    await page.clock.fastForward(9000);
    await expect.poll(speech).toEqual([expect.objectContaining(bidi
      ? { delegation_item_id: "task-1", content: [{ type: "input_text", text: expect.stringMatching(/repeat/i) }] }
      : { delegation_id: "task-1", content: expect.stringMatching(/repeat/i) })]);
    await hangUp(page);
    expect(sends).toEqual([]);
    expect(await speech()).toHaveLength(1);
  });
}

for (const bidi of [false, true]) {
  test(`idle standby (${bidi ? "frameless" : "live"}) releases media until an explicit restart`, async ({ page }) => {
    const { strip, sends, send, words } = await connect(page, bidi);
    const standby = page.getByTestId("voice-call-standby");
    await expect(standby).toHaveAttribute("aria-pressed", "false");
    await page.clock.fastForward(70_000);
    await expect(strip).toBeVisible();
    await standby.click();
    await expect(standby).toHaveAttribute("aria-pressed", "true");
    await page.clock.runFor(55_000);
    await send(words("Still here."));
    await expect(page.getByTestId("voice-call-caption")).toContainText("Still here.");
    await page.clock.runFor(10_000);
    await expect(strip).toBeVisible();
    await page.clock.runFor(52_000);
    await expect(page.getByTestId("voice-standby-ended")).toBeVisible();
    await expect(strip).toBeHidden();
    await expect.poll(() => page.evaluate(() => window.livePeer.frames.map(f => f.type))).toContain("session.close");
    expect(await page.evaluate(() => window.livePeer.mic.readyState)).toBe("ended");
    await page.clock.fastForward(20_000);
    await expect.poll(() => page.evaluate(() => window.livePeer.channel!.readyState)).toBe("closed");
    await expect(page.getByTestId("voice-call")).toHaveAttribute("data-state", "idle");
    await page.getByTestId("voice-call").click();
    await expect(page.getByTestId("voice-call-start")).toBeVisible();
    expect(sends).toEqual([]);
  });
}

test("standby protects a background child after its parent ends, then starts a fresh quiet minute", async ({ page }) => {
  const { strip, send, words, delegate, sends, speech } = await connect(page, true);
  await page.getByTestId("voice-call-standby").click();
  await send(words("Check status."), delegate);
  await expect.poll(() => sends.length).toBe(1);
  const child = { event: "subagent", bot, id: "child", delegation: "background", index: 0, count: 1, goal: "Check status", model: "mock" };
  await mock("mock.emit", { events: [
    { ...child, state: "running" },
    { event: "message", bot, id: "parent", text: "Checking in the background." },
  ] });
  await mock("mock.endTurn", { bot, outcome: "done" });
  await expect.poll(speech).toHaveLength(1);
  await page.clock.runFor(65_000);
  await expect(strip).toBeVisible();
  await mock("mock.emit", { events: [{ ...child, state: "done", summary: "Done." }] });
  await page.clock.runFor(50_000);
  await expect(strip).toBeVisible();
  await page.clock.runFor(15_000);
  await expect(page.getByTestId("voice-standby-ended")).toBeVisible();
  expect(sends).toHaveLength(1);
  expect(await speech()).toHaveLength(1);
});

test("standby waits through a late handoff and long task; turning it off cancels the deadline", async ({ page }) => {
  const { strip, send, words, delegate, sends, speech } = await connect(page, true);
  const standby = page.getByTestId("voice-call-standby");
  await standby.click();
  await expect(standby).toHaveAttribute("aria-pressed", "true");
  await page.clock.runFor(56_000);
  await send(words("Check status."), delegate);
  await expect.poll(() => sends.length).toBe(1);
  await expect(strip).toHaveAttribute("data-status", "thinking");
  await page.clock.runFor(65_000);
  await expect(strip).toBeVisible();
  await mock("mock.emit", { events: [{ event: "message", bot, id: "result", text: "Finished." }] });
  await mock("mock.endTurn", { bot, outcome: "done" });
  await expect.poll(speech).toHaveLength(1);
  await page.clock.runFor(5_000);
  await standby.click();
  await expect(standby).toHaveAttribute("aria-pressed", "false");
  await page.clock.runFor(65_000);
  await expect(strip).toBeVisible();
  await hangUp(page);
  expect(sends).toHaveLength(1);
  expect(await speech()).toHaveLength(1);
});

test("disconnect during a task leaves the final answer in chat and does not resubmit", async ({ page }) => {
  const { strip, send, words, delegate, sends, speech } = await connect(page, true);
  await send(words("Check status."), delegate);
  await expect.poll(() => sends.length).toBe(1);
  await expect(strip).toHaveAttribute("data-status", "thinking");
  await page.evaluate(() => window.livePeer.channel!.close());
  await expect(page.getByTestId("voice-call-error")).toBeVisible();
  await expect(strip).toBeHidden();
  expect(await page.evaluate(() => window.livePeer.mic.readyState)).toBe("ended");
  await mock("mock.emit", { events: [{ event: "message", bot, id: "late", text: "Result after disconnect." }] });
  await mock("mock.endTurn", { bot, outcome: "done" });
  await expect(page.getByTestId("bubble-bot").last()).toContainText("Result after disconnect.");
  await page.clock.fastForward(9000);
  expect(sends).toHaveLength(1);
  expect(await speech()).toEqual([]);
});

test("losing the microphone is not a mute: report the failure and close the channel", async ({ page }) => {
  const { strip, sends } = await connect(page, false);
  const mute = page.getByTestId("voice-call-mute");
  await mute.click();
  await expect(strip).toHaveAttribute("data-muted", "true");
  expect(await page.evaluate(() => window.livePeer.mic.enabled)).toBe(false);
  await mute.click();
  await expect.poll(() => page.evaluate(() => window.livePeer.mic.enabled)).toBe(true);
  await page.evaluate(() => {
    // stop() alone does not dispatch the device-loss event.
    window.livePeer.mic.stop();
    window.livePeer.mic.dispatchEvent(new Event("ended"));
  });
  await expect(strip).toBeHidden();
  await expect(page.getByTestId("voice-call-error")).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.livePeer.channel!.readyState)).toBe("closed");
  expect(sends).toEqual([]);
});

test("manual reconnect shows chat work without taking its answer or replaying its request", async ({ page }) => {
  const { strip, send, words, delegate, sends, speech, histories } = await connect(page, true);
  await send(words("Check inventory."), delegate);
  await expect.poll(() => sends.length).toBe(1);
  await expect(page.getByTestId("stop")).toBeVisible();
  await mock("mock.emit", { events: [{ event: "delta", bot, text: "Private draft.\n" }] });
  await expect(page.getByTestId("bubble-streaming")).toContainText("Private draft.");
  await hangUp(page);
  await page.getByTestId("voice-call").click();
  await page.waitForFunction(() => window.livePeer.channel?.readyState === "open");
  await expect(strip).toHaveAttribute("data-status", "thinking");
  expect(histories).toHaveLength(2);
  expect(histories[0].length).toBeGreaterThan(0);
  expect(histories[1]).toEqual(histories[0]);
  await mock("mock.emit", { events: [{ event: "message", bot, id: "late", text: "Inventory counted." }] });
  await expect(page.getByTestId("bubble-bot").last()).toContainText("Inventory counted.");
  await mock("mock.endTurn", { bot, outcome: "done" });
  await expect(strip).toHaveAttribute("data-status", "listening");
  await page.clock.fastForward(9000);
  expect(sends).toHaveLength(1);
  expect(await speech()).toEqual([]);
  await send(words("Fresh question."), delegate);
  await expect.poll(() => sends.length).toBe(2);
  expect(sends[1]).toMatchObject({ bot, text: "Fresh question.", voice_context: "User: Fresh question." });
  await mock("mock.emit", { events: [{ event: "message", bot, id: "fresh", text: "Fresh result." }] });
  await mock("mock.endTurn", { bot, outcome: "done" });
  await expect.poll(speech).toEqual([expect.objectContaining({ delegation_item_id: "task-1",
    content: [{ type: "input_text", text: "Fresh result." }] })]);
  await hangUp(page);
  expect(sends).toHaveLength(2);
});
