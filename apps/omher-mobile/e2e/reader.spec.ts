import type { Page } from "@playwright/test";
import { capture, expect, test } from "./fixtures";

const bot = "kami";
const paragraphs = {
  en: (n: number) => `Message ${n}: ` + "A long paragraph wraps differently at every width, so the reader's place moves unless the app keeps it. ".repeat(5),
  ja: (n: number) => `メッセージ ${n}：` + "幅が変わるたびに折り返し位置が変わるため、読んでいる場所を保たないと別の段落に移ってしまいます。".repeat(5),
};

// The first message at least partly inside the history panel and its distance from the panel's top edge.
function readerPlace(page: Page) {
  return page.getByTestId("chat-history").evaluate((panel) => {
    const edge = panel.getBoundingClientRect().top;
    for (const message of panel.querySelectorAll<HTMLElement>("[data-testid=chat-message]")) {
      const rect = message.getBoundingClientRect();
      if (rect.bottom > edge) return { id: message.dataset.messageId ?? "", offset: rect.top - edge };
    }
    return null;
  });
}

function settle(page: Page) {
  return page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(done)))));
}

for (const lang of ["en", "ja"] as const) {
  test(`${lang} reader keeps the first visible message while scrolled up across widths, keyboard, replies and tabs`, async ({ page, bridges }) => {
    const { north } = bridges;
    await north.call("mock.clearHistory", { bot });
    for (let n = 0; n < 80; n++) await north.call("mock.watchRun", { bot, name: "history", text: paragraphs[lang](n) });
    await page.setViewportSize({ width: 1180, height: 820 });
    await page.addInitScript((lang) => localStorage.setItem("omher.mobile.lang", lang), lang);
    await page.goto("/");
    await page.getByTestId("add-server").click();
    await page.getByTestId("server-host").fill("north.example.test");
    await page.getByTestId("server-port").fill(String(north.port));
    await page.getByTestId("server-token").fill(north.token);
    await page.getByTestId("server-connect").click();
    await page.locator(`[data-bot="${bot}"]`).click();
    const messages = page.getByTestId("chat-message");
    await expect(messages).toHaveCount(80);
    const panel = page.getByTestId("chat-history");
    await expect.poll(() => panel.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThanOrEqual(2);
    await settle(page);

    // Scroll up so message 39 straddles the top edge, its first 40px hidden.
    const target = messages.nth(39);
    const id = await target.getAttribute("data-message-id");
    expect(id).toBeTruthy();
    await panel.evaluate((el, id) => {
      const node = el.querySelector<HTMLElement>(`[data-message-id="${id}"]`)!;
      el.scrollTop += node.getBoundingClientRect().top - el.getBoundingClientRect().top + 40;
    }, id);
    await settle(page);
    const start = await readerPlace(page);
    expect(start?.id).toBe(id);
    expect(start!.offset).toBeCloseTo(-40, 0);

    async function expectPlace(step: string) {
      await settle(page);
      await expect.poll(async () => {
        const place = await readerPlace(page);
        return place && place.id === id && Math.abs(place.offset - start!.offset) <= 2 ? "kept" : JSON.stringify(place);
      }, { message: `${lang} ${step}` }).toBe("kept");
    }

    for (const width of [1180, 820, 694, 507, 320, 981, 767, 768, 1180]) {
      await page.setViewportSize({ width, height: 820 });
      await expectPlace(`width ${width}`);
      if (width === 767 || width === 768) await capture(page, `reader-${lang}-dark-${width}x820-scrolled`);
    }

    const input = page.getByTestId("chat-input");
    await input.focus();
    await page.evaluate(() => {
      Object.defineProperty(visualViewport!, "height", { configurable: true, value: 430 });
      visualViewport!.dispatchEvent(new Event("resize"));
    });
    await expect.poll(() => page.getByTestId("chat-send").evaluate((el) => el.getBoundingClientRect().bottom)).toBeLessThanOrEqual(431);
    await expectPlace("keyboard open");
    await page.evaluate(() => {
      Reflect.deleteProperty(visualViewport!, "height");
      visualViewport!.dispatchEvent(new Event("resize"));
    });
    await expect.poll(() => page.getByTestId("chat-send").evaluate((el) => el.getBoundingClientRect().bottom)).toBeGreaterThan(740);
    await expectPlace("keyboard closed");

    await north.call("mock.watchRun", { bot, name: "history", text: paragraphs[lang](80) });
    await expect(messages).toHaveCount(81);
    await expectPlace("incoming reply");

    await page.getByTestId("tab-settings").click();
    await expect(page.getByTestId("chat-pane")).toBeHidden();
    await page.setViewportSize({ width: 694, height: 820 });
    await page.getByTestId("tab-bots").click();
    await expect(page.getByTestId("chat-pane")).toBeVisible();
    await expectPlace("settings roundtrip at 694");
    await capture(page, `reader-${lang}-dark-694x820-after-settings`);
    await page.setViewportSize({ width: 1180, height: 820 });
    await expectPlace("back to 1180");
    await capture(page, `reader-${lang}-dark-1180x820-after-settings`);
  });
}
