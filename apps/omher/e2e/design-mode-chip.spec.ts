// Design Mode compact element chips: attaching an element renders a removable pill above the composer textarea,
// focuses the textarea, sends the full structured context block to the agent, and renders as a collapsible chip
// inside the user's chat bubble (raw details collapsed by default, toggled on click).
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

const submits = async (): Promise<{ bot: string; session_id: string; text: string }[]> => (await mock("mock.submits")).submits;

const HERO_CTA = {
  tag: "button",
  id: "hero-cta",
  classes: ["cta"],
  selector: "#hero-cta",
  sourceHint: "src/Hero.tsx:29",
  text: "Get Started",
  rect: { x: 48, y: 312, width: 160, height: 44 },
  styles: { display: "inline-flex", backgroundColor: "#ec4899", borderRadius: "10px" },
};

const NAV_LINK = {
  tag: "a",
  classes: ["nav-item"],
  selector: "nav > a.nav-item",
  sourceHint: "src/Nav.tsx:14",
};

const CARD_TITLE = {
  tag: "h2",
  id: "pricing-title",
  selector: "#pricing-title",
};

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

async function attachPick(page: Page, pick: Record<string, unknown>) {
  const ok = await page.evaluate(async (p) => {
    const mod = await import("/src/preview/attachedElements.ts");
    return mod.attachDesignElement(p as any);
  }, pick);
  expect(ok).toBe(true);
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("composer design chips attach, focus, remove via button & Backspace, send full context, and bubble toggles details", async ({ page }) => {
  await open(page);
  const composer = page.getByTestId("composer");

  // Blur textarea first to prove attaching focuses it immediately.
  await composer.blur();
  await attachPick(page, HERO_CTA);

  await expect(page.getByTestId("design-element-chip")).toHaveCount(1);
  await expect(page.getByTestId("design-element-chip")).toContainText("<button#hero-cta.cta>");
  await expect(page.getByTestId("design-element-chip")).toContainText("src/Hero.tsx:29");
  await expect(composer).toBeFocused();
  // Textarea stays completely clean (no raw 7-line markdown log dumped into it).
  await expect(composer).toHaveValue("");
  // Send button is enabled even with empty textarea because a chip is attached.
  await expect(page.getByTestId("send")).toBeEnabled();

  // Attach two more chips, remove one via × button, remove last via Backspace on empty textarea.
  await attachPick(page, NAV_LINK);
  await attachPick(page, CARD_TITLE);
  await expect(page.getByTestId("design-element-chip")).toHaveCount(3);

  // Click × on the middle chip (NAV_LINK).
  await page.getByTestId("design-element-chip").nth(1).getByTestId("design-element-chip-remove").click();
  await expect(page.getByTestId("design-element-chip")).toHaveCount(2);

  // Press Backspace on empty textarea -> removes last chip (CARD_TITLE).
  await composer.focus();
  await page.keyboard.press("Backspace");
  await expect(page.getByTestId("design-element-chip")).toHaveCount(1);
  await expect(page.getByTestId("design-element-chip")).toContainText("<button#hero-cta.cta>");

  // Type a short prompt and send with Enter.
  await composer.fill("Make this button pill-shaped");
  await page.keyboard.press("Enter");

  // Composer clears both text and design chips immediately.
  await expect(page.getByTestId("design-element-chip")).toHaveCount(0);
  await expect(composer).toHaveValue("");

  // Agent receives the full prompt + structured [UI Element from Preview] metadata.
  await expect.poll(async () => (await submits()).length).toBe(1);
  const sent = (await submits())[0].text;
  expect(sent).toContain("Make this button pill-shaped");
  expect(sent).toContain("[UI Element from Preview]");
  expect(sent).toContain("- Selector: `#hero-cta`");
  expect(sent).toContain("- Source: `src/Hero.tsx:29`");
  expect(sent).toContain("- Bounds: `160×44 @ (48, 312)`");
  expect(sent).toContain("- Styles: `display: inline-flex; background-color: #ec4899; border-radius: 10px`");

  // User bubble renders sleek compact chip + clean prompt text; raw log is collapsed by default.
  const userBubble = page.getByTestId("bubble-user").last();
  const chip = userBubble.getByTestId("bubble-design-chip");
  await expect(chip).toHaveCount(1);
  await expect(chip).toHaveAttribute("aria-expanded", "false");
  await expect(chip).toContainText("<button#hero-cta.cta>");
  await expect(chip).toContainText("src/Hero.tsx:29");
  await expect(userBubble.locator(".b")).toContainText("Make this button pill-shaped");
  await expect(userBubble.locator(".b")).not.toContainText("[UI Element from Preview]");
  await expect(userBubble.getByTestId("bubble-design-details")).toHaveCount(0);

  // Clicking the chip expands details showing selector, bounds, and styles.
  await chip.click();
  await expect(chip).toHaveAttribute("aria-expanded", "true");
  const details = userBubble.getByTestId("bubble-design-details");
  await expect(details).toHaveCount(1);
  await expect(details).toContainText("#hero-cta");
  await expect(details).toContainText("160×44 @ (48, 312)");
  await expect(details).toContainText("background-color: #ec4899");

  // Clicking again collapses it cleanly.
  await chip.click();
  await expect(chip).toHaveAttribute("aria-expanded", "false");
  await expect(userBubble.getByTestId("bubble-design-details")).toHaveCount(0);
});
