import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot } from "../lib/protocol";
import { Bubble, UserDesignChips } from "../chat/parts/Bubble";
import { Composer } from "../chat/parts/Composer";
import { clearDrafts } from "../app/drafts";
import { attachDesignElement, clearDesignElements, removeDesignElement } from "./attachedElements";
import { composeMessageWithDesignElements, extractDesignContexts, type DesignPickPayload } from "./designPick";

const BOT: Bot = {
  name: "kami",
  display_name: "Kami",
  is_default: true,
  model: "claude-sonnet",
  provider: "anthropic",
  description: "",
  status: "online",
  running: false,
};

const HERO_CTA: DesignPickPayload = {
  tag: "button",
  id: "hero-cta",
  classes: ["cta"],
  selector: "#hero-cta",
  sourceHint: "src/Hero.tsx:29",
  text: "Get started",
  rect: { x: 48, y: 312, width: 160, height: 44 },
  styles: { display: "inline-flex", backgroundColor: "#ec4899" },
};

const NAV_LINK: DesignPickPayload = {
  tag: "a",
  classes: ["nav-item"],
  selector: "nav > a.nav-item",
  sourceHint: "src/Nav.tsx:14",
};

describe("Bubble Design Mode compact element chips", () => {
  it("renders a compact chip with clean body text and raw details collapsed by default", () => {
    const rawMsg = composeMessageWithDesignElements("Make this button more rounded", [HERO_CTA]);
    const html = renderToStaticMarkup(<Bubble item={{ kind: "user", text: rawMsg }} />);

    expect(html).toContain('data-testid="bubble-design-chip"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("&lt;button#hero-cta.cta&gt;");
    expect(html).toContain("src/Hero.tsx:29");
    expect(html).toContain("Make this button more rounded");
    // Raw 7-line context log is hidden by default until expanded
    expect(html).not.toContain("[UI Element from Preview]");
    expect(html).not.toContain('data-testid="bubble-design-details"');
    expect(html).not.toContain("160×44 @ (48, 312)");
    expect(html).not.toContain("background-color: #ec4899");
  });

  it("renders details block (selector, source, bounds, styles) when expanded", () => {
    const rawMsg = composeMessageWithDesignElements("Adjust contrast", [HERO_CTA]);
    const { elements } = extractDesignContexts(rawMsg);
    const expandedHtml = renderToStaticMarkup(<UserDesignChips elements={elements} defaultExpanded={[0]} />);

    expect(expandedHtml).toContain('aria-expanded="true"');
    expect(expandedHtml).toContain('data-testid="bubble-design-details"');
    expect(expandedHtml).toContain("#hero-cta");
    expect(expandedHtml).toContain("src/Hero.tsx:29");
    expect(expandedHtml).toContain("160×44 @ (48, 312)");
    expect(expandedHtml).toContain("display: inline-flex; background-color: #ec4899");
  });

  it("renders element-only messages without an empty body wrapper and leaves normal messages untouched", () => {
    const onlyChip = composeMessageWithDesignElements("", [HERO_CTA, NAV_LINK]);
    const chipHtml = renderToStaticMarkup(<Bubble item={{ kind: "user", text: onlyChip }} />);
    expect(chipHtml.match(/data-testid="bubble-design-chip"/g)).toHaveLength(2);
    expect(chipHtml).not.toContain("b-design-body");

    const plainHtml = renderToStaticMarkup(<Bubble item={{ kind: "user", text: "Just a regular chat message" }} />);
    expect(plainHtml).not.toContain("bubble-design-chip");
    expect(plainHtml).not.toContain("has-design");
    expect(plainHtml).toContain("Just a regular chat message");
  });
});

describe("Composer Design Mode element chips", () => {
  afterEach(() => {
    clearDesignElements(BOT.name);
    clearDrafts();
  });

  it("renders removable compact chips, enables Send with empty text, and reflects removal", () => {
    const onSend = vi.fn();
    const renderComposer = () =>
      renderToStaticMarkup(
        <Composer bot={BOT} running={false} offline={false} onSend={onSend} onStop={() => {}} />,
      );

    // Initially no chips and Send disabled
    const emptyHtml = renderComposer();
    expect(emptyHtml).not.toContain('data-testid="design-element-chip"');
    expect(emptyHtml).toContain('class="composer"');

    // Attach two elements: chips render and composer becomes sendable (`.has`) even with empty textarea
    attachDesignElement(HERO_CTA, BOT.name);
    attachDesignElement(NAV_LINK, BOT.name);
    const withChipsHtml = renderComposer();
    expect(withChipsHtml.match(/data-testid="design-element-chip"/g)).toHaveLength(2);
    expect(withChipsHtml.match(/data-testid="design-element-chip-remove"/g)).toHaveLength(2);
    expect(withChipsHtml).toContain("&lt;button#hero-cta.cta&gt;");
    expect(withChipsHtml).toContain("src/Hero.tsx:29");
    expect(withChipsHtml).toContain("&lt;a.nav-item&gt;");
    expect(withChipsHtml).toContain('class="composer has"');

    // Remove one chip -> only the remaining chip renders
    removeDesignElement(BOT.name, HERO_CTA.selector);
    const afterOneRemoved = renderComposer();
    expect(afterOneRemoved.match(/data-testid="design-element-chip"/g)).toHaveLength(1);
    expect(afterOneRemoved).not.toContain("button#hero-cta");
    expect(afterOneRemoved).toContain("a.nav-item");

    // Clear all -> back to clean empty composer
    clearDesignElements(BOT.name);
    const afterClear = renderComposer();
    expect(afterClear).not.toContain('data-testid="design-element-chip"');
    expect(afterClear).toContain('class="composer"');
  });
});
