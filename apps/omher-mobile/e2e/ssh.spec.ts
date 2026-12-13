import type { Page } from "@playwright/test";
import { fakeVoice, voiceState } from "../../omher/e2e/voice-harness";
import { capture, expect, test } from "./fixtures";

const publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIP6nB8KbEkg77Rcf1Xu9IUqtBKGHlmllppELiJfQXQE/ omher-mobile";
const pinned = "SHA256:RRp9off4zO2glW1wZ5iOZdv7x/4OkJZRNC+3p/9nBlA";

async function enterSshServer(page: Page) {
  await page.getByTestId("add-server").click();
  await page.getByTestId("server-label").fill("North server");
  await page.getByTestId("server-host").fill("north.example.test");
  await page.getByTestId("server-user").fill("operator");
  await expect(page.getByTestId("server-port")).toHaveValue("22");
  await expect(page.getByTestId("ssh-public-key")).toHaveValue(publicKey);
}

test("SSH setup waits for host trust and reconnects using the pinned fingerprint", async ({ page, bridges }) => {
  const { port, token } = bridges.north;
  await page.addInitScript(({ forward, pinned, publicKey }) => {
    const calls: unknown[][] = [];
    Object.assign(window, {
      sshFixtureCalls: calls,
      __OMHER_MOBILE_TUNNELS__: {
        publicKey: async () => {
          calls.push(["publicKey"]);
          return publicKey;
        },
        fingerprint: async (host: string, port: number) => {
          calls.push(["fingerprint", host, port]);
          return pinned;
        },
        connect: async (server: { pinned: string }) => {
          calls.push(["connect", server]);
          if (server.pinned !== pinned || Reflect.get(window, "rotatedKey")) {
            throw new Error("The SSH host key changed. Verify the server's identity before reconnecting.");
          }
          return forward;
        },
        disconnect: async (id: string) => { calls.push(["disconnect", id]); },
      },
    });
  }, { forward: { port, token }, pinned, publicKey });
  const sshCalls = () => page.evaluate(() => Reflect.get(window, "sshFixtureCalls") as unknown[][]);

  await page.goto("/");
  await enterSshServer(page);
  await capture(page, "en-dark-390-ssh-setup");

  await page.getByTestId("server-connect").click();
  await expect(page.getByTestId("ssh-fingerprint")).toContainText(pinned);
  await expect(page.getByTestId("ssh-trust")).toBeVisible();
  expect(await sshCalls()).toContainEqual(["fingerprint", "north.example.test", 22]);
  expect((await sshCalls()).filter(([op]) => op === "connect")).toEqual([]);
  expect(await bridges.north.calls("bots.list")).toEqual([]);
  await capture(page, "en-dark-390-ssh-trust");

  await page.getByTestId("ssh-trust").click();
  await expect.poll(() => bridges.north.calls("bots.list")).not.toHaveLength(0);
  const expectedServer = expect.objectContaining({ id: expect.any(String), host: "north.example.test", port: 22, user: "operator", pinned });
  expect((await sshCalls()).filter(([op]) => op === "connect")).toEqual([["connect", expectedServer]]);

  await page.getByTestId("tab-settings").click();
  await page.getByTestId("server-disconnect").click();
  await expect.poll(sshCalls).toContainEqual(["disconnect", expect.any(String)]);
  await expect(page.getByTestId("server-reconnect")).toBeVisible();
  await page.getByTestId("server-reconnect").click();
  await expect.poll(() => bridges.north.calls("bots.list")).toHaveLength(2);
  expect((await sshCalls()).filter(([op]) => op === "connect")).toEqual([
    ["connect", expectedServer], ["connect", expectedServer],
  ]);
  await expect(page.getByTestId("ssh-trust")).toHaveCount(0);
  const saved = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(saved).toContain(pinned);
  expect(saved).not.toContain(token);
  await page.getByTestId("server-disconnect").click();
  await page.evaluate(() => Reflect.set(window, "rotatedKey", true));
  await page.getByTestId("server-reconnect").click();
  await expect(page.getByText(/The SSH host key changed/)).toBeVisible();
  await expect(page.getByTestId("ssh-trust")).toHaveCount(0);
  expect(await bridges.north.calls("bots.list")).toHaveLength(2);
  expect((await sshCalls()).filter(([op]) => op === "fingerprint")).toHaveLength(1);
  expect(await page.evaluate(() => localStorage.getItem("omher.mobile.servers"))).toContain(pinned);
  await capture(page, "en-dark-390-ssh-key-changed");
});

test("foreground Siri shortcuts navigate and open voice settings with no audio capture", async ({ page, bridges }) => {
  const { port, token } = bridges.north;
  await bridges.north.call("mock.clearHistory", { bot: "kami" });
  await fakeVoice(page);
  await page.addInitScript(({ forward, pinned, publicKey }) => {
    Object.defineProperty(navigator, "userAgent", { configurable: true, value: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)" });
    const state = { pending: null as "bots" | "voice" | null, delivered: [] as string[] };
    Object.assign(window, {
      mobileIntent: state,
      __TAURI_INTERNALS__: {
        invoke: async (command: string) => {
          if (command !== "mobile_take_shortcut") throw new Error(`Unexpected native command: ${command}`);
          const shortcut = state.pending;
          state.pending = null;
          if (shortcut) state.delivered.push(shortcut);
          return shortcut;
        },
      },
      __OMHER_MOBILE_TUNNELS__: {
        publicKey: async () => publicKey,
        fingerprint: async () => pinned,
        connect: async () => forward,
        disconnect: async () => {},
      },
    });
  }, { forward: { port, token }, pinned, publicKey });

  await page.goto("/");
  await enterSshServer(page);
  await page.getByTestId("server-connect").click();
  await page.getByTestId("ssh-trust").click();
  await page.getByTestId("bot-row").and(page.locator('[data-bot="kami"]')).click();
  await expect(page.getByTestId("voice-call-mode")).toBeVisible();
  await page.evaluate(() => {
    Reflect.get(window, "mobileIntent").pending = "voice";
    window.dispatchEvent(new Event("focus"));
  });
  const selectVoiceBot = page.getByRole("button", { name: "Select a bot to open voice settings." });
  await expect(selectVoiceBot).toBeVisible();
  await expect(page.getByTestId("chat-pane")).toBeVisible();
  await selectVoiceBot.click();
  await page.waitForFunction(() => !history.state?.mobileChat);
  await expect(page.getByText("Select a bot to open voice settings.")).toBeVisible();
  await page.getByTestId("bot-row").and(page.locator('[data-bot="kami"]')).click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  expect((await voiceState(page)).opened).toBe(0);
  expect(await bridges.north.calls("voice.live_session")).toEqual([]);
  await capture(page, "en-dark-390-siri-voice-settings");

  await page.evaluate(() => {
    Reflect.get(window, "mobileIntent").pending = "bots";
    window.dispatchEvent(new Event("focus"));
  });
  await page.getByRole("button", { name: "Open Bots", exact: true }).click();
  await expect(page.getByTestId("tab-bots")).toBeVisible();
  await expect(page.getByTestId("chat-pane")).toHaveCount(0);
  expect(await page.evaluate(() => Reflect.get(window, "mobileIntent").delivered)).toEqual(["voice", "bots"]);
  expect((await voiceState(page)).opened).toBe(0);
});

test("a dropped foreground tunnel reconnects with the original pin and keeps the draft unsent", async ({ page, bridges }) => {
  // Each native tunnel gets a new loopback endpoint, even for the same SSH account.
  const endpoints = [bridges.north, bridges.south].map(({ port, token }) => ({ port, token }));
  await page.addInitScript(({ endpoints, pinned, publicKey }) => {
    const attempts: unknown[] = [];
    let probes = 0;
    Object.assign(window, {
      sshAttempts: attempts,
      __OMHER_MOBILE_TUNNELS__: {
        publicKey: async () => publicKey,
        fingerprint: async () => {
          if (++probes > 1) throw new Error("Unexpected trust prompt");
          return pinned;
        },
        connect: async (server: { pinned: string }) => {
          attempts.push(server);
          if (server.pinned !== pinned || attempts.length > endpoints.length) throw new Error("Unexpected connection");
          return endpoints[attempts.length - 1];
        },
        disconnect: async () => {},
      },
    });
  }, { endpoints, pinned, publicKey });

  await page.goto("/");
  await enterSshServer(page);
  await page.getByTestId("server-connect").click();
  await page.getByTestId("ssh-trust").click();
  await page.locator('[data-bot="kami"]').click();
  const input = page.getByTestId("chat-input");
  const send = page.getByTestId("chat-send");
  await input.fill("Review before sending");
  await expect(send).toBeEnabled();
  await bridges.north.stop();
  await expect.poll(() => bridges.south.calls("bots.list"), { timeout: 15_000 }).toHaveLength(1);
  await expect(send).toBeEnabled();
  await expect(input).toHaveValue("Review before sending");
  const attempts = await page.evaluate(() => Reflect.get(window, "sshAttempts"));
  expect(attempts).toHaveLength(2);
  expect(attempts[1]).toEqual(attempts[0]);
  expect(attempts[1]).toMatchObject({ user: "operator", host: "north.example.test", pinned });
  expect(await bridges.south.calls("chat.send")).toEqual([]);
  await send.click();
  await expect.poll(() => bridges.south.calls("chat.send")).toEqual([
    expect.objectContaining({ bot: "kami", text: "Review before sending" }),
  ]);
});
