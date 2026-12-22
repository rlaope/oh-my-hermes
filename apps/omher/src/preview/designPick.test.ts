import { beforeEach, describe, expect, it } from "vitest";
import { releaseTerminalDrafts, termDraftRoot } from "../app/drafts";
import { resetTermSettings, writeTermSettings } from "../sessions/term/settings";
import { getStore } from "../state/store";
import {
  attachDesignElement,
  clearDesignElements,
  getDesignElements,
  getDesignFocusTick,
  MAX_DESIGN_ELEMENTS,
  removeDesignElement,
  restoreDesignElements,
} from "./attachedElements";
import {
  appendContextToDraft,
  composeMessageWithDesignElements,
  extractDesignContexts,
  formatDesignPickContext,
  parseDesignPick,
  sanitizeSelector,
  sanitizeStyles,
  summarizeElement,
  validatePreviewUrl,
  type DesignPickPayload,
} from "./designPick";
import { buildPreviewFrameUrl } from "./proxy";
import { closePreview, getPreview, navigatePreview, openPreview } from "./state";

describe("designPick helpers", () => {
  it("sanitizes selectors and computed styles", () => {
    expect(sanitizeSelector("  #app > div.hero\n\tbutton.cta  ")).toBe("#app > div.hero button.cta");
    expect(sanitizeSelector("a".repeat(400))).toHaveLength(256);

    const styles = sanitizeStyles({
      display: "flex",
      position: "static", // default noise skipped
      color: "rgb(255, 255, 255)",
      backgroundColor: "rgba(0, 0, 0, 0)", // transparent noise skipped
      fontSize: "14px",
      borderRadius: "8px",
      margin: "0px", // 0px noise skipped
      invalidNum: 42,
    });
    expect(styles).toEqual({
      display: "flex",
      color: "rgb(255, 255, 255)",
      "font-size": "14px",
      "border-radius": "8px",
    });
  });

  it("validates and parses untrusted postMessage element payloads", () => {
    expect(parseDesignPick(null)).toBeNull();
    expect(parseDesignPick({})).toBeNull();
    expect(parseDesignPick({ tag: "!!!" })).toBeNull();

    const parsed = parseDesignPick({
      tag: "BUTTON",
      id: "save-btn",
      classes: ["btn", "primary", "  "],
      selector: "#save-btn",
      text: "Save\n  changes",
      styles: { display: "inline-flex", color: "#fff", backgroundColor: "#ec4899" },
      rect: { x: 120.4, y: 80.7, width: 96.2, height: 34.8 },
      sourceHint: "src/Form.tsx:42:5",
    });

    expect(parsed).toEqual({
      tag: "button",
      id: "save-btn",
      classes: ["btn", "primary"],
      selector: "#save-btn",
      text: "Save changes",
      styles: {
        display: "inline-flex",
        color: "#fff",
        "background-color": "#ec4899",
      },
      rect: { x: 120, y: 81, width: 96, height: 35 },
      sourceHint: "src/Form.tsx:42:5",
    });
    expect(summarizeElement(parsed!)).toBe("button#save-btn.btn.primary");
  });

  it("formats a compact, readable context block for the chat composer", () => {
    const text = formatDesignPickContext({
      tag: "button",
      id: "submit",
      classes: ["cta"],
      selector: "#submit",
      sourceHint: "src/App.tsx:18",
      text: "Deploy now",
      rect: { x: 10, y: 20, width: 120, height: 36 },
      styles: { display: "inline-flex", fontSize: "14px" },
    });

    expect(text).toContain("[UI Element from Preview]");
    expect(text).toContain("- Element: `<button#submit.cta>`");
    expect(text).toContain("- Selector: `#submit`");
    expect(text).toContain("- Source: `src/App.tsx:18`");
    expect(text).toContain('- Text: "Deploy now"');
    expect(text).toContain("- Bounds: `120×36 @ (10, 20)`");
    expect(text).toContain("- Styles: `display: inline-flex; font-size: 14px`");
  });

  it("appends context to drafts without duplicating", () => {
    const ctx = "[UI Element from Preview]\n- Element: `<button#ok>`";
    expect(appendContextToDraft("", ctx)).toBe(`${ctx}\n`);
    expect(appendContextToDraft("Please change its color", ctx)).toBe(`Please change its color\n\n${ctx}\n`);
    expect(appendContextToDraft(`Please fix\n\n${ctx}`, ctx)).toBe(`Please fix\n\n${ctx}`);
  });

  it("strictly validates loopback-only preview URLs", () => {
    expect(validatePreviewUrl("", 3000)).toEqual({ port: 3000, path: "/", displayUrl: "http://localhost:3000/" });
    expect(validatePreviewUrl("/settings?tab=ui", 5173)).toEqual({
      port: 5173,
      path: "/settings?tab=ui",
      displayUrl: "http://localhost:5173/settings?tab=ui",
    });
    expect(validatePreviewUrl("http://localhost:4000/app#top", 3000)).toEqual({
      port: 4000,
      path: "/app#top",
      displayUrl: "http://localhost:4000/app#top",
    });
    expect(validatePreviewUrl("127.0.0.1:8080/health", 3000)).toEqual({
      port: 8080,
      path: "/health",
      displayUrl: "http://localhost:8080/health",
    });

    // Rejects arbitrary remote hosts, non-http schemes, credentials, protocol-relative URLs.
    for (const bad of [
      "https://example.com",
      "http://example.com:3000",
      "http://192.168.1.5:3000",
      "http://0.0.0.0:3000",
      "http://localhost.evil.com:3000",
      "http://user:pass@localhost:3000",
      "javascript:alert(1)",
      "file:///etc/passwd",
      "//evil.com/path",
    ]) {
      expect(validatePreviewUrl(bad, 3000), bad).toBeNull();
    }
  });
});

describe("preview pane state (opt-in default OFF)", () => {
  beforeEach(() => {
    const kept = new Map<string, string>();
    (globalThis as { localStorage?: unknown }).localStorage = {
      getItem: (k: string) => kept.get(k) ?? null,
      setItem: (k: string, v: string) => void kept.set(k, v),
      removeItem: (k: string) => void kept.delete(k),
    };
    resetTermSettings();
    closePreview();
  });

  it("refuses to open while term.preview is OFF (default)", () => {
    openPreview(3000, "vite");
    expect(getPreview()).toBeNull();
  });

  it("opens when term.preview is ON and closes automatically when toggled back OFF", () => {
    writeTermSettings({ preview: true });
    openPreview(5173, "vite");
    expect(getPreview()).toEqual({ port: 5173, name: "vite", path: "/" });

    navigatePreview(5173, "/about");
    expect(getPreview()).toEqual({ port: 5173, name: "vite", path: "/about" });

    // Turning the setting off closes the preview pane immediately.
    writeTermSettings({ preview: false });
    expect(getPreview()).toBeNull();
  });

  it("builds authenticated iframe URLs with strict expected proxy origin", () => {
    const withToken = buildPreviewFrameUrl("http://127.0.0.1:54321/?__omher_token=abc123", "/settings?tab=ui#top");
    expect(withToken).toEqual({
      src: "http://127.0.0.1:54321/settings?tab=ui&__omher_token=abc123#top",
      origin: "http://127.0.0.1:54321",
    });

    const rootWithToken = buildPreviewFrameUrl("http://127.0.0.1:54321/?__omher_token=abc123", "/");
    expect(rootWithToken).toEqual({
      src: "http://127.0.0.1:54321/?__omher_token=abc123",
      origin: "http://127.0.0.1:54321",
    });

    const plainFallback = buildPreviewFrameUrl("http://127.0.0.1:3000", "/app");
    expect(plainFallback).toEqual({
      src: "http://127.0.0.1:3000/app",
      origin: "http://127.0.0.1:3000",
    });

    // Protocol-relative path cannot escape the proxy origin.
    const escaped = buildPreviewFrameUrl("http://127.0.0.1:54321/?__omher_token=abc123", "//evil.com/steal");
    expect(escaped).toEqual({
      src: "http://127.0.0.1:54321/?__omher_token=abc123",
      origin: "http://127.0.0.1:54321",
    });

    expect(buildPreviewFrameUrl("javascript:alert(1)", "/")).toBeNull();
  });
});

const HERO_CTA: DesignPickPayload = {
  tag: "button",
  id: "hero-cta",
  classes: ["btn", "primary"],
  selector: "#hero-cta",
  sourceHint: "src/Hero.tsx:29",
  text: 'Deploy "now"',
  rect: { x: 48, y: 312, width: 160, height: 44 },
  styles: { display: "inline-flex", backgroundColor: "#ec4899", borderRadius: "10px" },
};

const NAV_TITLE: DesignPickPayload = {
  tag: "h1",
  classes: ["title"],
  selector: "header > h1.title",
  sourceHint: "src/Header.tsx:12",
  text: "Welcome",
  rect: { x: 20, y: 16, width: 220, height: 32 },
  styles: { fontSize: "24px", fontWeight: "700" },
};

describe("composeMessageWithDesignElements & extractDesignContexts", () => {
  it("returns original text unchanged when no elements are attached", () => {
    expect(composeMessageWithDesignElements("hello world", [])).toBe("hello world");
    expect(composeMessageWithDesignElements("  spaced  ", [])).toBe("  spaced  ");
  });

  it("composes and round-trip parses a single element with user prompt", () => {
    const composed = composeMessageWithDesignElements("Make this button more rounded", [HERO_CTA]);
    expect(composed.startsWith("Make this button more rounded\n\n[UI Element from Preview]\n")).toBe(true);

    const extracted = extractDesignContexts(composed);
    expect(extracted.body).toBe("Make this button more rounded");
    expect(extracted.elements).toHaveLength(1);
    expect(extracted.elements[0]).toEqual({
      element: "button#hero-cta.btn.primary",
      selector: "#hero-cta",
      source: "src/Hero.tsx:29",
      text: 'Deploy "now"',
      bounds: "160×44 @ (48, 312)",
      styles: "display: inline-flex; background-color: #ec4899; border-radius: 10px",
      raw: formatDesignPickContext(HERO_CTA),
    });
  });

  it("composes and parses multiple elements and element-only messages", () => {
    const both = composeMessageWithDesignElements("Align these two", [HERO_CTA, NAV_TITLE]);
    const parsedBoth = extractDesignContexts(both);
    expect(parsedBoth.body).toBe("Align these two");
    expect(parsedBoth.elements.map((e) => e.element)).toEqual(["button#hero-cta.btn.primary", "h1.title"]);
    expect(parsedBoth.elements.map((e) => e.source)).toEqual(["src/Hero.tsx:29", "src/Header.tsx:12"]);

    const onlyEl = composeMessageWithDesignElements("   ", [HERO_CTA]);
    expect(onlyEl.startsWith("[UI Element from Preview]\n")).toBe(true);
    const parsedOnly = extractDesignContexts(onlyEl);
    expect(parsedOnly.body).toBe("");
    expect(parsedOnly.elements).toHaveLength(1);
    expect(parsedOnly.elements[0].selector).toBe("#hero-cta");
  });

  it("handles legacy appendContextToDraft output and user text around blocks without losing paragraphs", () => {
    const legacy = appendContextToDraft("Fix spacing:\n- top\n- bottom", formatDesignPickContext(NAV_TITLE));
    const parsedLegacy = extractDesignContexts(legacy);
    expect(parsedLegacy.body).toBe("Fix spacing:\n- top\n- bottom");
    expect(parsedLegacy.elements).toHaveLength(1);
    expect(parsedLegacy.elements[0].element).toBe("h1.title");

    const surrounded = `First paragraph\n\n${formatDesignPickContext(HERO_CTA)}\n\nSecond paragraph`;
    const parsedSurrounded = extractDesignContexts(surrounded);
    expect(parsedSurrounded.body).toBe("First paragraph\n\nSecond paragraph");
    expect(parsedSurrounded.elements).toHaveLength(1);
  });

  it("has zero false positives on normal messages", () => {
    const normals = [
      "Just a regular message with no preview context.",
      "We parse [UI Element from Preview] blocks in Bubble.tsx.",
      "[UI Element from Preview]\nThis line is not an Element field.",
      "Look at this:\n- Element: `<button#foo>`\n- Selector: `#foo`",
      "  [UI Element from Preview]\n- Element: `<div#indented>`",
      "[UI Element from Preview]\n- Element: `<>`",
    ];
    for (const msg of normals) {
      expect(extractDesignContexts(msg), msg).toEqual({ elements: [], body: msg });
    }
  });
});

describe("attachedElements reactive store", () => {
  beforeEach(() => {
    clearDesignElements("kami");
    clearDesignElements("other");
  });

  it("releases a terminal's preview picks even when its text draft was empty", () => {
    const old = termDraftRoot("s1");
    const current = termDraftRoot("s1", 2);
    for (const key of [old, current, "kami"]) attachDesignElement(HERO_CTA, key);
    releaseTerminalDrafts("s1", 2);
    expect(getDesignElements(old)).toEqual([]);
    expect(getDesignFocusTick(old)).toBe(0);
    expect(getDesignElements(current)).toEqual([HERO_CTA]);
    removeDesignElement(current, HERO_CTA.selector);
    releaseTerminalDrafts("s1");
    expect(getDesignFocusTick(current)).toBe(0);
    expect(getDesignElements("kami")).toEqual([HERO_CTA]);
  });

  it("attaches, deduplicates by selector in place, and bumps focus tick", () => {
    const startTick = getDesignFocusTick("kami");
    expect(getDesignElements("kami")).toEqual([]);
    // Referentially stable empty snapshot for useSyncExternalStore.
    expect(getDesignElements("kami")).toBe(getDesignElements("kami"));

    expect(attachDesignElement(HERO_CTA, "kami")).toBe(true);
    expect(getDesignElements("kami")).toEqual([HERO_CTA]);
    expect(getDesignFocusTick("kami")).toBe(startTick + 1);

    const updatedHero: DesignPickPayload = { ...HERO_CTA, text: "Launch now" };
    expect(attachDesignElement(updatedHero, "kami")).toBe(true);
    expect(getDesignElements("kami")).toHaveLength(1);
    expect(getDesignElements("kami")[0].text).toBe("Launch now");
    expect(getDesignFocusTick("kami")).toBe(startTick + 2);

    // Other composer keys remain completely isolated.
    expect(getDesignElements("other")).toEqual([]);
  });

  it("caps at 4 elements per composer key, keeping the latest picks", () => {
    const makePick = (n: number): DesignPickPayload => ({
      tag: "div",
      id: `el-${n}`,
      selector: `#el-${n}`,
    });
    for (let i = 1; i <= 5; i += 1) {
      attachDesignElement(makePick(i), "kami");
    }
    expect(MAX_DESIGN_ELEMENTS).toBe(4);
    expect(getDesignElements("kami").map((p) => p.selector)).toEqual(["#el-2", "#el-3", "#el-4", "#el-5"]);
  });

  it("removes individual elements, clears all, and restores on failure", () => {
    attachDesignElement(HERO_CTA, "kami");
    attachDesignElement(NAV_TITLE, "kami");
    removeDesignElement("kami", "#missing");
    expect(getDesignElements("kami")).toHaveLength(2);

    removeDesignElement("kami", HERO_CTA.selector);
    expect(getDesignElements("kami")).toEqual([NAV_TITLE]);

    const snapshot = getDesignElements("kami");
    clearDesignElements("kami");
    expect(getDesignElements("kami")).toEqual([]);

    restoreDesignElements("kami", [HERO_CTA, ...snapshot]);
    expect(getDesignElements("kami").map((p) => p.selector)).toEqual([HERO_CTA.selector, NAV_TITLE.selector]);
  });

  it("resolves activeComposerKey when key is omitted", () => {
    const store = getStore();
    const prevSelected = store.getState().selectedBot;
    try {
      store.dispatch({ type: "bots", bots: [] });
      expect(attachDesignElement(HERO_CTA)).toBe(false);

      store.dispatch({ type: "select", bot: "kami" });
      expect(attachDesignElement(HERO_CTA)).toBe(true);
      expect(getDesignElements("kami")).toEqual([HERO_CTA]);
    } finally {
      if (prevSelected) store.dispatch({ type: "select", bot: prevSelected });
      else store.dispatch({ type: "bots", bots: [] });
      clearDesignElements("kami");
    }
  });
});
