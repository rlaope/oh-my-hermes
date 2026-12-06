import { beforeEach, describe, expect, it } from "vitest";
import { resetTermSettings, writeTermSettings } from "../sessions/term/settings";
import {
  appendContextToDraft,
  formatDesignPickContext,
  parseDesignPick,
  sanitizeSelector,
  sanitizeStyles,
  summarizeElement,
  validatePreviewUrl,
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
