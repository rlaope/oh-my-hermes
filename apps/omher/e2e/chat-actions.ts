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

/** Some scenarios start with a different bot selected. */
export async function openBotList(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** These specs send Enter to the currently focused control, without refocusing the composer. */
export async function sendWithKeyboard(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.keyboard.press("Enter");
}

export async function draftSession(page: Page, agent: string) {
  await page.getByTestId("session-new").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
}

export async function chooseSessionFolder(page: Page) {
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
}

export async function openSshCard(page: Page) {
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  return page.getByTestId("peer-card");
}

/** Records what the app asked the opener to open (window.open in the browser build). */
export async function catchOpens(page: Page): Promise<string[]> {
  const opened: string[] = [];
  await page.exposeFunction("__omherOpened", (u: string) => opened.push(u));
  await page.addInitScript(() => {
    window.open = ((u: string) => {
      (window as unknown as { __omherOpened: (u: string) => void }).__omherOpened(String(u));
      return null;
    }) as typeof window.open;
  });
  return opened;
}
