// In-app updates in the sidebar's user row: found (Download / Later / Skip this version), downloading (MB, percent,
// Cancel), ready (Restart to update / Later, install at quit), failed (why, Retry, release page), the manual check
// (Settings › General, the app menu) and "Updated to" after an update. No Tauri here: `window.__omherUpdateHost`
// stands in for the shell's updater (check / download with progress / cancel / install / later / relaunch) and
// records what the page asked for; a write of the resume snapshot shows in that list as "save". Its install starts as
// the shell's does (session_end.rs `quit_and_save`): the `session-ending` notice with a save number, through the mock
// hook `window.__omherSessionEnding`, which the page answers once it saved; a failed install where omher still runs
// calls that end off again.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const SHOTS = process.env.OMHER_SHOTS || "";

test.use({ colorScheme: "dark" });

type Plan = {
  /** Version a check announces; null = no update. */
  version: string | null;
  /** The check itself throws (offline). */
  checkFails?: boolean;
  /** What the first checks answer, in order, before `version` applies: "fail" throws, "none" finds no update,
   *  "hold" stays unanswered until `window.__updCheckGo()` and then answers with `version`. */
  first?: ("fail" | "none" | "hold")[];
  /** The download throws this message after the progress steps. */
  downloadFails?: string;
  /** The download waits for `window.__updGo()` before finishing (Cancel ends it first), so the test sees the progress. */
  hold?: boolean;
  /** The install throws this message. */
  installFails?: string;
  /** The install ends the process inside the call, as on Windows: nothing the page does afterwards happens. */
  installExits?: boolean;
  /** This omher's version (default 0.1.1), and the version the shell already holds downloaded. */
  current?: string;
  held?: string;
  /** What this copy may do (default "full"), and the failed install the last run left. */
  mode?: "full" | "restart" | "manual" | "move";
  failed?: { version: string; code: string; message: string };
  /** Windows, Restart to update: the install fails after the shell stopped everything, so the shell leaves the
   *  failure record and starts omher again (here: the page reloads). */
  installFailsWindows?: boolean;
};

async function stub(page: Page, plan: Plan) {
  await page.addInitScript((plan: Plan) => {
    const w = window as unknown as Record<string, unknown>;
    const calls: string[] = [];
    w.__updCalls = calls;
    const set = Storage.prototype.setItem;
    let gone = false;
    Storage.prototype.setItem = function (k: string, v: string) {
      if (gone) return; // the process ended: nothing more is written
      if (k === "omher.resume") calls.push("save");
      return set.call(this, k, v);
    };
    let go: () => void = () => {};
    let stop: (e: Error) => void = () => {};
    w.__updGo = () => go();
    const first = [...(plan.first ?? [])];
    let checkGo: () => void = () => {};
    w.__updCheckGo = () => checkGo();
    const MB = 1_000_000;
    let saveNo = 0;
    const notice = (n: { ending: boolean; ttlMs: number; save?: number }) =>
      (w.__omherSessionEnding as ((n: unknown) => Promise<void>) | undefined)?.(n) ?? Promise.resolve();
    w.__omherUpdateHost = {
      check: async () => {
        calls.push("check");
        const how = first.shift();
        if (plan.checkFails || how === "fail") throw new Error("network down");
        if (how === "none") return null;
        if (how === "hold") await new Promise<void>((r) => (checkGo = r));
        if (!plan.version) return null;
        return {
          version: plan.version,
          download: async (onProgress: (p: { done: number; total: number | null }) => void) => {
            calls.push("download");
            onProgress({ done: 0, total: 48 * MB });
            onProgress({ done: 20.16 * MB, total: 48 * MB });
            if (plan.hold) await new Promise<void>((r, j) => ((go = r), (stop = j)));
            if (plan.downloadFails) throw new Error(plan.downloadFails);
            onProgress({ done: 48 * MB, total: 48 * MB });
          },
          cancel: async () => {
            calls.push("cancel");
            stop(new Error("cancelled"));
          },
          install: async () => {
            // the shell: nothing new starts, the page saves the snapshot and the history once, then the install
            await notice({ ending: true, ttlMs: 120_000, save: ++saveNo });
            calls.push("install");
            if (plan.installFails) {
              await notice({ ending: false, ttlMs: 0 });
              throw new Error(plan.installFails);
            }
            if (plan.installFailsWindows) {
              sessionStorage.setItem("__updFailedNext", JSON.stringify({ version: plan.version, code: "permission", message: "Access is denied. (os error 5)" }));
              location.reload();
              await new Promise<void>(() => {});
            }
            if (plan.installExits) {
              gone = true;
              w.__exited = true;
              await new Promise<void>(() => {});
            }
          },
          later: async () => {
            calls.push("later");
          },
        };
      },
      relaunch: async () => {
        if (gone) return;
        calls.push("relaunch");
      },
      held: async () => plan.held ?? null,
      version: async () => plan.current ?? "0.1.1",
      mode: async () => plan.mode ?? "full",
      failed: async () => {
        const next = sessionStorage.getItem("__updFailedNext");
        sessionStorage.removeItem("__updFailedNext");
        return next ? JSON.parse(next) : (plan.failed ?? null);
      },
    };
  }, plan);
}

/** What the page asked the host for; `withSaves` keeps the snapshot writes (only right before an install matters). */
const calls = (page: Page, withSaves = false) =>
  page.evaluate((all) => (window as unknown as { __updCalls: string[] }).__updCalls.filter((c) => all || c !== "save"), withSaves);

/** Found → Download → Ready. */
async function toReady(page: Page) {
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
}

test("OMH settings distinguish a Windows command install from an unverified install", async ({ page }) => {
  await stub(page, { version: null });
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  let found = false;
  await page.routeWebSocket((url) => url.port === (process.env.OMHER_MOCK_PORT || "5308"), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op !== "updates.component" || msg.component !== "omh") return server.send(raw);
      const result = found
        ? { installed: "7.0.0", source: "standalone", status: "unsupported", available: null }
        : { installed: null, source: "unknown", status: "missing", available: null };
      ws.send(JSON.stringify({ id: msg.id, ok: true, result }));
    });
  });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  const row = page.getByTestId("set-update-omh");
  await expect(row).toContainText("OMH 설치 여부를 확인할 수 없어요");
  await expect(row).not.toContainText("설치되어 있지 않아요");
  found = true;
  await page.getByTestId("set-update-check-omh").click();
  await expect(row).toContainText("설치된 버전 7.0.0");
  await expect(row).toContainText("기본 Hermes 프로필");
  await expect(row).not.toContainText("설치 경로가 확실하지 않아요");
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    for (const colorScheme of ["dark", "light"] as const) {
      await page.emulateMedia({ colorScheme });
      await row.screenshot({ path: join(SHOTS, `omh-standalone-${colorScheme}.png`), animations: "disabled" });
    }
  }
  await expect(page.getByTestId("component-updates")).toHaveCount(0);
});

test("local component checks share one notice and leave the current draft focused", async ({ page }) => {
  await stub(page, { version: null });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  const omh = page.getByTestId("set-update-omh");
  const hermes = page.getByTestId("set-update-hermes");
  await expect(omh).toContainText("Installed 5.0.0");
  await expect(hermes).toContainText("Installed 0.20.0");
  await expect(omh.getByRole("switch")).toHaveAttribute("aria-checked", "false");
  await expect(page.getByTestId("component-updates")).toHaveCount(0);
  await page.getByTestId("set-update-check-omh").click();
  await expect(omh).toContainText("Available 5.0.1");
  await expect(omh).toContainText("Last successful check");
  const notice = page.getByTestId("component-updates");
  await expect(notice).toHaveText("OMH update available");
  await page.getByTestId("set-update-check-hermes").click();
  await expect(hermes).toContainText("Available 0.21.0");
  await expect(notice).toHaveText("2 updates available");
  await page.getByTestId("nav-settings").click();
  const composer = page.getByTestId("composer");
  await composer.fill("unfinished ");
  await notice.click();
  await expect(composer).toBeFocused();
  await page.keyboard.type("draft");
  await expect(composer).toHaveValue("unfinished draft");
  const offers = page.getByTestId("component-offers");
  await expect(offers.locator("section")).toHaveCount(2);
  await expect(offers.getByTestId("component-offer-omh")).toContainText("omh update");
  await expect(offers.getByTestId("component-offer-hermes")).toContainText("hermes update");
  await offers.getByTestId("component-dismiss-omh").click();
  await expect(notice).toHaveText("Hermes Agent update available");
  await expect(offers.locator("section")).toHaveCount(1);
  await offers.getByTestId("component-dismiss-hermes").click();
  await expect(notice).toHaveCount(0);
  expect(await calls(page)).toEqual(["check"]);
});

test("a shared offer keeps omher download and restart controls independent", async ({ page }) => {
  await stub(page, { version: "0.1.2", hold: true });
  await page.addInitScript(() => localStorage.setItem("omher.components.v1.omh", JSON.stringify({ background: true })));
  await page.goto("/");
  const notice = page.getByTestId("component-updates");
  await expect(notice).toHaveText("2 updates available");
  const composer = page.getByTestId("composer");
  await composer.click();
  await notice.click();
  await expect(composer).toBeFocused();
  await expect(page.getByTestId("update-offer")).toContainText("omher 0.1.2 is available");
  await expect(page.getByTestId("component-offer-omh")).toContainText("Available 5.0.1");
  expect(await calls(page)).toEqual(["check"]);
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-progress")).toHaveText("Downloading 42%");
  await expect(notice).toHaveText("OMH update available");
  await page.evaluate(() => (window as unknown as { __updGo: () => void }).__updGo());
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  expect(await calls(page)).toEqual(["check", "download"]);
});

test("a failed component check preserves its last result and leaves the other check available", async ({ page }) => {
  await stub(page, { version: null });
  let checks = 0;
  await page.routeWebSocket((url) => url.port === (process.env.OMHER_MOCK_PORT || "5308"), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op === "updates.component" && msg.component === "omh" && msg.mode === "manual" && ++checks === 2) {
        ws.send(JSON.stringify({ id: msg.id, ok: false, error: { code: "failed", message: "offline" } }));
      } else server.send(raw);
    });
  });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  const omh = page.getByTestId("set-update-omh");
  const check = page.getByTestId("set-update-check-omh");
  await expect(omh).toContainText("Installed 5.0.0");
  await check.click();
  await expect(omh).toContainText("Available 5.0.1");
  await check.click();
  await expect(omh).toContainText("Last known version 5.0.1");
  await expect(omh).toContainText("The last result may be out of date.");
  await expect(omh).not.toContainText("Up to date");
  await expect(page.getByTestId("component-updates")).toHaveCount(0);
  await page.getByTestId("set-update-check-hermes").click();
  await expect(page.getByTestId("component-updates")).toHaveText("Hermes Agent update available");
});

test("no update: the user row shows no button", async ({ page }) => {
  await stub(page, { version: null });
  await page.goto("/");
  await expect(page.getByTestId("me")).toBeVisible();
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  await expect(page.getByTestId("update-progress")).toHaveCount(0);
});

test("a failed check stays quiet", async ({ page }) => {
  await stub(page, { version: "0.1.2", checkFails: true });
  await page.goto("/");
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  await expect(page.getByTestId("update-error")).toHaveCount(0);
  await expect(page.getByTestId("update-note")).toHaveCount(0);
});

test("found: the button opens Download, Later and Skip this version, and nothing downloads by itself", async ({ page }) => {
  await stub(page, { version: "0.1.2", hold: true });
  await page.goto("/");
  const btn = page.getByTestId("me").getByTestId("update-btn");
  await expect(btn).toHaveText("Update to 0.1.2");
  // inside the sidebar, below Settings, and nothing in the row overflows the sidebar
  const side = (await page.getByTestId("sidebar").boundingBox())!;
  const b = (await btn.boundingBox())!;
  const settings = (await page.getByTestId("nav-settings").boundingBox())!;
  expect(b.x + b.width).toBeLessThanOrEqual(side.x + side.width);
  expect(b.y).toBeGreaterThan(settings.y);
  expect(b.y + b.height).toBeGreaterThan(side.y + side.height - 60);
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await page.mouse.move(700, 400);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, "omher-update-button.png") });
  }
  await page.waitForTimeout(500);
  expect(await calls(page)).toEqual(["check"]);

  await btn.click();
  const offer = page.getByTestId("update-offer");
  await expect(offer).toContainText("omher 0.1.2 is available");
  await expect(page.getByTestId("update-download")).toBeFocused();
  for (const id of ["update-skip", "update-later", "update-download"]) {
    const r = (await page.getByTestId(id).boundingBox())!;
    expect(r.x + r.width, id).toBeLessThanOrEqual(side.x + side.width);
  }
  if (SHOTS) await page.getByTestId("sidebar").screenshot({ path: join(SHOTS, "omher-update-found.png") });
  // Esc closes the card and gives the focus back to the button
  await page.keyboard.press("Escape");
  await expect(offer).toHaveCount(0);
  await expect(btn).toBeFocused();
  expect(await calls(page)).toEqual(["check"]);
});

test("download: MB and percent with Cancel; Cancel leaves the offer and installs nothing", async ({ page }) => {
  await stub(page, { version: "0.1.2", hold: true });
  await page.goto("/");
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-progress")).toHaveText("Downloading 42%");
  await expect(page.getByTestId("update-mb")).toHaveText("20.2 of 48.0 MB");
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  if (SHOTS) await page.getByTestId("sidebar").screenshot({ path: join(SHOTS, "omher-update-downloading.png") });
  await page.getByTestId("update-dl-cancel").click();
  await expect(page.getByTestId("update-progress")).toHaveCount(0);
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.1.2");
  await expect(page.getByTestId("update-error")).toHaveCount(0);
  expect(await calls(page)).toEqual(["check", "download", "cancel"]);
  // Download again starts over
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-progress")).toHaveText("Downloading 42%");
  await page.evaluate(() => (window as unknown as { __updGo: () => void }).__updGo());
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  expect(await calls(page)).toEqual(["check", "download", "cancel", "download"]);
});

test("ready: Restart to update asks first, then saves what is open, installs and restarts", async ({ page }) => {
  await stub(page, { version: "0.1.2" });
  await page.goto("/");
  await toReady(page);
  if (SHOTS) await page.getByTestId("sidebar").screenshot({ path: join(SHOTS, "omher-update-ready.png") });
  expect(await calls(page)).toEqual(["check", "download"]);
  await page.getByTestId("update-btn").click();
  await expect(page.getByTestId("update-confirm")).toBeVisible();
  await page.getByTestId("update-go").click();
  await expect.poll(() => calls(page)).toEqual(["check", "download", "install", "relaunch"]);
  const all = await calls(page, true);
  expect(all[all.indexOf("install") - 1], "a save right before the install").toBe("save");
  await expect(page.getByTestId("update-progress")).toHaveText("Restarting…");
});

test("Windows: an install that ends omher inside the call still finds what is open saved", async ({ page }) => {
  await stub(page, { version: "0.1.2", installExits: true });
  await page.goto("/");
  await toReady(page);
  // a draft typed a moment ago, inside the snapshot's 400 ms debounce
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("composer").first().fill("half-written thought");
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-go").click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __exited?: boolean }).__exited)).toBe(true);
  await page.waitForTimeout(800);
  const all = await calls(page, true);
  // On a slow page the debounce's own save comes first. Each save writes everything that is open, so more of them are
  // fine; what counts is one right before the install and nothing after it.
  const after = all.slice(all.indexOf("download") + 1);
  expect(after.slice(-2)).toEqual(["save", "install"]);
  expect(after.slice(0, -2).filter((c) => c !== "save")).toEqual([]);
  const snap = await page.evaluate(() => localStorage.getItem("omher.resume") ?? "");
  expect(snap).toContain("half-written thought");
});

test("Later on ready: installs when the person quits, and the row says so", async ({ page }) => {
  await stub(page, { version: "0.1.2" });
  await page.goto("/");
  await toReady(page);
  // the ready line stays inside the sidebar, clear of its resize edge
  const side = (await page.getByTestId("sidebar").boundingBox())!;
  const later = page.getByTestId("me").getByTestId("update-later");
  const l = (await later.boundingBox())!;
  expect(l.x + l.width).toBeLessThanOrEqual(side.x + side.width - 6);
  await later.click();
  await expect(page.getByTestId("update-at-quit")).toHaveText("Installs when you quit omher");
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  expect(await calls(page)).toEqual(["check", "download", "later"]);
  const pending = await page.evaluate(() => JSON.parse(localStorage.getItem("omher.update.pending") ?? "null"));
  expect(pending).toEqual({ to: "0.1.2", how: "quit" });
  if (SHOTS) await page.getByTestId("sidebar").screenshot({ path: join(SHOTS, "omher-update-at-quit.png") });
});

test("the launch after a quit that did not install downloads the same version again by itself, and says so", async ({ page }) => {
  await stub(page, { version: "0.1.2", hold: true });
  await page.addInitScript(() => localStorage.setItem("omher.update.pending", JSON.stringify({ to: "0.1.2", how: "quit" })));
  await page.goto("/");
  await expect(page.getByTestId("update-again")).toHaveText("omher closed before it installed 0.1.2, so it is downloading it again.");
  await expect(page.getByTestId("update-progress")).toHaveText("Downloading 42%");
  expect(await calls(page)).toEqual(["check", "download"]);
});

test("a page that reloaded while the shell holds the download is ready at once", async ({ page }) => {
  await stub(page, { version: "0.1.2", held: "0.1.2" });
  await page.goto("/");
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  expect(await calls(page)).toEqual(["check"]);
});

test("skip this version: gone, not offered after a reload, offered by a manual check; a newer one is offered", async ({ page }) => {
  await stub(page, { version: "0.1.2" });
  await page.goto("/");
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-skip").click();
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("omher.update.skip"))).toBe("0.1.2");
  await page.reload();
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  // the app menu's Check for Updates… shows it anyway
  await page.evaluate(() => (window as unknown as { __omherMenuCheck: () => void }).__omherMenuCheck());
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.1.2");
});

test("skip, then a newer version is offered again", async ({ page }) => {
  await stub(page, { version: "0.1.3" });
  await page.addInitScript(() => localStorage.setItem("omher.update.skip", "0.1.2"));
  await page.goto("/");
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.1.3");
});

test("Settings › General: Check for updates says omher is up to date for about 4 s", async ({ page }) => {
  await stub(page, { version: null, current: "0.1.1" });
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  const row = page.getByTestId("set-update-check");
  await row.scrollIntoViewIfNeeded();
  await expect(page.getByText("This is omher 0.1.1.", { exact: false })).toBeVisible();
  await row.click();
  await expect(page.getByTestId("set-update-note")).toHaveText("omher is up to date");
  await expect(page.getByTestId("update-note")).toHaveText("omher is up to date");
  if (SHOTS) await page.getByTestId("set-update-note").locator("xpath=ancestor::*[contains(@class,'st-grp')]").screenshot({ path: join(SHOTS, "omher-update-settings.png") });
  await expect(page.getByTestId("set-update-note")).toHaveCount(0, { timeout: 6_000 });
  expect(await calls(page)).toEqual(["check", "check"]);
});

test("Settings › General: a failed manual check says why in one line; one that finds a version names it", async ({ page }) => {
  await stub(page, { version: "0.1.2", first: ["none", "fail"] });
  await page.goto("/");
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  await page.getByTestId("set-update-check").click();
  await expect(page.getByTestId("set-update-note")).toHaveText("Could not check for updates: network down");
  await page.getByTestId("set-update-check").click();
  await expect(page.getByTestId("set-update-note")).toHaveText("omher 0.1.2 is available: the sidebar offers it.");
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.1.2");
});

test("the first launch after an update says Updated to <version> once, for about 6 s", async ({ page }) => {
  await stub(page, { version: null, current: "0.1.2" });
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("seen")) localStorage.setItem("omher.update.pending", JSON.stringify({ to: "0.1.2", how: "restart" }));
    sessionStorage.setItem("seen", "1");
  });
  await page.goto("/");
  await expect(page.getByTestId("update-note")).toHaveText("Updated to 0.1.2");
  await expect(page.getByTestId("update-note")).toHaveCount(0, { timeout: 8_000 });
  await page.reload();
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await page.waitForTimeout(300);
  await expect(page.getByTestId("update-note")).toHaveCount(0);
});

test("a failed download says why, links the release page, and Retry downloads again", async ({ page }) => {
  await stub(page, { version: "0.1.2", downloadFails: "signature mismatch\nstack…" });
  await page.goto("/");
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-error")).toHaveText("signature mismatch");
  await expect(page.getByTestId("update-btn")).toHaveText("Retry update");
  await expect(page.getByTestId("update-releases")).toHaveText("Release page");
  // the app stays usable
  await expect(page.getByTestId("side-bots")).toBeVisible();
  const popup = page.waitForEvent("popup");
  await page.getByTestId("update-releases").click();
  expect((await popup).url()).toBe("https://github.com/rlaope/oh-my-hermes/releases/tag/omher-v0.1.2");
  await page.getByTestId("update-btn").click();
  await expect.poll(() => calls(page)).toEqual(["check", "download", "download"]);
});

test("an install that failed at quit is said as a failure on the next launch, with Retry and the release page", async ({ page }) => {
  await stub(page, { version: "0.1.2", failed: { version: "0.1.2", code: "permission", message: "Permission denied (os error 13)" } });
  // the quit marker is there too: the failure wins over downloading again by itself
  await page.addInitScript(() => localStorage.setItem("omher.update.pending", JSON.stringify({ to: "0.1.2", how: "quit" })));
  await page.goto("/");
  await expect(page.getByTestId("update-error")).toHaveText("omher could not install 0.1.2: Permission denied (os error 13)");
  await expect(page.getByTestId("update-btn")).toHaveText("Retry update");
  await expect(page.getByTestId("update-releases")).toBeVisible();
  await expect(page.getByTestId("update-again")).toHaveCount(0);
  expect(await calls(page)).toEqual(["check"]);
  await page.getByTestId("update-btn").click();
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  expect(await calls(page)).toEqual(["check", "download"]);
});

test("Windows: an install that fails after the shell stopped everything relaunches into what was saved and says why, once", async ({ page }) => {
  await stub(page, { version: "0.1.2", installFailsWindows: true });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("composer").first().fill("kept across the failed update");
  await toReady(page);
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-go").click();
  // the relaunched omher: the failure and why, the draft back, and nothing downloads or installs by itself
  await expect(page.getByTestId("update-error")).toHaveText("omher could not install 0.1.2: Access is denied. (os error 5)");
  await expect(page.getByTestId("composer").first()).toHaveValue("kept across the failed update");
  await page.waitForTimeout(500);
  expect(await calls(page)).toEqual(["check"]);
  // said once: another launch shows the plain offer
  await page.reload();
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.1.2");
  await expect(page.getByTestId("update-error")).toHaveCount(0);
});

test("a .deb install: the card names the version and links the release page, with no download", async ({ page }) => {
  await stub(page, { version: "0.1.2", mode: "manual" });
  await page.goto("/");
  await page.getByTestId("update-btn").click();
  const offer = page.getByTestId("update-offer");
  await expect(offer).toContainText("This copy of omher cannot update itself: install the new release from its page.");
  await expect(page.getByTestId("update-download")).toHaveCount(0);
  await expect(offer.getByTestId("update-skip")).toBeVisible();
  const popup = page.waitForEvent("popup");
  await offer.getByTestId("update-releases").click();
  expect((await popup).url()).toBe("https://github.com/rlaope/oh-my-hermes/releases/tag/omher-v0.1.2");
  expect(await calls(page)).toEqual(["check"]);
});

test("a macOS copy run from its disk image: the card says to move omher to Applications, with no download", async ({ page }) => {
  await stub(page, { version: "0.1.2", mode: "move" });
  await page.goto("/");
  await page.getByTestId("update-btn").click();
  const offer = page.getByTestId("update-offer");
  await expect(offer).toContainText("Move omher to Applications, open it from there, then update.");
  await expect(page.getByTestId("update-download")).toHaveCount(0);
  await expect(offer.getByTestId("update-releases")).toBeVisible();
  expect(await calls(page)).toEqual(["check"]);
});

test("an install that may ask for a password: Restart to update only, no Later at quit", async ({ page }) => {
  await stub(page, { version: "0.1.2", mode: "restart" });
  await page.goto("/");
  await toReady(page);
  await expect(page.getByTestId("me").getByTestId("update-later")).toHaveCount(0);
  await expect(page.getByTestId("update-at-quit")).toHaveCount(0);
  expect(await calls(page)).toEqual(["check", "download"]);
});

test("a failed install says why and Retry asks again, then installs the same download again", async ({ page }) => {
  await stub(page, { version: "0.1.2", installFails: "permission denied" });
  await page.goto("/");
  await toReady(page);
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-go").click();
  await expect(page.getByTestId("update-error")).toHaveText("permission denied");
  await expect(page.getByTestId("update-btn")).toHaveText("Retry update");
  await page.getByTestId("update-btn").click();
  await expect(page.getByTestId("update-confirm")).toBeVisible();
  await page.getByTestId("update-go").click();
  await expect.poll(() => calls(page)).toEqual(["check", "download", "install", "install"]);
});

test("the confirm names only work a restart would break, measured again while it is open", async ({ page }) => {
  await stub(page, { version: "0.1.2" });
  await page.addInitScript(() => {
    for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.term.folders"]) localStorage.removeItem(k);
    // terminals kept across the restart are named apart (rule 69, keep-update.spec.ts): with the switch off, every
    // TERMINALS row is interrupted, as here on every system
    localStorage.setItem("omher.term", JSON.stringify({ keepOnUpdate: false }));
    (window as unknown as Record<string, unknown>).__omherMockAgents = ["claude", "codex", "omh"];
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  // two idle terminals: a Shell at its prompt and Claude Code waiting at its own
  const [shell, claude] = await page.evaluate(async () => {
    const s = (window as any).__omherSessions;
    const ids: string[] = [];
    for (const [agent, cwd] of [["shell", "/home/you/code/web-app"], ["claude", "/home/you/code/api"]]) {
      const id = s.startTerminal(agent, cwd);
      ids.push(id);
      for (let k = 0; k < 300 && s.ptyOf(id) === null; k++) await new Promise((r) => setTimeout(r, 10));
    }
    return ids;
  });
  for (const id of [shell, claude]) await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-status", "running");
  const fg = (id: string, agent: string | null, other: boolean) =>
    page.evaluate(([i, a, o]) => {
      const w = window as any;
      w.__omherEmitSessionFg({ id: w.__omherSessions.ptyOf(i), agent: a, other: o });
    }, [id, agent, other] as const);
  // Claude Code is always in front, idle or not: that alone is nothing to warn of
  await fg(claude, null, true);
  await page.waitForTimeout(600); // the shells' start-up output is behind them
  await toReady(page);
  const btn = page.getByTestId("update-btn");
  await btn.click();
  const go = page.getByTestId("update-go");
  await expect(page.getByTestId("update-risk")).toHaveCount(0);
  await expect(go).toHaveText("Update and restart");
  await expect(go).not.toHaveClass(/\bwarn\b/);

  // a build starts in the Shell while the prompt is open: named within the next look
  await fg(shell, null, true);
  const risk = page.getByTestId("update-risk");
  await expect(risk).toHaveText("Working: a command in web-app/. It comes back with a Resume button.", { timeout: 4_000 });
  await expect(go).toHaveText("Restart anyway");
  await expect(go).toHaveClass(/\bwarn\b/);
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await page.getByTestId("update-confirm").screenshot({ path: join(SHOTS, "omher-update-risk.png") });
  }
  // Claude Code works too (prints steadily): it leads, the build is counted
  const pty = await page.evaluate((id) => (window as any).__omherSessions.ptyOf(id) as number, claude);
  const steady = page.evaluate(async (p) => {
    for (let n = 0; n < 16; n++) {
      (window as any).__omherMockOut(p, `Reading src/file-${n}.ts\r\n`);
      await new Promise((r) => setTimeout(r, 250));
    }
  }, pty);
  await expect(risk).toHaveText(/^Working: claude in api\/ and 1 more\./, { timeout: 4_000 });
  await steady;
  // both stop: the list goes, but the button keeps its warning while the dialog is open, so it never changes under
  // the pointer
  await fg(shell, null, false);
  await expect(risk).toHaveCount(0, { timeout: 6_000 });
  await page.waitForTimeout(2_500); // one more look
  await expect(go).toHaveText("Restart anyway");
  await expect(go).toHaveClass(/\bwarn\b/);
  // opened again with nothing running: the plain confirm
  await page.getByTestId("update-cancel").click();
  await btn.click();
  await expect(page.getByTestId("update-risk")).toHaveCount(0);
  await expect(go).toHaveText("Update and restart");
  expect(await calls(page)).toEqual(["check", "download"]);
});

// An app that is left open. The page's clock is held by the test, so a jump stands in for the hours an open app
// (or a Mac that slept) lets pass, and a focus or visibility event for the person coming back to the window.
const MIN = 60_000;

async function leftOpen(page: Page) {
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("me")).toBeVisible();
  await expect.poll(() => calls(page)).toEqual(["check"]);
}

const comesBack = (page: Page, how: "focus" | "visible") =>
  page.evaluate((how) => {
    if (how === "focus") window.dispatchEvent(new Event("focus"));
    else document.dispatchEvent(new Event("visibilitychange"));
  }, how);

test("a check that failed is tried again within minutes, and the button appears", async ({ page }) => {
  await stub(page, { version: "0.2.8", first: ["fail"] });
  await leftOpen(page);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  await page.clock.fastForward(5 * MIN);
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.2.8");
  expect(await calls(page)).toEqual(["check", "check"]);
  await expect(page.getByTestId("update-error")).toHaveCount(0);
});

test("a version published after launch shows when the window gets focus 31 minutes later", async ({ page }) => {
  await stub(page, { version: "0.2.8", first: ["none"] });
  await leftOpen(page);
  await page.clock.fastForward(31 * MIN);
  // no timer was due in that half hour: it is the return to the window that asks
  expect(await calls(page)).toEqual(["check"]);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  await comesBack(page, "focus");
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.2.8");
  expect(await calls(page)).toEqual(["check", "check"]);
});

test("coming back 5 minutes after a good check asks nothing; after 31 minutes it asks once", async ({ page }) => {
  await stub(page, { version: null });
  await leftOpen(page);
  await page.clock.fastForward(5 * MIN);
  await comesBack(page, "focus");
  await comesBack(page, "visible");
  expect(await calls(page)).toEqual(["check"]);
  await page.clock.fastForward(26 * MIN);
  await comesBack(page, "visible");
  await expect.poll(() => calls(page)).toEqual(["check", "check"]);
  // that one was a good check as well, so the half hour starts again
  await page.clock.fastForward(5 * MIN);
  await comesBack(page, "focus");
  expect(await calls(page)).toEqual(["check", "check"]);
});

test("coming back twice while a check is in flight sends one request", async ({ page }) => {
  await stub(page, { version: "0.2.8", first: ["none", "hold"] });
  await leftOpen(page);
  await page.clock.fastForward(31 * MIN);
  await comesBack(page, "focus");
  await comesBack(page, "visible");
  await comesBack(page, "focus");
  expect(await calls(page)).toEqual(["check", "check"]);
  await expect(page.getByTestId("update-btn")).toHaveCount(0);
  await page.evaluate(() => (window as unknown as { __updCheckGo: () => void }).__updCheckGo());
  await expect(page.getByTestId("update-btn")).toHaveText("Update to 0.2.8");
  expect(await calls(page)).toEqual(["check", "check"]);
});

test("What's new stays quiet on a fresh install and records the running version", async ({ page }) => {
  await stub(page, { version: null, current: "1.3.10" });
  await page.goto("/");
  await expect(page.getByTestId("me")).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.whatsNew.shown"))).toBe("1.3.10");
  await expect(page.getByTestId("whats-new-dialog")).toHaveCount(0);
});

test("What's new appears once after an update, closes on Got it, and stays quiet after reload", async ({ page }) => {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("__wnSeeded")) {
      sessionStorage.setItem("__wnSeeded", "1");
      localStorage.setItem("omher.whatsNew.shown", "1.3.9");
    }
  });
  await stub(page, { version: null, current: "1.3.10" });
  await page.goto("/");
  const dlg = page.getByTestId("whats-new-dialog");
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("What's new in 1.3.10");
  await expect(page.getByTestId("whats-new-list").locator("li")).toHaveCount(5);
  await expect(page.getByTestId("whats-new-release-notes")).toHaveText("Full release notes");
  await page.getByTestId("whats-new-dismiss").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.whatsNew.shown"))).toBe("1.3.10");

  await page.reload();
  await expect(page.getByTestId("me")).toBeVisible();
  await expect.poll(() => calls(page)).toEqual(["check"]);
  await expect(page.getByTestId("whats-new-dialog")).toHaveCount(0);
});

test("What's new appears after a Later (quit-and-install) update and re-opens from Settings › General with Esc focus return", async ({ page }) => {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("__wnQuitSeeded")) {
      sessionStorage.setItem("__wnQuitSeeded", "1");
      localStorage.setItem("omher.update.pending", JSON.stringify({ to: "1.3.10", how: "quit" }));
    }
  });
  await stub(page, { version: null, current: "1.3.10" });
  await page.goto("/");
  const dlg = page.getByTestId("whats-new-dialog");
  await expect(dlg).toBeVisible();
  await expect(page.getByTestId("whats-new-dismiss")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.whatsNew.shown"))).toBe("1.3.10");

  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  const openBtn = page.getByTestId("whats-new-open");
  await openBtn.click();
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("What's new in 1.3.10");
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await expect(openBtn).toBeFocused();
});
