import type { Locator, Page } from "@playwright/test";
import { fakeVoice, voiceState } from "../../omher/e2e/voice-harness";
import { capture, expect, test, type Bridge } from "./fixtures";

const labels = { north: "North server", south: "South server" };
type Machine = keyof typeof labels;
const bot = "kami";

async function openSetup(page: Page) {
  await page.getByTestId("add-server").click();
  await expect(page.getByTestId("server-host")).toBeVisible();
}

async function openTab(page: Page, name: "bots" | "activity" | "needs" | "settings") {
  const tab = page.getByTestId(`tab-${name}`);
  if (!(await tab.isVisible())) {
    await page.getByTestId("chat-back").click();
    await page.waitForFunction(() => !history.state?.mobileChat);
  }
  await tab.click();
}

async function enterServer(page: Page, machine: Machine, bridge: Bridge, token = bridge.token) {
  await page.getByTestId("server-label").fill(labels[machine]);
  await page.getByTestId("server-host").fill(`${machine}.example.test`);
  await page.getByTestId("server-port").fill(String(bridge.port));
  await page.getByTestId("server-token").fill(token);
  await page.getByTestId("server-connect").click();
}

async function addServer(page: Page, machine: Machine, bridge: Bridge) {
  await openSetup(page);
  await enterServer(page, machine, bridge);
  await expect.poll(() => bridge.calls("bots.list")).not.toHaveLength(0);
  await expect(page.getByText(labels[machine], { exact: true }).first()).toBeVisible();
}

function botRows(page: Page) {
  return page.getByTestId("bot-row").and(page.locator(`[data-bot="${bot}"]`));
}

function groupFor(page: Page, machine: Machine): Locator {
  return page.getByTestId("server-group").filter({ has: page.getByRole("heading", { name: labels[machine], exact: true }) });
}

function botOn(page: Page, machine: Machine): Locator {
  return groupFor(page, machine).getByTestId("bot-row").and(page.locator(`[data-bot="${bot}"]`));
}

async function openChat(page: Page, machine: Machine, bridge: Bridge) {
  await openTab(page, "bots");
  await botOn(page, machine).click();
  await expect(page.getByTestId("chat-input")).toBeVisible();
  await expect.poll(() => bridge.calls("chat.open")).toContainEqual(expect.objectContaining({ bot }));
}

async function send(page: Page, bridge: Bridge, text: string, reply: string) {
  await bridge.call("mock.answer", { bot, text: reply });
  const composer = page.getByTestId("chat-input");
  await composer.fill(text);
  await expect(page.getByTestId("chat-send")).toBeEnabled();
  await page.getByTestId("chat-send").click();
  await expect.poll(() => bridge.calls("chat.send")).toContainEqual(expect.objectContaining({ bot, text, auto_thread: false }));
  await expect(page.getByTestId("chat-message").getByText(reply.split("\n")[0], { exact: true })).toBeVisible();
  await expect(page.getByTestId("chat-send")).toBeDisabled();
}

test("same-name chats stay isolated and transport loss retains the draft", async ({ page, bridges }) => {
  const { north, south } = bridges;
  await Promise.all([north.call("mock.clearHistory", { bot }), south.call("mock.clearHistory", { bot })]);
  await page.goto("/");
  await expect(await north.calls("bots.list")).toEqual([]);
  await expect(await south.calls("bots.list")).toEqual([]);
  await addServer(page, "north", north);
  await addServer(page, "south", south);
  await expect(botRows(page)).toHaveCount(2);
  expect(new Set(await botRows(page).evaluateAll((rows) => rows.map((row) => row.getAttribute("data-server")))).size).toBe(2);

  await openChat(page, "north", north);
  await send(page, north, "North deployment summary", "North deployment completed.");
  expect(await south.calls("chat.send")).toEqual([]);

  await openChat(page, "south", south);
  await expect(page.getByText("North deployment completed.")).toHaveCount(0);
  await send(page, south, "South health summary", "South health check completed.");
  await openChat(page, "north", north);
  await expect(page.getByText("North deployment completed.")).toBeVisible();
  await expect(page.getByText("South health check completed.")).toHaveCount(0);

  const composer = page.getByTestId("chat-input");
  await composer.fill("Draft belongs only to North");
  await expect(page.getByTestId("chat-send")).toBeEnabled();
  await north.stop();
  await expect(page.getByTestId("chat-send")).toBeDisabled();
  await expect(composer).toHaveValue("Draft belongs only to North");
  await composer.press("Enter");
  expect(await south.calls("chat.send")).toEqual([expect.objectContaining({ bot, text: "South health summary" })]);
  await capture(page, "en-dark-390-chat-disconnected");

  await openChat(page, "south", south);
  await send(page, south, "Confirm South remains online", "South is still online.");
  await south.call("mock.manual", { bot });
  await composer.fill("Hold this report until I stop it");
  await page.getByTestId("chat-send").click();
  await page.getByTestId("chat-stop").click();
  await expect.poll(() => south.calls("chat.interrupt")).toEqual([{ bot }]);
  await expect(page.getByTestId("chat-stop")).toHaveCount(0);
  const saved = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(saved).not.toContain(north.token);
  expect(saved).not.toContain(south.token);
});

test("a message sent from another device shows once in the phone's chat, also after it is reopened", async ({ page, bridges }) => {
  const { north, south } = bridges;
  await north.call("mock.clearHistory", { bot });
  await page.goto("/");
  await addServer(page, "north", north);
  await addServer(page, "south", south);
  await openChat(page, "north", north);
  const mine = page.locator('[data-testid="chat-message"][data-role="user"]').filter({ hasText: "Typed on the desktop" });
  await expect(mine).toHaveCount(0);

  // the fixture's call goes over its own socket: to the bridge, a page of another device
  await north.call("mock.answer", { bot, text: "Desktop reply." });
  await north.call("chat.send", { bot, text: "Typed on the desktop" });
  await expect(mine).toHaveCount(1);
  await expect(page.getByTestId("chat-message").getByText("Desktop reply.", { exact: true })).toBeVisible();
  const order = await page.getByTestId("chat-message").evaluateAll((rows) => rows.map((row) => row.getAttribute("data-role")));
  expect(order.slice(-2)).toEqual(["user", "assistant"]);

  // the phone's own message is drawn once, when it is typed
  await send(page, north, "Typed on the phone", "Phone reply.");
  await expect(page.locator('[data-testid="chat-message"][data-role="user"]').filter({ hasText: "Typed on the phone" })).toHaveCount(1);

  // the other server's chat has none of it, and reopening this one reads it from Hermes: still once
  await openChat(page, "south", south);
  await expect(page.getByText("Typed on the desktop")).toHaveCount(0);
  const reads = (await north.calls("chat.open")).length;
  await openChat(page, "north", north);
  await expect.poll(async () => (await north.calls("chat.open")).length).toBeGreaterThan(reads);
  // the read's row took the place of the one drawn live: it carries Hermes' id, no longer the waiting one's
  await expect(mine).toHaveAttribute("data-message-id", /^(?!q-)/);
  await expect(page.getByTestId("chat-message").getByText("Desktop reply.", { exact: true })).toBeVisible();
  await expect(mine).toHaveCount(1);
});

test("approval IDs can coincide on both bridges without either answering the other", async ({ page, bridges }) => {
  const { north, south } = bridges;
  await page.goto("/");
  await addServer(page, "north", north);
  await addServer(page, "south", south);
  const northAsk = await north.call<{ request_id: string }>("mock.ask", { bot, kind: "approval" });
  const southAsk = await south.call<{ request_id: string }>("mock.ask", { bot, kind: "approval" });
  expect(northAsk.request_id).toBe(southAsk.request_id);

  await openTab(page, "needs");
  const approve = page.getByRole("button", { name: /^(allow|approve) once$/i });
  await expect(approve).toHaveCount(2);
  await capture(page, "en-dark-390-approvals");
  const southCard = page.getByRole("article").filter({ hasText: labels.south });
  await southCard.getByRole("button", { name: /^(allow|approve) once$/i }).click();
  const confirmation = page.getByRole("dialog", { name: "Confirm Allow once" });
  await expect(confirmation).toContainText(labels.south);
  expect(await south.calls("approval.respond")).toEqual([]);
  await capture(page, "en-dark-390-approval-confirmation");
  await confirmation.getByTestId("approval-confirm").click();
  await expect.poll(() => south.calls("approval.respond")).toEqual([
    expect.objectContaining({ bot, request_id: southAsk.request_id, choice: "once" }),
  ]);
  expect(await north.calls("approval.respond")).toEqual([]);
  await expect(approve).toHaveCount(1);
  await page.getByRole("button", { name: /^deny$/i }).click();
  await expect.poll(() => north.calls("approval.respond")).toEqual([
    expect.objectContaining({ bot, request_id: northAsk.request_id, choice: "deny" }),
  ]);
  await expect(approve).toHaveCount(0);

  const question = await north.call<{ request_id: string }>("mock.ask", { bot: "friren", kind: "clarify" });
  await expect(page.getByText("Which environment should I deploy to?")).toBeVisible();
  await page.getByRole("button", { name: "staging", exact: true }).click();
  await page.getByTestId("clarify-card").getByRole("button", { name: "Answer", exact: true }).click();
  await expect.poll(() => north.calls("clarify.respond")).toEqual([
    expect.objectContaining({ bot: "friren", request_id: question.request_id, answer: "staging" }),
  ]);
  expect(await south.calls("clarify.respond")).toEqual([]);
});

test("IME composition does not send and keyboard navigation shows focus", async ({ page, bridges }) => {
  await page.goto("/");
  await page.keyboard.press("Tab");
  const add = page.getByTestId("add-server");
  await expect(add).toBeFocused();
  expect(await add.evaluate((el) => el.matches(":focus-visible"))).toBe(true);
  await capture(page, "en-dark-390-keyboard-focus");
  await page.keyboard.press("Enter");
  await enterServer(page, "north", bridges.north);
  await openChat(page, "north", bridges.north);

  const composer = page.getByTestId("chat-input");
  const message = "안녕하세요. 状況を教えてください。";
  await composer.focus();
  await composer.evaluate((el) => el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true })));
  await page.keyboard.insertText(message);
  await composer.evaluate((el) => {
    el.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter", code: "Enter", bubbles: true, cancelable: true, isComposing: true,
    }));
  });
  await expect(composer).toHaveValue(message);
  await expect(page.getByTestId("chat-send")).toBeEnabled();
  expect(await bridges.north.calls("chat.send")).toEqual([]);
  await composer.evaluate((el, data) => el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data })), message);
  await page.getByTestId("chat-send").click();
  await expect.poll(() => bridges.north.calls("chat.send")).toEqual([expect.objectContaining({ bot, text: message })]);
});

test("bad bridge credentials stay on the failed server and can be corrected", async ({ page, bridges }) => {
  await page.goto("/");
  await openSetup(page);
  await enterServer(page, "north", bridges.north, "0".repeat(32));
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(botRows(page)).toHaveCount(0);
  expect(await bridges.north.calls("bots.list")).toEqual([]);
  expect(await bridges.south.calls("bots.list")).toEqual([]);
  await capture(page, "en-dark-390-connection-error");
  await page.getByTestId("server-token").fill(bridges.north.token);
  await page.getByTestId("server-connect").click();
  await expect.poll(() => bridges.north.calls("bots.list")).not.toHaveLength(0);
});

test("voice requires consent on each server and stops capture when hidden or disconnected", async ({ page, bridges }) => {
  const { north, south } = bridges;
  await Promise.all([north.call("mock.clearHistory", { bot }), south.call("mock.clearHistory", { bot })]);
  await fakeVoice(page, { pcm: true, playMs: 2_000 });
  await north.call("mock.voice", { transcript: "North microphone check" });
  await south.call("mock.voice", { transcript: "South microphone check" });
  await page.goto("/");
  await addServer(page, "north", north);
  await addServer(page, "south", south);
  await openChat(page, "north", north);
  await send(page, north, "Check the deploy logs", "The deployment finished. The service is responding normally.");
  expect(await voiceState(page)).toEqual(expect.objectContaining({ opened: 0, live: 0, plays: [] }));

  const mic = page.getByTestId("mic");
  const record = page.getByTestId("mic-recording");
  await mic.click();
  const consent = page.getByRole("dialog");
  await expect(consent).toBeVisible();
  expect((await voiceState(page)).opened).toBe(0);
  await capture(page, "en-dark-390-voice-consent");
  await consent.getByRole("button", { name: /continue/i }).click();
  await expect(record).toBeVisible();
  await expect.poll(async () => (await voiceState(page)).live).toBe(1);
  await capture(page, "en-dark-390-voice-recording");
  await mic.click();
  await expect(page.getByTestId("chat-input")).toHaveValue("North microphone check");
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  expect(await north.calls("voice.transcribe")).toEqual([
    expect.objectContaining({ bot, data_base64: expect.any(String), mime: expect.stringMatching(/^audio\//) }),
  ]);
  expect(await south.calls("voice.transcribe")).toEqual([]);

  await send(page, north, "Read the result", "The North voice route is active.");
  await page.getByTestId("chat-message").filter({ hasText: "The North voice route is active." }).getByTestId("read-aloud").click();
  await expect(consent).toBeVisible();
  expect((await voiceState(page)).plays).toEqual([]);
  await consent.getByRole("button", { name: /continue/i }).click();
  await expect.poll(() => north.calls("voice.speak")).toContainEqual(expect.objectContaining({ bot, part: 0 }));
  await expect.poll(async () => (await voiceState(page)).plays.length).toBe(1);
  expect(await south.calls("voice.speak")).toEqual([]);

  await openChat(page, "south", south);
  await mic.click();
  await expect(consent).toBeVisible();
  expect((await voiceState(page)).opened).toBe(1);
  await consent.getByRole("button", { name: /continue/i }).click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(1);
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  await expect(record).toHaveCount(0);
  expect(await south.calls("voice.transcribe")).toEqual([]);

  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await mic.click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(1);
  await south.stop();
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  await expect(record).toHaveCount(0);
  await expect(mic).toBeDisabled();
});

test("permanent approval distinguishes the action, confirmation and result", async ({ page, bridges }) => {
  await page.goto("/");
  await addServer(page, "north", bridges.north);
  await openChat(page, "north", bridges.north);
  const request = await bridges.north.call<{ request_id: string }>("mock.ask", { bot, kind: "approval" });
  await page.getByRole("button", { name: "Always allow", exact: true }).click();
  const confirmation = page.getByRole("dialog", { name: "Confirm Always allow", exact: true });
  await expect(confirmation).toContainText(labels.north);
  expect(await bridges.north.calls("approval.respond")).toEqual([]);
  await capture(page, "en-dark-390-always-confirmation");
  await confirmation.getByTestId("approval-confirm").click();
  await expect.poll(() => bridges.north.calls("approval.respond")).toEqual([
    expect.objectContaining({ bot, request_id: request.request_id, choice: "always" }),
  ]);
  await expect(page.getByText("Always allowed", { exact: true })).toBeVisible();
  await capture(page, "en-dark-390-always-result");
});

test("Chained and GPT-Live calls use their own server and release audio when stopped", async ({ page, bridges }) => {
  const { north, south } = bridges;
  await Promise.all([north.call("mock.clearHistory", { bot }), south.call("mock.clearHistory", { bot })]);
  await fakeVoice(page, { pcm: true });
  await page.addInitScript(() => {
    const stats = { answer: "", closed: 0 };
    class Peer extends EventTarget {
      readonly iceGatheringState = "complete";
      localDescription?: RTCSessionDescriptionInit;
      addTrack() {}
      createDataChannel() {
        return Object.assign(new EventTarget(), { readyState: "open", send() {}, close() {} });
      }
      async createOffer() { return { type: "offer", sdp: "v=0\r\ns=Mobile test offer\r\n" }; }
      async setLocalDescription(description: RTCSessionDescriptionInit) { this.localDescription = description; }
      async setRemoteDescription(description: RTCSessionDescriptionInit) { stats.answer = description.sdp ?? ""; }
      close() { stats.closed += 1; }
    }
    Object.assign(window, { RTCPeerConnection: Peer, mobileRtc: stats });
  });
  await south.call("mock.voice", { info: { liveAvailable: true, mode: "gpt-live" } });
  await page.goto("/");
  await addServer(page, "north", north);
  await addServer(page, "south", south);
  await openChat(page, "north", north);
  await send(page, north, "How is the release going?", "Build checks passed. The release is ready to review.");
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await page.getByTestId("voice-mode-live").click();
  await expect(page.getByTestId("voice-live-setup")).toBeVisible();
  await capture(page, "en-dark-390-voice-provider-unavailable");
  await page.getByTestId("voice-mode-chained").click();
  expect((await voiceState(page)).opened).toBe(0);
  await page.getByTestId("voice-call-start").click();
  await expect(page.getByTestId("voice-call-status")).toHaveText("Listening");
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-engine", "chained");
  await expect.poll(() => north.calls("voice.lease")).toEqual(expect.arrayContaining([
    expect.objectContaining({ bot, kind: "stt", active: true }),
    expect.objectContaining({ bot, kind: "tts", active: true }),
  ]));
  await capture(page, "en-dark-390-voice-chained");
  await page.getByTestId("voice-call-end").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  await expect.poll(() => north.calls("voice.lease")).toEqual(expect.arrayContaining([
    expect.objectContaining({ bot, kind: "stt", active: false }),
    expect.objectContaining({ bot, kind: "tts", active: false }),
  ]));
  expect(await south.calls("voice.lease")).toEqual([]);

  await openChat(page, "south", south);
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  expect((await voiceState(page)).opened).toBe(1);
  expect(await south.calls("voice.live_session")).toEqual([]);
  await page.getByTestId("voice-call-start").click();
  await expect(page.getByTestId("voice-call-status")).toHaveText("Listening");
  await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-engine", "gpt-live");
  expect(await south.calls("voice.live_session")).toEqual([
    expect.objectContaining({ bot, sdp: "v=0\r\ns=Mobile test offer\r\n", history: expect.any(Array) }),
  ]);
  expect(await north.calls("voice.live_session")).toEqual([]);
  await capture(page, "en-dark-390-voice-gpt-live");
  await page.getByTestId("voice-call-end").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  expect(await page.evaluate(() => Reflect.get(window, "mobileRtc"))).toEqual({
    answer: expect.stringContaining("v=0"), closed: 1,
  });
});

const visualCases = [
  { lang: "en", theme: "dark", width: 390, height: 844, motion: "no-preference", welcome: "Connect your first server", offline: "Offline" },
  { lang: "ko", theme: "light", width: 360, height: 800, motion: "reduce", welcome: "첫 서버를 연결하세요", offline: "오프라인" },
  { lang: "ja", theme: "dark", width: 390, height: 844, motion: "reduce", welcome: "最初のサーバーに接続", offline: "オフライン" },
  { lang: "zh", theme: "light", width: 820, height: 1080, motion: "no-preference", welcome: "连接第一台服务器", offline: "离线" },
] as const;

const replySummary = "Release verification finished. The build output is ready for inspection.";
const grantActions = { en: "Always allow", ko: "항상 허용", ja: "常に許可", zh: "始终允许" };
const longLine = `const artifact = "${"/production/artifacts/release-candidate".repeat(7)}";`;
const longReply = [
  replySummary,
  "",
  "Every signed package matched the build manifest. Open the artifacts directory to inspect the tarballs or compare them with the previous release. 배포 결과를 확인했습니다. 更新履歴も確認してください。 发布记录已经更新。",
  "",
  "```ts", longLine, "console.log(artifact);", "```",
].join("\n");

for (const { lang, theme, width, height, motion, welcome, offline } of visualCases) {
  const name = `${lang}-${theme}-${width}`;
  test(`mobile layout at ${name} with ${motion} motion`, async ({ page, bridges }) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ colorScheme: theme, reducedMotion: motion });
    await page.addInitScript((lang) => localStorage.setItem("omher.mobile.lang", lang), lang);
    await fakeVoice(page, { pcm: true });
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("lang", lang === "zh" ? "zh-CN" : lang);
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    expect(await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches)).toBe(motion === "reduce");
    await expect(page.getByTestId("add-server")).toBeVisible();
    await expect(page.getByRole("heading", { name: welcome })).toBeVisible();
    await capture(page, `${name}-welcome`);
    await openSetup(page);
    if (motion === "reduce") {
      expect(await page.evaluate(() => document.getAnimations().filter((animation) =>
        Number(animation.effect?.getComputedTiming().duration) > 1).length)).toBe(0);
    }
    await capture(page, `${name}-setup`);
    await enterServer(page, "north", bridges.north);
    await expect.poll(() => bridges.north.calls("bots.list")).not.toHaveLength(0);
    await addServer(page, "south", bridges.south);
    await expect(botRows(page)).toHaveCount(2);
    await capture(page, `${name}-bots-connected`);
    await openTab(page, "settings");
    await expect(page.getByTestId("server-disconnect")).toHaveCount(2);
    await expect(page.getByTestId("setting-language")).toHaveValue(lang);
    await capture(page, `${name}-settings`);

    await openChat(page, "north", bridges.north);
    await send(page, bridges.north, "Check the release output", longReply);
    const code = page.locator("pre").filter({ hasText: longLine });
    await expect(code).toBeVisible();
    expect(await code.evaluate((el) => {
      const rect = el.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= document.documentElement.clientWidth + 1;
    })).toBe(true);
    await bridges.south.call("mock.ask", { bot, kind: "approval" });
    await code.scrollIntoViewIfNeeded();
    await capture(page, `${name}-chat-code`);

    await openTab(page, "activity");
    await expect(page.getByText(labels.south, { exact: true }).first()).toBeVisible();
    await capture(page, `${name}-activity`);
    await openTab(page, "needs");
    await expect(page.getByText("Run shell command")).toBeVisible();
    await expect(page.getByRole("button", { name: grantActions[lang], exact: true })).toBeVisible();
    await capture(page, `${name}-needs`);

    await bridges.south.stop();
    await openTab(page, "bots");
    await expect(botOn(page, "north")).toBeEnabled();
    await expect(botOn(page, "south")).toBeDisabled();
    const offlineStatus = groupFor(page, "south").locator(".group-header [data-status=offline]");
    await expect(offlineStatus).toContainText(offline);
    await offlineStatus.scrollIntoViewIfNeeded();
    await capture(page, `${name}-bots-offline`);
    if (lang === "en" || lang === "ko") {
      await openChat(page, "north", bridges.north);
      await page.getByTestId("voice-call").click();
      await page.getByTestId("voice-mode-live").click();
      await expect(page.getByTestId("voice-live-setup")).toBeVisible();
      await expect(page.getByTestId("voice-recheck")).toBeInViewport({ ratio: 0.95 });
      await expect(page.getByTestId("voice-mode-live")).toBeInViewport({ ratio: 0.95 });
      await capture(page, `${name}-voice-setup`);
      expect((await voiceState(page)).opened).toBe(0);
    }
  });
}

test("tablet rotation and split view keep the selected chat, drafts, and voice route", async ({ page, bridges }) => {
  await fakeVoice(page, { pcm: true });
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.addInitScript(() => localStorage.setItem("omher.mobile.lang", "ko"));
  await page.goto("/");
  await addServer(page, "north", bridges.north);
  await addServer(page, "south", bridges.south);
  await openChat(page, "north", bridges.north);
  const input = page.getByTestId("chat-input");
  await input.fill("북쪽 서버 초안");
  await botOn(page, "south").click();
  await expect(input).toHaveValue("");
  await send(page, bridges.south, "배포 확인", longReply);
  await input.fill("남쪽 서버 초안");
  const callsBefore = await bridges.south.calls("chat.open");
  for (const [width, height] of [[768, 1024], [1194, 834], [600, 834], [767, 680], [820, 420], [1024, 768]]) {
    await page.setViewportSize({ width, height });
    await expect(input).toHaveValue("남쪽 서버 초안");
    await expect(page.getByTestId("chat-pane")).toContainText(labels.south);
    await expect(page.getByTestId("chat-send")).toBeInViewport({ ratio: 0.99 });
    await expect(page.getByTestId("chat-back")).toBeVisible({ visible: width < 768 });
    await expect(page.getByTestId("tab-settings")).toBeVisible({ visible: width >= 768 });
    if (width >= 768) {
      await expect(botOn(page, "south")).toHaveAttribute("aria-current", "true");
      const list = await page.locator(".main-view").boundingBox();
      const pane = await page.getByTestId("chat-pane").boundingBox();
      expect(list!.x + list!.width).toBeLessThanOrEqual(pane!.x + 1);
    }
    await capture(page, `tablet-ko-light-${width}x${height}-chat`);
  }
  expect(await bridges.south.calls("chat.open")).toEqual(callsBefore);
  await page.getByTestId("voice-call").click();
  await page.getByTestId("voice-mode-live").click();
  await expect(page.getByTestId("voice-call-card")).toContainText(labels.south);
  await capture(page, "tablet-ko-light-1024-voice");
  await page.getByTestId("voice-mode-chained").click();
  await page.getByTestId("voice-call-start").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(1);
  await page.setViewportSize({ width: 640, height: 760 });
  await expect(page.getByTestId("voice-call-end")).toBeInViewport();
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(page.getByTestId("voice-call-end")).toBeInViewport();
  await capture(page, "tablet-ko-light-1280-call");
  await openTab(page, "activity");
  await expect(page.getByTestId("in-call-indicator")).toContainText(labels.south);
  await expect(page.getByTestId("in-call-end")).toBeInViewport({ ratio: 0.99 });
  await capture(page, "tablet-ko-light-1280-activity-call");
  await page.getByTestId("in-call-return").click();
  await expect(input).toHaveValue("남쪽 서버 초안");
  await expect(page.getByTestId("voice-call-end")).toBeVisible();
  expect((await voiceState(page)).live).toBe(1);
  expect((await voiceState(page)).opened).toBe(1);
  expect(await bridges.north.calls("voice.lease")).toEqual([]);
  await botOn(page, "north").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  await expect(input).toHaveValue("북쪽 서버 초안");
  await openTab(page, "settings");
  await expect(page.getByTestId("chat-pane")).toBeHidden();
  await openTab(page, "bots");
  await expect(input).toHaveValue("북쪽 서버 초안");
  await page.setViewportSize({ width: 600, height: 800 });
  await expect(page.getByTestId("chat-back")).toBeVisible();
  await page.getByTestId("chat-back").click();
  await expect(botOn(page, "south")).toBeVisible();
  await botOn(page, "south").click();
  await expect(input).toHaveValue("남쪽 서버 초안");
});

test("tablet composer follows the visual viewport when the keyboard overlays the layout", async ({ page, bridges }) => {
  await page.setViewportSize({ width: 1180, height: 820 });
  await page.goto("/");
  await addServer(page, "north", bridges.north);
  await openChat(page, "north", bridges.north);
  const input = page.getByTestId("chat-input");
  await send(page, bridges.north, "Keep the latest message visible", longReply);
  await input.fill("Continue this draft after closing the keyboard");
  const gap = () => page.getByTestId("chat-history").evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
  await expect.poll(gap).toBeLessThanOrEqual(2);
  const keyboard = (height: number) => page.evaluate((height) => {
    const viewport = window.visualViewport!;
    Object.defineProperty(viewport, "height", { configurable: true, value: height });
    viewport.dispatchEvent(new Event("resize"));
  }, height);
  await keyboard(390);
  const sendButton = page.getByTestId("chat-send");
  const bottom = () => sendButton.evaluate((button) => button.getBoundingClientRect().bottom);
  await expect.poll(bottom).toBeLessThanOrEqual(390);
  await expect.poll(gap).toBeLessThanOrEqual(2);
  await expect(input).toBeFocused();
  await capture(page, "tablet-en-dark-1180-keyboard-viewport");
  await keyboard(820);
  await expect.poll(bottom).toBeGreaterThan(740);
  await expect(input).toHaveValue("Continue this draft after closing the keyboard");
  await capture(page, "tablet-en-dark-1180-restored");
});

// Replay the same session while a tablet changes orientation and enters split view.
// A browser cannot open the native keyboard, so model its visual viewport separately.
for (const [lang, theme, sizes] of [
  ["en", "dark", [[744, 1133], [1180, 820], [507, 820]]],
  ["ko", "light", [[800, 1280], [1280, 800], [694, 800]]],
  ["ja", "dark", [[1024, 1366], [1366, 1024], [678, 1024]]],
  ["zh", "light", [[820, 1180], [981, 820], [320, 820]]],
] as const) {
  test(`tablet ${lang} keeps controls reachable across portrait, landscape and split view`, async ({ page, bridges }) => {
    await fakeVoice(page, { pcm: true });
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    await page.addInitScript((lang) => localStorage.setItem("omher.mobile.lang", lang), lang);
    await page.goto("/");
    async function checkSizes(state: string, verify: (width: number, height: number) => Promise<void>) {
      for (const [width, height] of sizes) {
        await page.setViewportSize({ width, height });
        await verify(width, height);
        await capture(page, `tablet-${lang}-${theme}-${width}x${height}-${state}`);
      }
    }
    await openSetup(page);
    await checkSizes("setup", async () => {
      await expect(page.getByTestId("server-connect")).toBeInViewport();
    });
    await enterServer(page, "north", bridges.north);
    await expect(botOn(page, "north")).toBeVisible();
    await addServer(page, "south", bridges.south);
    await checkSizes("bots", async () => {
      await expect(page.getByTestId("tab-settings")).toBeInViewport();
    });
    await openChat(page, "north", bridges.north);
    await send(page, bridges.north, "Review https://example.org/" + "path/".repeat(25), longReply);
    const input = page.getByTestId("chat-input");
    await input.fill("Review in progress");
    const bottomGap = () => page.getByTestId("chat-history").evaluate((el) =>
      el.scrollHeight - el.clientHeight - el.scrollTop);
    await expect.poll(bottomGap).toBeLessThanOrEqual(2);
    await checkSizes("chat", async () => {
      await expect(page.getByTestId("chat-send")).toBeInViewport({ ratio: 0.99 });
      await expect(input).toHaveValue("Review in progress");
      await expect.poll(bottomGap).toBeLessThanOrEqual(2);
    });
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height });
      await input.focus();
      const visible = Math.min(height - 340, 540);
      await page.evaluate((height) => {
        Object.defineProperty(visualViewport!, "height", { configurable: true, value: height });
        visualViewport!.dispatchEvent(new Event("resize"));
      }, visible);
      await expect.poll(() => page.getByTestId("chat-send").evaluate((el) => el.getBoundingClientRect().bottom)).toBeLessThanOrEqual(visible + 1);
      await expect.poll(() => page.getByTestId("chat-history").evaluate((el) => el.clientHeight)).toBeGreaterThanOrEqual(120);
      await expect.poll(bottomGap).toBeLessThanOrEqual(2);
      await capture(page, `tablet-${lang}-${theme}-${width}x${height}-keyboard`);
      await page.evaluate(() => {
        Reflect.deleteProperty(visualViewport!, "height");
        visualViewport!.dispatchEvent(new Event("resize"));
      });
    }
    await page.getByTestId("voice-call").click();
    await checkSizes("modes", async (width) => {
      const sheet = page.getByTestId("voice-call-card");
      await expect(sheet).toBeVisible();
      await expect(page.getByTestId("voice-call-start")).toBeInViewport({ ratio: 0.99 });
      if (width >= 768) {
        expect((await sheet.boundingBox())!.x).toBeGreaterThanOrEqual((await page.getByTestId("chat-pane").boundingBox())!.x - 1);
      }
    });
    await page.getByTestId("voice-call-start").click();
    await expect.poll(async () => (await voiceState(page)).live).toBe(1);
    await checkSizes("call", async () => {
      await expect(page.getByTestId("voice-call-end")).toBeInViewport({ ratio: 0.99 });
    });
    await page.getByTestId("voice-call-end").click();
    await bridges.south.call("mock.ask", { bot, kind: "approval" });
    await openTab(page, "needs");
    await checkSizes("needs", async () => {
      await expect(page.getByTestId("approval-card")).toBeVisible();
    });
    await openTab(page, "settings");
    await checkSizes("settings", async () => {
      await expect(page.getByTestId("server-settings")).toHaveCount(2);
    });
  });
}

test("tablet honors side cutouts and history across repeated split view changes", async ({ page, bridges }) => {
  await page.setViewportSize({ width: 981, height: 820 });
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setSafeAreaInsetsOverride", {
    insets: { left: 38, right: 34, top: 26, bottom: 30 },
  });
  await page.goto("/");
  await addServer(page, "north", bridges.north);
  await openChat(page, "north", bridges.north);
  await send(page, bridges.north, "Test history", longReply);
  const input = page.getByTestId("chat-input");
  await input.fill("Resize safely");
  const rail = page.getByTestId("tab-bots");
  const sendButton = page.getByTestId("chat-send");
  expect((await rail.boundingBox())!.x).toBeGreaterThanOrEqual(38);
  const rect = await sendButton.boundingBox();
  expect(rect!.x + rect!.width).toBeLessThanOrEqual(981 - 34);
  expect(rect!.y + rect!.height).toBeLessThanOrEqual(820 - 30);
  await capture(page, "tablet-en-dark-981-insets");
  const historyPanel = page.getByTestId("chat-history");
  await historyPanel.evaluate((el) => { el.scrollTop = 25; });
  await expect.poll(() => historyPanel.evaluate((el) => el.scrollTop)).toBe(25);
  for (const width of [694, 981, 694, 981, 694]) {
    await page.setViewportSize({ width, height: 820 });
    await expect.poll(() => page.evaluate(() => !!history.state?.mobileChat)).toBe(width < 768);
    await expect(input).toBeFocused();
    await expect(input).toHaveValue("Resize safely");
    await expect.poll(() => historyPanel.evaluate((el) => el.scrollTop)).toBeLessThan(100);
  }
  await page.goBack();
  await expect(botOn(page, "north")).toBeVisible();
  await expect(page.getByTestId("chat-pane")).toBeHidden();
  await capture(page, "tablet-en-dark-694-back");
});

for (const [platform, ua, width, height, lang] of [
  ["android", "Mozilla/5.0 (Linux; Android 15; Pixel) AppleWebKit/537.36 Mobile", 360, 800, "ko"],
  ["iphone", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)", 390, 844, "en"],
  ["ipad", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) AppleWebKit/605.1.15", 1024, 768, "ko"],
] as const) {
  test(`denied microphone on ${platform} explains the device settings without uploading audio`, async ({ page, bridges }) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ colorScheme: lang === "ko" ? "light" : "dark", reducedMotion: "reduce" });
    await fakeVoice(page, { deny: true });
    await page.addInitScript(({ ua, lang }) => {
      localStorage.setItem("omher.mobile.lang", lang);
      Object.defineProperty(navigator, "userAgent", { configurable: true, value: ua });
      Object.defineProperty(navigator, "maxTouchPoints", { configurable: true, value: 5 });
    }, { ua, lang });
    await page.goto("/");
    await addServer(page, "north", bridges.north);
    await openChat(page, "north", bridges.north);
    await page.getByTestId("mic").click();
    await page.getByRole("dialog").getByRole("button", { name: /^(Continue|계속)$/ }).click();
    const error = page.getByTestId("mic-error");
    await expect(error).toBeVisible();
    await expect(error).not.toContainText(/macOS|Linux|리눅스|System Settings|시스템 설정/i);
    await expect(error).toContainText(lang === "ko" ? /설정/ : /Settings/);
    expect((await voiceState(page)).live).toBe(0);
    expect(await bridges.north.calls("voice.transcribe")).toEqual([]);
    await capture(page, `${lang}-${platform}-${width}-microphone-denied`);
  });
}
