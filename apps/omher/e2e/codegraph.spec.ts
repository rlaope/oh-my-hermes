import { expect, test } from "@playwright/test";

test.describe("Code Graph tab (rule 133)", () => {
  test("opens from Overview and tab bar, inspects dependencies and co-change, traces impact, and fills draft without auto-sending", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("bot-kami").click();
    await page.getByTestId("panel-button").click();

    // Open Code Graph tab
    const cgTab = page.getByTestId("panel-tab-codegraph");
    if (await cgTab.isVisible()) {
      await cgTab.click();
    } else {
      await page.getByTestId("overview-codegraph").click();
    }

    await expect(page.getByTestId("panel-codegraph")).toBeVisible();
    await expect(page.getByTestId("codegraph-canvas")).toBeVisible();
    await expect(page.getByTestId("cg-inspector")).toBeVisible();
    await expect(page.getByTestId("cg-stats-bar")).toContainText("Static analysis hint");

    // Select protocol.ts node to verify real cross-language git co-change + dependents + affected tests
    await page.getByTestId("cg-search").fill("protocol.ts");
    const protoNode = page.getByTestId("cg-node-protocol.ts");
    await expect(protoNode).toBeVisible();
    await protoNode.click();
    await expect(page.getByTestId("cg-insp-name")).toHaveText("protocol.ts");
    await expect(page.getByTestId("cg-sec-cochange")).toContainText("omher_bridge.py");
    await expect(page.getByTestId("cg-sec-tests")).toBeVisible();

    // Clear search & maximise panel into full 3-column workspace (Modules rail | Canvas | Inspector)
    await page.getByTestId("cg-search").fill("");
    await page.getByTestId("panel-max").click();
    await expect(page.getByTestId("cg-groups-rail")).toBeVisible();

    // Trace impact isolates transitive impact cone and shows clear chip
    await page.getByTestId("cg-trace-impact").click();
    await expect(page.getByTestId("cg-clear-trace")).toContainText("protocol.ts");
    await page.getByTestId("cg-clear-trace").click();
    await expect(page.getByTestId("cg-clear-trace")).toHaveCount(0);

    // Add to chat fills composer draft and restores panel without auto-sending
    await page.getByTestId("cg-add-to-chat").click();
    const composer = page.getByTestId("composer");
    await expect(composer).toBeVisible();
    await expect(composer).toHaveValue(/apps\/omher\/src\/lib\/protocol\.ts/);
    await expect(composer).toHaveValue(/static analysis hint/);
  });
});
