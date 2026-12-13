import type { Page } from "@playwright/test";
import { capture, expect, test, type Bridge } from "./fixtures";

const publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIP6nB8KbEkg77Rcf1Xu9IUqtBKGHlmllppELiJfQXQE/ omher-mobile";
const pinned = "SHA256:RRp9off4zO2glW1wZ5iOZdv7x/4OkJZRNC+3p/9nBlA";
// The exact rejection text of the Android shell (src-tauri/src/phone/identity.rs).
const androidRefusal = "Allow local network access for omher in Android Settings to reach this server.";
const unreachable = "Could not reach the SSH server.";
const userAgents = {
  android: "Mozilla/5.0 (Linux; Android 17; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Mobile Safari/537.36",
  ios: "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
};

const cases = [
  { lang: "en", theme: "dark", width: 390, height: 844, android: "Settings › Apps › omher › Permissions › Nearby devices",
    ios: "Settings › Privacy & Security › Local Network", keyCheck: "Could not verify the host key." },
  { lang: "ko", theme: "light", width: 360, height: 800, android: "설정 › 앱 › omher › 권한 › 근처 기기",
    ios: "설정 › 개인정보 보호 및 보안 › 로컬 네트워크", keyCheck: "호스트 키를 확인할 수 없습니다." },
  { lang: "ja", theme: "dark", width: 390, height: 844, android: "設定 › アプリ › omher › 権限 › 付近のデバイス",
    ios: "設定 › プライバシーとセキュリティ › ローカルネットワーク", keyCheck: "ホスト鍵を確認できませんでした。" },
  { lang: "zh", theme: "light", width: 820, height: 1080, android: "设置 › 应用 › omher › 权限 › 附近的设备",
    ios: "设置 › 隐私与安全性 › 本地网络", keyCheck: "无法验证主机密钥。" },
] as const;

type Fault = { probe?: string; connect?: string };

async function nativeShell(page: Page, bridge: Bridge, platform: keyof typeof userAgents, lang: string) {
  await page.addInitScript(({ forward, pinned, publicKey, ua, lang }) => {
    Object.defineProperty(navigator, "userAgent", { configurable: true, value: ua });
    localStorage.setItem("omher.mobile.lang", lang);
    const calls: unknown[][] = [];
    const fault: { probe?: string; connect?: string } = {};
    Object.assign(window, {
      lanCalls: calls,
      lanFault: fault,
      __OMHER_MOBILE_TUNNELS__: {
        publicKey: async () => publicKey,
        // Tauri rejects a failed command with the native error string.
        fingerprint: async (host: string, port: number) => {
          calls.push(["fingerprint", host, port]);
          if (fault.probe) throw fault.probe;
          return pinned;
        },
        connect: async (server: { host: string; pinned: string }) => {
          calls.push(["connect", server.host, server.pinned]);
          if (fault.connect) throw fault.connect;
          return forward;
        },
        disconnect: async (id: string) => { calls.push(["disconnect", id]); },
      },
    });
  }, { forward: { port: bridge.port, token: bridge.token }, pinned, publicKey, ua: userAgents[platform], lang });
}

const fault = (page: Page, next: Fault) => page.evaluate((next) => Object.assign(Reflect.get(window, "lanFault"), next), next);
const calls = (page: Page, op: string) =>
  page.evaluate((op) => (Reflect.get(window, "lanCalls") as unknown[][]).filter(([name]) => name === op), op);

async function enterServer(page: Page, host: string) {
  await page.getByTestId("add-server").first().click();
  await page.getByTestId("server-label").fill("Home NAS");
  await page.getByTestId("server-host").fill(host);
  await page.getByTestId("server-user").fill("operator");
  await expect(page.getByTestId("ssh-public-key")).toHaveValue(publicKey);
}

async function open(page: Page, { lang, theme, width, height }: (typeof cases)[number]) {
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ colorScheme: theme });
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", lang === "zh" ? "zh-CN" : lang);
}

for (const view of cases) {
  const name = `${view.lang}-${view.theme}-${view.width}`;

  test(`${name} Android local network refusal on host check and reconnect keeps the pinned key`, async ({ page, bridges }) => {
    await nativeShell(page, bridges.north, "android", view.lang);
    await open(page, view);
    await enterServer(page, "192.168.1.20");
    await fault(page, { probe: androidRefusal });
    await page.getByTestId("server-connect").click();
    const alert = page.locator(".server-form [role=alert]");
    await expect(alert).toContainText(view.android);
    await expect(alert).not.toContainText(view.keyCheck);
    await expect(page.getByTestId("ssh-fingerprint")).toHaveCount(0);
    expect(await calls(page, "connect")).toEqual([]);
    await capture(page, `${name}-lan-denied-check`);

    // Allowing access in Settings lets the same check continue to fingerprint confirmation.
    await fault(page, { probe: undefined });
    await page.getByTestId("server-connect").click();
    await expect(page.getByTestId("ssh-fingerprint")).toContainText(pinned);
    await expect(alert).toHaveCount(0);
    await page.getByTestId("ssh-trust").click();
    await expect.poll(() => bridges.north.calls("bots.list")).toHaveLength(1);

    await page.getByTestId("tab-settings").click();
    await page.getByTestId("server-disconnect").click();
    await fault(page, { connect: androidRefusal });
    await page.getByTestId("server-reconnect").click();
    const status = page.locator(".error[role=status]");
    await expect(status).toContainText(view.android);
    await expect(page.getByTestId("ssh-trust")).toHaveCount(0);
    await capture(page, `${name}-lan-denied-reconnect`);

    await fault(page, { connect: undefined });
    await page.getByTestId("server-reconnect").click();
    await expect.poll(() => bridges.north.calls("bots.list")).toHaveLength(2);
    await expect(status).toHaveCount(0);
    // Every attempt used the confirmed fingerprint; the refusal never asked for a new one.
    expect(await calls(page, "connect")).toEqual([
      ["connect", "192.168.1.20", pinned], ["connect", "192.168.1.20", pinned], ["connect", "192.168.1.20", pinned],
    ]);
    expect(await calls(page, "fingerprint")).toHaveLength(2);
  });

  test(`${name} iOS unreachable LAN host gets a conditional Local Network hint`, async ({ page, bridges }) => {
    await nativeShell(page, bridges.north, "ios", view.lang);
    await open(page, view);
    await enterServer(page, "nas.local");
    await fault(page, { probe: unreachable });
    await page.getByTestId("server-connect").click();
    const alert = page.locator(".server-form [role=alert]");
    await expect(alert).toContainText(view.ios);
    await expect(alert).not.toContainText(view.android);
    await expect(page.getByTestId("ssh-fingerprint")).toHaveCount(0);
    await capture(page, `${name}-lan-hint-check`);

    // The hint never skips host trust: the fingerprint is still confirmed before connecting.
    await fault(page, { probe: undefined, connect: unreachable });
    await page.getByTestId("server-connect").click();
    await expect(page.getByTestId("ssh-fingerprint")).toContainText(pinned);
    await page.getByTestId("ssh-trust").click();
    await expect(alert).toContainText(view.ios);
    await expect(page.getByTestId("ssh-fingerprint")).toContainText(pinned);
    await capture(page, `${name}-lan-hint-trust`);

    await fault(page, { connect: undefined });
    await page.getByTestId("ssh-trust").click();
    await expect.poll(() => bridges.north.calls("bots.list")).toHaveLength(1);
    expect(await calls(page, "connect")).toEqual([["connect", "nas.local", pinned], ["connect", "nas.local", pinned]]);
  });
}

test("iOS keeps the plain host check message for a public address and for non-network failures", async ({ page, bridges }) => {
  const view = cases[0];
  await nativeShell(page, bridges.north, "ios", view.lang);
  await open(page, view);
  await enterServer(page, "203.0.113.9");
  await fault(page, { probe: unreachable });
  await page.getByTestId("server-connect").click();
  const alert = page.locator(".server-form [role=alert]");
  await expect(alert).toContainText(view.keyCheck);
  await expect(alert).not.toContainText(view.ios);

  await page.getByTestId("server-host").fill("192.168.1.20");
  await fault(page, { probe: "Could not establish a secure SSH connection." });
  await page.getByTestId("server-connect").click();
  await expect(alert).toContainText(view.keyCheck);
  await expect(alert).not.toContainText(view.ios);
});

test("Android keeps the plain host check message when it could not query local network access", async ({ page, bridges }) => {
  const view = cases[0];
  await nativeShell(page, bridges.north, "android", view.lang);
  await open(page, view);
  await enterServer(page, "192.168.1.20");
  await fault(page, { probe: "Could not check Android local network access" });
  await page.getByTestId("server-connect").click();
  const alert = page.locator(".server-form [role=alert]");
  await expect(alert).toContainText(view.keyCheck);
  await expect(alert).not.toContainText(view.android);
});
