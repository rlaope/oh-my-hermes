// Shots of the Diff tab with its ship row (ko, dark/light, 1440x900, Retina): DIFF_SHIP_SHOTS=<dir>, DIFF_SHIP_TAG=before|after.
// Skipped unless DIFF_SHIP_SHOTS is set.
import { expect, test } from "@playwright/test";
import { mockReply } from "./bridge-client";
import { dockPanel } from "./panel-dock";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const DIR = process.env.DIFF_SHIP_SHOTS || "";
const TAG = process.env.DIFF_SHIP_TAG || "after";

const mock = mockReply(MOCK, "x1", "result");

test.describe("diff ship shots", () => {
  test.use({ deviceScaleFactor: 2, viewport: { width: 1440, height: 900 } });
  for (const theme of ["dark", "light"] as const) {
    test(`shot diff-ship-ko-${theme}`, async ({ page }) => {
      test.skip(!DIR, "DIFF_SHIP_SHOTS not set");
      mkdirSync(DIR, { recursive: true });
      await mock("mock.reset");
      await page.addInitScript(([t]) => {
        localStorage.setItem("omher.theme", t);
        localStorage.setItem("omher.lang", "ko");
      }, [theme]);
      await page.goto("/");
      await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
      await expect(page.getByTestId("bubble-user").first()).toBeVisible();
      await page.getByTestId("places").click();
      await dockPanel(page);
      await page.getByTestId("panel-tab-diff").click();
      await expect(page.getByTestId("panel-diff-patch")).toBeVisible();
      await page.getByTestId("panel-diff-pick").selectOption("/w/gateway-keepalive");
      await expect(page.getByTestId("panel-diff-untracked")).toBeVisible();
      const ship = page.getByTestId("diff-ship");
      if (await ship.count()) {
        await ship.scrollIntoViewIfNeeded();
        await expect(page.getByTestId("diff-ship-branch")).toBeVisible();
      }
      await page.waitForTimeout(400);
      await page.mouse.move(400, 60);
      await page.screenshot({ path: join(DIR, `diff-ship-${TAG}-ko-${theme}.png`) });
      if (await ship.count()) {
        // the row after a commit: the result line and Push enabled
        await page.getByTestId("diff-ship-commit").click();
        await expect(page.getByTestId("diff-ship-result")).toBeVisible();
        await page.waitForTimeout(300);
        await page.screenshot({ path: join(DIR, `diff-ship-${TAG}-committed-ko-${theme}.png`) });
      }
    });
  }
});
