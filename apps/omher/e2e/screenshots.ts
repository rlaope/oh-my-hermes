import type { Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

/** Optional named captures for specs that need a settled page with its caret visible. */
export function captureShots(SHOTS: string) {
  return async function shot(page: Page, name: string) {
    if (!SHOTS) return;
    mkdirSync(SHOTS, { recursive: true });
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: "disabled", caret: "initial" });
  };
}

export function captureThreadShots(SHOTS: string, prefix: string) {
  return async function shot(page: Page, name: string) {
    if (!SHOTS) return;
    mkdirSync(SHOTS, { recursive: true });
    await page.waitForTimeout(200);
    await page.screenshot({ path: join(SHOTS, `${prefix}-${name}.png`), caret: "initial" });
  };
}

export function captureStillShots(SHOTS: string) {
  return async function shot(page: Page, name: string) {
    if (!SHOTS) return;
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, name), animations: "disabled" });
  };
}
