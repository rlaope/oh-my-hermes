import type { Page } from "@playwright/test";
import { fakeVoice, voiceState } from "../../omher/e2e/voice-harness";
import { capture, expect, test, type Bridge } from "./fixtures";
import type { UpdateState } from "../src/appUpdates";

const pinned = "SHA256:RRp9off4zO2glW1wZ5iOZdv7x/4OkJZRNC+3p/9nBlA";
const publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIP6nB8KbEkg77Rcf1Xu9IUqtBKGHlmllppELiJfQXQE/ omher-mobile";

async function installMocks(
  page: Page,
  {
    initialState,
    forward,
    theme,
    language,
    dismissed,
    nextCheckState,
    installResult,
    settingsResult,
  }: {
    initialState: UpdateState;
    forward?: { port: number; token: string };
    theme?: "dark" | "light";
    language?: "en" | "ko" | "ja" | "zh";
    dismissed?: string;
    nextCheckState?: UpdateState;
    installResult?: UpdateState;
    settingsResult?: UpdateState;
  },
) {
  await page.addInitScript(
    ({ initialState, forward, pinned, publicKey, theme, language, dismissed, nextCheckState, installResult, settingsResult }) => {
      if (theme) localStorage.setItem("omher.mobile.theme", theme);
      if (language) localStorage.setItem("omher.mobile.lang", language);
      if (dismissed) localStorage.setItem("omher-mobile.update.dismissed", dismissed);
      if (forward) {
        localStorage.setItem(
          "omher.mobile.servers",
          JSON.stringify([
            {
              kind: "ssh",
              id: "north-srv",
              label: "North server",
              host: "north.example.test",
              port: 22,
              user: "operator",
              pinned,
            },
          ]),
        );
        Object.assign(window, {
          __OMHER_MOBILE_TUNNELS__: {
            publicKey: async () => publicKey,
            fingerprint: async () => pinned,
            connect: async () => forward,
            disconnect: async () => {},
          },
        });
      }

      let current: UpdateState = initialState;
      const calls: string[] = [];
      Object.assign(window, {
        updateFixtureCalls: calls,
        setUpdateFixtureState(next: UpdateState) {
          current = next;
        },
        __OMHER_MOBILE_UPDATES__: {
          async state() {
            calls.push("state");
            return current;
          },
          async check() {
            calls.push("check");
            if (nextCheckState) current = nextCheckState;
            return current;
          },
          async install() {
            calls.push("install");
            if (installResult) current = installResult;
            return current;
          },
          async openInstallSettings() {
            calls.push("openInstallSettings");
            if (settingsResult) current = settingsResult;
            return current;
          },
        },
      });
    },
    { initialState, forward, pinned, publicKey, theme, language, dismissed, nextCheckState, installResult, settingsResult },
  );
}

async function connectPopulatedServer(page: Page, bridge: Bridge) {
  await page.getByTestId("tab-bots").click();
  const reconnect = page.locator(".group-reconnect").first();
  if (await reconnect.isVisible()) await reconnect.click();
  await expect(page.getByTestId("bot-row").first()).toBeVisible();
  await expect.poll(() => bridge.calls("bots.list")).not.toHaveLength(0);
}

async function triggerVisibilitySync(page: Page) {
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.waitForTimeout(25);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

test("hides update UI completely when updater bridge is absent (desktop/iOS/browser)", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("tab-settings").click();
  await expect(page.getByTestId("setting-theme")).toBeVisible();
  await expect(page.getByTestId("update-section")).toHaveCount(0);
  await expect(page.getByTestId("update-notice")).toHaveCount(0);
});

test("renders all 6 updater states in Settings and handles manual checks", async ({ page }) => {
  const checkedAt = Date.UTC(2026, 11, 14, 3, 15, 0);
  await installMocks(page, {
    initialState: { kind: "idle", current: "0.1.0-u000010", checkedAt },
    nextCheckState: { kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 18_400_000 },
  });
  await page.goto("/");
  await page.getByTestId("tab-settings").click();

  await expect(page.getByTestId("update-section")).toBeVisible();
  await expect(page.getByTestId("update-section")).toContainText("0.1.0-u000010");
  await expect(page.getByTestId("update-status")).toContainText("Up to date");
  await expect(page.getByTestId("update-action")).toHaveText("Check now");

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "checking", current: "0.1.0-u000010" }));
  await triggerVisibilitySync(page);
  await expect(page.getByTestId("update-status")).toHaveText("Checking…");
  await expect(page.getByTestId("update-action")).toBeDisabled();

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "downloading", current: "0.1.0-u000010", version: "0.1.0-u000011", percent: 62 }));
  await triggerVisibilitySync(page);
  await expect(page.getByTestId("update-status")).toContainText("Downloading 0.1.0-u000011… 62%");
  await expect(page.getByTestId("update-action")).toHaveCount(0);

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "failed", current: "0.1.0-u000010", reason: "network" }));
  await triggerVisibilitySync(page);
  await expect(page.getByTestId("update-status")).toHaveText("Could not check for updates.");
  await expect(page.getByTestId("update-action")).toHaveText("Try again");

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "failed", current: "0.1.0-u000010", reason: "storage" }));
  await triggerVisibilitySync(page);
  await expect(page.getByTestId("update-status")).toHaveText("Not enough storage for the update.");

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "failed", current: "0.1.0-u000010", reason: "verify" }));
  await triggerVisibilitySync(page);
  await expect(page.getByTestId("update-status")).toHaveText("The download could not be verified and was deleted.");

  await page.getByTestId("update-action").click();
  await expect(page.getByTestId("update-status")).toHaveText("omher 0.1.0-u000011 is ready to install");
  await expect(page.getByTestId("update-action")).toHaveText("Install");
});

test("notice dismissal is version-scoped, hidden on Settings/calls/keyboard, and install requires explicit confirm", async ({ page, bridges }) => {
  await fakeVoice(page, { pcm: true });
  await bridges.north.call("mock.clearHistory", { bot: "kami" });
  await installMocks(page, {
    forward: { port: bridges.north.port, token: bridges.north.token },
    initialState: { kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 15_700_000 },
    installResult: { kind: "needsPermission", current: "0.1.0-u000010", version: "0.1.0-u000011" },
  });
  await page.goto("/");
  await connectPopulatedServer(page, bridges.north);

  const notice = page.getByTestId("update-notice");
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("omher 0.1.0-u000011 is ready");

  // Visible on Activity and Needs, hidden on Settings.
  await page.getByTestId("tab-activity").click();
  await expect(notice).toBeVisible();
  await page.getByTestId("tab-needs").click();
  await expect(notice).toBeVisible();
  await page.getByTestId("tab-settings").click();
  await expect(notice).toHaveCount(0);

  // Hidden while keyboard is open on Bots.
  await page.getByTestId("tab-bots").click();
  await expect(notice).toBeVisible();
  await page.evaluate(() => { document.documentElement.dataset.keyboard = "1"; });
  await expect(notice).toBeHidden();
  await page.evaluate(() => { delete document.documentElement.dataset.keyboard; });
  await expect(notice).toBeVisible();

  // Hidden while voice mode sheet is open or during an active call (tablet split-view keeps list column visible).
  await page.setViewportSize({ width: 820, height: 1180 });
  await page.getByTestId("bot-row").first().click();
  await expect(page.getByTestId("voice-call")).toBeVisible();
  await page.getByTestId("voice-call").click();
  await expect(page.getByTestId("voice-call-card")).toBeVisible();
  await expect(notice).toBeHidden();
  await page.getByTestId("voice-mode-chained").click();
  await page.getByTestId("voice-call-start").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(1);
  await expect(notice).toBeHidden();
  await page.getByTestId("tab-activity").click();
  await expect(page.getByTestId("in-call-indicator")).toBeVisible();
  await expect(notice).toBeHidden();
  await page.getByTestId("in-call-end").click();
  await expect.poll(async () => (await voiceState(page)).live).toBe(0);
  await expect(notice).toBeVisible();
  await page.getByTestId("tab-bots").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("chat-back").click();
  await expect(notice).toBeVisible();

  // Later dismisses 0.1.0-u000011 across reloads; a newer version re-surfaces the notice.
  await page.getByTestId("update-notice-later").click();
  await expect(notice).toHaveCount(0);
  await page.reload();
  await connectPopulatedServer(page, bridges.north);
  await expect(notice).toHaveCount(0);

  await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000012", bytes: 16_200_000 }));
  await triggerVisibilitySync(page);
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("0.1.0-u000012");

  // Cancel makes zero install calls.
  await page.getByTestId("update-notice-install").click();
  const dialog = page.getByTestId("update-confirm");
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("The download was verified (16.2 MB).");
  await expect(dialog).toContainText("Android will ask you to confirm. omher will close; calls end and unsent drafts are lost.");
  await page.getByTestId("update-confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  expect(await page.evaluate(() => Reflect.get(window, "updateFixtureCalls") as string[])).not.toContain("install");

  // Confirm calls install exactly once; needsPermission transitions dialog to Open settings.
  await page.getByTestId("update-notice-install").click();
  await page.getByTestId("update-confirm-install").click();
  await expect.poll(() => page.evaluate(() => (Reflect.get(window, "updateFixtureCalls") as string[]).filter((c) => c === "install").length)).toBe(1);
  await expect(page.getByTestId("update-confirm-settings")).toBeVisible();
  await page.getByTestId("update-confirm-settings").click();
  await expect.poll(() => page.evaluate(() => (Reflect.get(window, "updateFixtureCalls") as string[]).filter((c) => c === "openInstallSettings").length)).toBe(1);
});

test("visual layout matrix across phone/tablet sizes, themes, and languages", async ({ context, bridges }) => {
  await bridges.north.call("mock.clearHistory", { bot: "kami" });
  const viewports = [
    { name: "360", width: 360, height: 740 },
    { name: "412", width: 412, height: 915 },
    { name: "820", width: 820, height: 1180 },
  ] as const;

  for (const theme of ["dark", "light"] as const) {
    for (const vp of viewports) {
      const page = await context.newPage();
      try {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await installMocks(page, {
          forward: { port: bridges.north.port, token: bridges.north.token },
          theme,
          language: "en",
          initialState: { kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 15_700_000 },
          installResult: { kind: "needsPermission", current: "0.1.0-u000010", version: "0.1.0-u000011" },
        });
        await page.goto("/");
        await connectPopulatedServer(page, bridges.north);

        const noticeBox = await page.getByTestId("update-notice").boundingBox();
        const firstAvatarBox = await page.locator(".bot-row .bot-avatar").first().boundingBox();
        const headerBox = await page.locator(".main-header").boundingBox();
        const installBtnBox = await page.getByTestId("update-notice-install").boundingBox();
        const laterBtnBox = await page.getByTestId("update-notice-later").boundingBox();
        expect(noticeBox && firstAvatarBox && headerBox && installBtnBox && laterBtnBox).toBeTruthy();
        expect(noticeBox!.y).toBeGreaterThanOrEqual(headerBox!.y + headerBox!.height - 1);
        expect(noticeBox!.y + noticeBox!.height).toBeLessThanOrEqual(firstAvatarBox!.y + 1);
        expect(installBtnBox!.height).toBeGreaterThanOrEqual(44);
        expect(laterBtnBox!.height).toBeGreaterThanOrEqual(44);
        expect(Math.abs(installBtnBox!.y - laterBtnBox!.y)).toBeLessThanOrEqual(2);
        if (vp.width >= 768) {
          const mainViewBox = await page.locator(".main-view").boundingBox();
          expect(noticeBox!.x + noticeBox!.width).toBeLessThanOrEqual(mainViewBox!.x + mainViewBox!.width + 1);
        }
        await capture(page, `en-${theme}-${vp.name}-bots-ready`);

        await page.getByTestId("update-notice-install").click();
        await expect(page.getByTestId("update-confirm")).toBeVisible();
        const cancelBox = await page.getByTestId("update-confirm-cancel").boundingBox();
        const confirmBox = await page.getByTestId("update-confirm-install").boundingBox();
        expect(cancelBox!.x).toBeLessThan(confirmBox!.x);
        await capture(page, `en-${theme}-${vp.name}-confirm`);
        if (vp.name === "360") {
          await page.getByTestId("update-confirm-install").click();
          await expect(page.getByTestId("update-confirm-settings")).toBeVisible();
          await capture(page, `en-${theme}-${vp.name}-needs-permission-dialog`);
          await page.getByTestId("update-confirm-cancel").click();
          await page.evaluate(() => Reflect.get(window, "setUpdateFixtureState")({ kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 15_700_000 }));
          await triggerVisibilitySync(page);
        } else {
          await page.getByTestId("update-confirm-cancel").click();
        }

        await page.getByTestId("tab-settings").click();
        const states: [string, UpdateState][] = [
          ["idle", { kind: "idle", current: "0.1.0-u000010", checkedAt: Date.UTC(2026, 11, 14, 3, 15, 0) }],
          ["checking", { kind: "checking", current: "0.1.0-u000010" }],
          ["downloading", { kind: "downloading", current: "0.1.0-u000010", version: "0.1.0-u000011", percent: 48 }],
          ["ready", { kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 15_700_000 }],
          ["needsPermission", { kind: "needsPermission", current: "0.1.0-u000010", version: "0.1.0-u000011" }],
          ["verifyFailed", { kind: "failed", current: "0.1.0-u000010", reason: "verify" }],
        ];
        for (const [slug, st] of states) {
          await page.evaluate((next) => Reflect.get(window, "setUpdateFixtureState")(next), st);
          await triggerVisibilitySync(page);
          await expect(page.getByTestId("update-section")).toBeVisible();
          await capture(page, `en-${theme}-${vp.name}-settings-${slug}`);
        }
      } finally {
        await page.close();
      }
    }
  }

  const installLabels = { en: "Install", ko: "설치", ja: "インストール", zh: "安装" } as const;
  for (const language of ["en", "ko", "ja", "zh"] as const) {
    const page = await context.newPage();
    try {
      await page.setViewportSize({ width: 360, height: 740 });
      await installMocks(page, {
        forward: { port: bridges.north.port, token: bridges.north.token },
        theme: "dark",
        language,
        initialState: { kind: "ready", current: "0.1.0-u000010", version: "0.1.0-u000011", bytes: 15_700_000 },
      });
      await page.goto("/");
      await connectPopulatedServer(page, bridges.north);
      await expect(page.getByTestId("update-notice")).toBeVisible();
      await expect(page.getByTestId("update-notice-install")).toHaveText(installLabels[language]);
      await capture(page, `${language}-dark-360-bots-ready`);
      await page.getByTestId("update-notice-install").click();
      await expect(page.getByTestId("update-confirm")).toBeVisible();
      await expect(page.getByTestId("update-confirm-install")).toHaveText(installLabels[language]);
      await capture(page, `${language}-dark-360-confirm`);
      await page.getByTestId("update-confirm-cancel").click();
    } finally {
      await page.close();
    }
  }
});
