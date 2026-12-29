import { expect, type Page } from "@playwright/test";

/**
 * When the Details panel opens, it starts in the standalone floating Antigravity Overview card (`data-mode="overview"`).
 * Specs that inspect the docked right sidebar (`panel-tabs`, `where-row`, `routine-row`, `panel-resizer`, etc.) call
 * this right after opening the panel to morph it into the docked sidebar.
 */
export async function dockPanel(page: Page): Promise<void> {
  const panel = page.getByTestId("details-panel");
  await expect(panel).toBeVisible();
  if ((await panel.getAttribute("data-mode")) === "overview") {
    await page.getByTestId("overview-details").click();
    await expect(panel).toHaveAttribute("data-mode", "sidebar");
  }
}

/** Unfolds the list when it sits folded into the selected plan's header ("All 7 plans ▾"). */
export async function showRunList(page: Page) {
  const t = page.getByTestId("run-list-toggle");
  await expect(t).toBeVisible();
  if ((await t.getAttribute("aria-expanded")) === "false") await t.click();
  await expect(page.getByTestId("run-list")).toBeVisible();
}
