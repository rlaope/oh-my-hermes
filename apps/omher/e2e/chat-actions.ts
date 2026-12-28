// Common interactions in the default mock workspace. The two entry points wait for
// different states since some specs deliberately open an empty conversation.
import { expect, type Page } from "@playwright/test";

export async function openKami(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

export async function openKamiWithHistory(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

export async function sendComposer(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
}
