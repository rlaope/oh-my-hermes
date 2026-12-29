import { expect, test } from "@playwright/test";

test("Korean delegated speed: global, bot and session choices", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-bots").click();
  const choose = async (scope: string, from: string, to: string) => {
    const select = page.getByTestId(`fast-${scope}`);
    await expect(select).toHaveValue(from);
    await select.selectOption(to);
    await expect(select).toHaveValue(to);
    await expect(select).toBeEnabled();
    await select.evaluate((el) => el.scrollIntoView({ block: "center" }));
    await page.screenshot({ path: info.outputPath(`${scope}.png`) });
  };
  await choose("global", "off", "on");
  await page.getByTestId("settings-nav-bot-kami").click();
  await choose("bot", "inherit", "off");
  await page.getByTestId("bot-open-chat").click();
  await page.getByTestId("panel-button").click();
  await page.getByTestId("panel-tab-details").click();
  await page.getByTestId("details-tool-subagents").click();
  await expect(page.getByTestId("fast-effective")).toContainText("봇");
  await choose("session", "inherit", "on");
  await expect(page.getByTestId("fast-effective")).toContainText("이 세션");
  await page.getByTestId("fast-session").selectOption("inherit");
  await expect(page.getByTestId("fast-effective")).toContainText("봇");
});
