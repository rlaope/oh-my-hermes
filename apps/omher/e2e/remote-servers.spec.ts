// The real app talks to separate mock bridges for the primary and added SSH servers. The mock shell supplies
// each forwarded address. Both bridges have a "kami" profile, so an unqualified UI key would mix them.
import { expect, test as base, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { PRIMARY_BRIDGE_URL, stubRemoteGate } from "./remote-gate-harness";
import { fakeVoice, voiceState } from "./voice-harness";
import { modKey } from "./term-find-helpers";
import type { PeersHost, PeerStatus } from "../src/peers/host";

const PRIMARY_LABEL = "VPS";
const EXTRA = { host: "demo@build-box", label: "Build Box", id: "remote--build-box" };
const EXTRA_TOKEN = "cd".repeat(16);
const SHOTS = process.env.OMHER_REMOTE_SERVERS_SHOTS;

async function mock<T = unknown>(url: string, op: string, params: Record<string, unknown> = {}): Promise<T> {
  const ws = new WebSocket(url);
  try {
    return await new Promise<T>((resolve, reject) => {
      ws.onopen = () => ws.send(JSON.stringify({ id: "remote-servers", op, ...params }));
      ws.onerror = () => reject(new Error(`Mock bridge socket failed during ${op}`));
      ws.onclose = () => reject(new Error(`Mock bridge closed during ${op}`));
      ws.onmessage = (event) => {
        const response = JSON.parse(String(event.data));
        if (response.id !== "remote-servers") return;
        if (response.ok) resolve(response.result as T);
        else reject(new Error(`${op}: ${JSON.stringify(response.error)}`));
      };
    });
  } finally {
    ws.close();
  }
}

type Call = { op: string; params: Record<string, unknown> };
const calls = async (url: string, op: string) =>
  (await mock<{ calls: Call[] }>(url, "mock.calls")).calls.filter((call) => call.op === op).map((call) => call.params);

const test = base.extend<{ extra: { url: string; stop(): Promise<void> } }>({
  extra: async ({}, use) => {
    const script = fileURLToPath(new URL("./mock-bridge.mjs", import.meta.url));
    const proc = spawn(process.execPath, [script, "--port", "0", "--token", EXTRA_TOKEN], {
      stdio: ["ignore", "pipe", "inherit"],
    });
    const done = new Promise<void>((resolve) => proc.once("close", () => resolve()));
    const lines = createInterface({ input: proc.stdout });
    const stop = async () => {
      if (proc.exitCode === null) proc.kill("SIGTERM");
      await done;
    };
    try {
      const port = await new Promise<string>((resolve, reject) => {
        proc.once("error", reject);
        proc.once("exit", (code) => reject(new Error(`Extra mock bridge exited during startup (${code})`)));
        lines.on("line", (line) => {
          const match = /^MOCK_READY (\d+)$/.exec(line);
          if (match) resolve(match[1]);
        });
      });
      await use({ url: `ws://127.0.0.1:${port}/?token=${EXTRA_TOKEN}`, stop });
    } finally {
      await stop();
      lines.close();
    }
  },
});

/** Keep the existing MockPeers list/watch/add/check flow, substituting this server's forwarded URL. */
async function setPeerUrl(page: Page, url: string) {
  await page.addInitScript(({ extra, url }) => {
    let peers: PeersHost;
    Object.defineProperty(window, "__omherPeers", {
      configurable: true,
      get: () => peers,
      set(host: PeersHost) {
        peers = host;
        const withUrl = (state: PeerStatus): PeerStatus =>
          state.id === extra.id && state.state === "connected" ? { ...state, url } : state;
        const check = host.check.bind(host);
        const list = host.list.bind(host);
        const watch = host.watch.bind(host);
        host.check = async (name, port) => {
          const checked = await check(name, port);
          return name === extra.host ? { ...checked, url } : checked;
        };
        host.list = async () => (await list()).map(withUrl);
        host.watch = (notify) => watch((state) => notify(withUrl(state)));
      },
    });
  }, { extra: EXTRA, url });
}

function recordWire(page: Page) {
  const frames: (Call & { url: string })[] = [];
  page.on("websocket", (socket) => socket.on("framesent", ({ payload }) => {
    if (typeof payload !== "string") return;
    const { op, id: _id, ...params } = JSON.parse(payload);
    if (typeof op === "string") frames.push({ url: socket.url(), op, params });
  }));
  return frames;
}

async function capture(page: Page, scenario: string, state: string) {
  if (!SHOTS) return;
  await mkdir(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, `${scenario}-${state}.png`), animations: "disabled" });
}

async function send(page: Page, bridge: string, text: string, answer: string) {
  await expect(page.getByTestId("bubble-bot").first()).toBeVisible();
  await mock(bridge, "mock.answer", { bot: "kami", text: answer });
  const composer = page.getByTestId("composer");
  await composer.fill(text);
  await composer.press("Enter");
  const bubble = page.getByTestId("bubble-bot").filter({ hasText: answer });
  await expect(bubble).toBeVisible();
  await expect(page.getByTestId("stop")).toHaveCount(0);
  return bubble;
}

async function settings(page: Page) {
  await page.keyboard.press(`${await modKey(page)}+,`);
  await page.getByTestId("settings-nav-general").click();
  return page.getByTestId("remote-machines");
}

const variants = [
  { lang: "en", theme: "dark", palette: "omh", width: 248, motion: "no-preference", viewport: { width: 1280, height: 820 } },
  { lang: "ko", theme: "light", palette: "hermes", width: 180, motion: "reduce", viewport: { width: 1120, height: 800 } },
] as const;

for (const variant of variants) {
  const scenario = `${variant.lang}-${variant.theme}-${variant.palette}-${variant.width}`;
  test(`same-name remote chats and voice stay on their own servers (${scenario})`, async ({ page, extra }) => {
    test.setTimeout(60_000);
    await mock(PRIMARY_BRIDGE_URL, "mock.reset");
    try {
      await stubRemoteGate(page, { mode: "remote", host: "demo@vps", label: PRIMARY_LABEL });
      await setPeerUrl(page, extra.url);
      await fakeVoice(page, { playMs: 10_000 });
      await page.setViewportSize(variant.viewport);
      await page.emulateMedia({ colorScheme: variant.theme, reducedMotion: variant.motion });
      await page.addInitScript(({ lang, theme, palette }) => {
        localStorage.setItem("omher.lang", lang);
        localStorage.setItem("omher.theme", theme);
        localStorage.setItem("omher.look", JSON.stringify({ palette }));
        localStorage.setItem("omher.roster", JSON.stringify(["kami", "friren"]));
      }, variant);
      const wire = recordWire(page);
      const phrase = variant.lang === "ko" ? {
        primaryPrompt: "주 서버 진행 상황을 알려 주세요.",
        primaryAnswer: "VPS 서버의 배포가 끝났습니다. 상태 점검도 통과했습니다.",
        primaryVoice: "주 서버 로그 확인",
        extraPrompt: "빌드 결과를 알려 주세요.",
        extraAnswer: "Build Box의 야간 빌드가 완료되었습니다. 테스트 결과도 모두 통과했습니다.",
        extraVoice: "빌드 서버 로그 확인",
        connected: "연결됨",
        reconnecting: /다시 연결|오프라인|연결 끊/,
      } : {
        primaryPrompt: "How did the deployment go?",
        primaryAnswer: "The VPS deployment is complete. The health checks passed.",
        primaryVoice: "check the production logs",
        extraPrompt: "How did the build go?",
        extraAnswer: "The overnight build finished on Build Box. All checks passed.",
        extraVoice: "check the build logs",
        connected: "connected",
        reconnecting: /reconnecting|offline|disconnected/i,
      };
      await mock(PRIMARY_BRIDGE_URL, "mock.voice", { transcript: phrase.primaryVoice });
      await mock(extra.url, "mock.voice", { transcript: phrase.extraVoice });
      await page.goto("/");
      // The initial HTML is English until the app mounts and applies the saved locale.
      await expect(page.getByTestId("sidebar")).toBeVisible({ timeout: 15_000 });
      const html = page.locator("html");
      await expect(html).toHaveAttribute("lang", variant.lang);
      await expect(html).toHaveAttribute("data-theme", variant.theme);
      await expect(html).toHaveAttribute("data-palette", variant.palette);
      expect(await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches)).toBe(variant.motion === "reduce");
      const resizer = page.getByTestId("sidebar-resizer");
      let nativeWidth = 248;
      if (variant.width === 180) {
        await resizer.press("Shift+ArrowLeft");
        await resizer.press("ArrowLeft");
        nativeWidth = Number(await resizer.getAttribute("aria-valuemin"));
        await expect(resizer).toHaveAttribute("aria-valuenow", String(nativeWidth));
        await expect.poll(async () => Math.round((await page.getByTestId("sidebar").boundingBox())!.width)).toBe(nativeWidth);
      }

      const primary = page.getByTestId("bot-kami");
      const secondary = page.getByTestId(`bot-${EXTRA.id}:kami`);
      const primaryServer = page.getByTestId("bot-server-primary");
      const extraServer = page.getByTestId(`bot-server-${EXTRA.id}`);
      const composer = page.getByTestId("composer");
      const mic = page.getByTestId("mic");
      await expect(primary).toHaveAttribute("aria-current", "true");
      await expect(secondary).toHaveCount(0);
      await expect(primaryServer).toHaveCount(0);
      const primaryBubble = await send(page, PRIMARY_BRIDGE_URL, phrase.primaryPrompt, phrase.primaryAnswer);
      await expect(mic).toBeEnabled();
      if (nativeWidth > variant.width) {
        await capture(page, scenario, `00-single-server-native-${nativeWidth}`);
        // Exercise the documented compact layout even when the resize handle clamps sooner.
        await page.addStyleTag({ content: `[data-testid="window"] { --side-w: ${variant.width}px !important; }` });
      }
      await expect.poll(async () => Math.round((await page.getByTestId("sidebar").boundingBox())!.width)).toBe(variant.width);
      await capture(page, scenario, "01-single-server");

      await mic.press("Enter");
      const notice = page.getByTestId("mic-notice");
      await expect(notice).toContainText(PRIMARY_LABEL);
      expect((await voiceState(page)).opened).toBe(0);
      await notice.getByTestId("mic-notice-continue").press("Enter");
      await expect(page.getByTestId("mic-recording")).toBeVisible();
      await composer.press("Enter");
      await expect(composer).toHaveValue(phrase.primaryVoice);
      expect(await calls(PRIMARY_BRIDGE_URL, "voice.transcribe")).toEqual([
        expect.objectContaining({ bot: "kami", data_base64: expect.any(String) }),
      ]);
      expect(await calls(extra.url, "voice.transcribe")).toEqual([]);
      // Consent and playback also belong to this exact bot's server.
      await primaryBubble.hover();
      await expect(primaryBubble.getByTestId("read-aloud")).toHaveAttribute("data-state", "idle");
      await primaryBubble.getByTestId("read-aloud").press("Enter");
      await expect(page.getByTestId("read-notice")).toContainText(PRIMARY_LABEL);
      await page.getByTestId("read-notice-continue").press("Enter");
      await expect(primaryBubble.getByTestId("read-aloud")).toHaveAttribute("data-state", "playing");
      await primaryBubble.getByTestId("read-aloud").press("Enter");
      await expect(primaryBubble.getByTestId("read-aloud")).toHaveAttribute("data-state", "idle");

      const machines = await settings(page);
      const add = machines.getByTestId("remote-add");
      await add.scrollIntoViewIfNeeded();
      await expect(add).toBeEnabled();
      await add.press("Enter");
      const card = page.getByTestId("peer-card");
      const host = card.getByTestId("peer-host");
      await expect(host).toBeFocused();
      await host.fill(EXTRA.host);
      await card.getByTestId("peer-label").fill(EXTRA.label);
      await card.getByTestId("peer-check").press("Enter");
      await expect(card.getByTestId("peer-bots")).toContainText("Kami");
      await capture(page, scenario, "02-settings-check");
      await card.getByTestId("peer-connect").press("Enter");
      await expect(card).toBeHidden();
      const status = machines.getByTestId(`remote-${EXTRA.id}`);
      await expect(status).toContainText(EXTRA.label);
      await expect(status).toContainText(phrase.connected);
      await add.evaluate((button) => button.scrollIntoView({ block: "center" }));
      await expect(add).toBeInViewport({ ratio: 1 });
      await expect(status).toBeInViewport();
      await capture(page, scenario, "03-settings-connected");
      await page.keyboard.press(`${await modKey(page)}+,`);

      await expect(primary).toBeVisible();
      await expect(secondary).toBeVisible();
      await expect(primaryServer).toContainText(PRIMARY_LABEL);
      await expect(primaryServer).toContainText(phrase.connected);
      await expect(extraServer).toContainText(EXTRA.label);
      await expect(extraServer).toContainText(phrase.connected);
      await secondary.press("Enter");
      await expect(secondary).toHaveAttribute("aria-current", "true");
      await expect(primaryBubble).toHaveCount(0);
      await expect(composer).toBeEmpty();
      const extraBubble = await send(page, extra.url, phrase.extraPrompt, phrase.extraAnswer);
      await expect(mic).toBeEnabled();
      await capture(page, scenario, "04-grouped-servers");

      await mic.press("Enter");
      await expect(notice).toContainText(EXTRA.label);
      expect((await voiceState(page)).opened).toBe(1);
      await capture(page, scenario, "05-mic-consent");
      await notice.getByTestId("mic-notice-continue").press("Enter");
      await expect(page.getByTestId("mic-recording")).toBeVisible();
      await expect(mic).toHaveAttribute("data-state", "recording");
      if (variant.motion === "reduce") {
        const duration = await mic.evaluate((el) => getComputedStyle(el).animationDuration);
        expect(parseFloat(duration)).toBeLessThanOrEqual(0.001);
      }
      await capture(page, scenario, "05-recording");
      await composer.press("Enter");
      await expect(composer).toHaveValue(phrase.extraVoice);
      expect(await calls(extra.url, "voice.transcribe")).toEqual([
        expect.objectContaining({ bot: "kami", data_base64: expect.any(String) }),
      ]);

      await extraBubble.hover();
      const reader = extraBubble.getByTestId("read-aloud");
      await expect(reader).toHaveAttribute("data-state", "idle");
      await reader.press("Enter");
      await expect(page.getByTestId("read-notice")).toContainText(EXTRA.label);
      await page.getByTestId("read-notice-continue").press("Enter");
      await expect(reader).toHaveAttribute("data-state", "playing");
      await capture(page, scenario, "06-reading-aloud");
      await reader.press("Enter");
      await expect(reader).toHaveAttribute("data-state", "idle");

      const call = page.getByTestId("voice-call");
      const callCard = page.getByTestId("voice-call-card");
      await call.press("Enter");
      await expect(callCard).toContainText(EXTRA.label);
      const chained = callCard.getByTestId("voice-mode-chained");
      const live = callCard.getByTestId("voice-mode-live");
      await expect(chained).toBeFocused();
      await chained.press("ArrowRight");
      await expect(live).toBeFocused();
      await expect(live).toHaveAttribute("aria-checked", "true");
      await expect(callCard.getByTestId("voice-call-start")).toBeDisabled();
      await live.press("ArrowLeft");
      await expect(chained).toBeFocused();
      await capture(page, scenario, "07-call-consent");
      await chained.press("Escape");
      await expect(callCard).toBeHidden();
      await expect(call).toBeFocused();
      expect((await voiceState(page)).opened).toBe(2);

      expect((await calls(PRIMARY_BRIDGE_URL, "chat.send")).map(({ bot, text }) => ({ bot, text }))).toEqual([
        { bot: "kami", text: phrase.primaryPrompt },
      ]);
      expect((await calls(extra.url, "chat.send")).map(({ bot, text }) => ({ bot, text }))).toEqual([
        { bot: "kami", text: phrase.extraPrompt },
      ]);
      expect(await calls(PRIMARY_BRIDGE_URL, "voice.speak")).toEqual([expect.objectContaining({ bot: "kami", text: phrase.primaryAnswer })]);
      expect(await calls(extra.url, "voice.speak")).toEqual([expect.objectContaining({ bot: "kami", text: phrase.extraAnswer })]);
      expect(await calls(extra.url, "voice.live_status")).toEqual([expect.objectContaining({ bot: "kami" })]);
      const primaryFrames = wire.filter((frame) => frame.url === PRIMARY_BRIDGE_URL);
      expect(primaryFrames.filter((frame) => frame.op === "peers.probe" || frame.op === "peers.attach")).toEqual([]);
      expect(JSON.stringify(primaryFrames)).not.toContain(EXTRA_TOKEN);

      await mic.press("Enter");
      await expect(page.getByTestId("mic-recording")).toBeVisible();
      // Lose the actual WebSocket, and then send the shell's SSH status event for that link.
      await extra.stop();
      await page.evaluate(({ id }) => {
        const state = (window as unknown as { __omherPeerState: (id: string, patch: Partial<PeerStatus>) => void }).__omherPeerState;
        state(id, { state: "reconnecting", kind: "dropped", url: undefined, attempt: 1 });
      }, EXTRA);
      await expect(secondary).toBeVisible();
      await expect(page.getByTestId("mic-recording")).toHaveCount(0);
      await expect.poll(async () => (await voiceState(page)).live).toBe(0);
      await expect(page.getByTestId("mic-error")).toBeVisible();
      await expect(extraServer).toContainText(phrase.reconnecting);
      await expect(primaryServer).toContainText(phrase.connected);
      await capture(page, scenario, "08-tunnel-dropped");
      await composer.press("Enter");

      await primary.press("Enter");
      await expect(primaryBubble).toBeVisible();
      await expect(extraBubble).toHaveCount(0);
      await expect(composer).toHaveValue(phrase.primaryVoice);
      await expect(mic).toBeEnabled();
      await expect(page.getByTestId("bridge-gate")).toHaveCount(0);
      expect(await calls(PRIMARY_BRIDGE_URL, "chat.send")).toHaveLength(1);
      expect(await calls(PRIMARY_BRIDGE_URL, "voice.transcribe")).toHaveLength(1);
      await extraServer.getByRole("button").press("Enter");
      await expect(status).toHaveAttribute("data-state", "reconnecting");

      if (SHOTS) {
        await writeFile(join(SHOTS, `${scenario}.json`), JSON.stringify({
          ...variant,
          nativeSidebarWidth: nativeWidth,
          sidebarCssOverride: nativeWidth !== variant.width,
          microphone: "instrumented browser APIs",
          bridge: "two independent loopback mock bridge processes",
          keyboard: "sidebar sizing at 180px, chat send, voice activation, call mode arrows and Escape",
        }, null, 2) + "\n");
      }
    } finally {
      await mock(PRIMARY_BRIDGE_URL, "mock.reset");
    }
  });
}

test("a saved server streams dictation and runs a Chained call through its own connection", async ({ page, extra }) => {
  await mock(PRIMARY_BRIDGE_URL, "mock.reset");
  try {
    await stubRemoteGate(page, { mode: "remote", host: "demo@vps", label: PRIMARY_LABEL });
    await setPeerUrl(page, extra.url);
    await fakeVoice(page, { pcm: true });
    await page.addInitScript((server) => {
      localStorage.setItem("omher.mockRemotePeers", JSON.stringify([server]));
      localStorage.setItem("omher.roster", JSON.stringify(["kami", `${server.id}:kami`]));
    }, EXTRA);
    await mock(extra.url, "mock.voice", { info: { mode: "gpt-live", stt: { enabled: true, provider: "local", where: "local", streaming: true } } });
    await page.goto("/");
    await page.getByTestId(`bot-${EXTRA.id}:kami`).click();
    await page.getByTestId("mic").click();
    await page.getByTestId("mic-notice-continue").click();
    await expect.poll(() => calls(extra.url, "voice.stt.chunk")).not.toHaveLength(0);

    // Both bridges can emit the same stream id. Only the selected server's event belongs to this microphone.
    const partial = page.getByTestId("mic-partial");
    const event = { event: "voice.stt.partial", bot: "kami", stream_id: "mock-stt-1" };
    await mock(PRIMARY_BRIDGE_URL, "mock.emit", { events: [{ ...event, text: "primary stream" }] });
    await expect(partial).toBeHidden();
    await mock(extra.url, "mock.emit", { events: [{ ...event, text: "build stream" }] });
    await expect(partial).toHaveText("build stream");

    const composer = page.getByTestId("composer");
    await composer.press("Enter");
    await expect.poll(() => calls(extra.url, "voice.stt.stop")).toEqual([expect.objectContaining({ bot: "kami", stream_id: "mock-stt-1" })]);
    await mock(extra.url, "mock.emit", { events: [{ ...event, event: "voice.stt.final", transcript: "build dictation", provider: "local" }] });
    await expect(composer).toHaveValue("build dictation");
    expect(await calls(PRIMARY_BRIDGE_URL, "voice.stt.start")).toEqual([]);
    expect(await calls(PRIMARY_BRIDGE_URL, "chat.send")).toEqual([]);
    expect(await calls(extra.url, "chat.send")).toEqual([]);

    await page.getByTestId("voice-call").click();
    await expect(page.getByTestId("voice-call-card")).toContainText(EXTRA.label);
    await page.getByTestId("voice-mode-chained").click();
    await page.getByTestId("voice-call-start").click();
    await expect(page.getByTestId("voice-call-strip")).toHaveAttribute("data-engine", "chained");
    await expect(page.getByTestId("voice-call-status")).toHaveText("Listening");
    await expect.poll(() => calls(extra.url, "voice.set_mode")).toEqual([expect.objectContaining({ bot: "kami", mode: "chained" })]);
    expect(await calls(PRIMARY_BRIDGE_URL, "voice.set_mode")).toEqual([]);
    await extra.stop();
    await expect(page.getByTestId("voice-call-strip")).toBeHidden();
    await expect(page.getByTestId("voice-call-error")).toBeVisible();
    await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  } finally {
    await mock(PRIMARY_BRIDGE_URL, "mock.reset");
  }
});
