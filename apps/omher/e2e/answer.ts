import { expect, type Locator } from "@playwright/test";

/** Press an approval's answer as a person does: a press counts only once the button stood still under the pointer for half
 *  a second (src/chat/cards/settled.ts), and Playwright's own click scrolls the page right before it. */
export async function answer(button: Locator) {
  await expect(button).toBeEnabled();
  await button.scrollIntoViewIfNeeded();
  let last = "";
  for (let still = 0; still < 7; ) {
    const now = JSON.stringify(await button.boundingBox());
    still = now === last ? still + 1 : 0;
    last = now;
    await button.page().waitForTimeout(100);
  }
  await button.click();
}
