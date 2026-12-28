import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { parseFallbackSummary, type FallbackReason } from "./fallbackSummary";
import { FallbackNotice } from "./FallbackNotice";

describe("parseFallbackSummary", () => {
  function expectSwitch(raw: string, from: string | null, to: string | null, reason: FallbackReason | null) {
    expect(parseFallbackSummary(raw)).toEqual({ from, to, reason });
  }

  it("extracts models and rateLimit from verbose HTTP 429 cooldown fallback messages", () => {
    const raw =
      "claude-opus-5-5 via custom could not respond (rate limit: HTTP 429: All credentials for model claude-opus-5-5 are cooling down via provider claude (last error: rate_limit_error: This request would exceed your account's rate limit. Please try again later.)); using gpt-6.1-sol via openai-codex. Primary retry eligible in ~22701 s; recovery is not guaranteed.";
    expectSwitch(raw, "claude-opus-5-5", "gpt-6.1-sol", "rateLimit");
  });

  it("handles standard Hermes Model fallback and Provider fallback lines", () => {
    expectSwitch(
      "⚠️ Model fallback: Sonnet 5.5 via claude-proxy could not respond (rate limited); using x-ai/grok-4.7 via openrouter.",
      "Sonnet 5.5", "x-ai/grok-4.7", "rateLimit",
    );

    expectSwitch(
      "⚠️ Model fallback: x-ai/grok-4.7 via openrouter could not respond; using qwen3:8b via ollama.",
      "x-ai/grok-4.7", "qwen3:8b", null,
    );

    expectSwitch(
      "⚠️ Provider fallback: openai could not be reached; using openrouter.",
      "openai", "openrouter", "unavailable",
    );
  });

  it("classifies timeout, overloaded, and auth reasons and degrades cleanly on unknown text", () => {
    expectSwitch(
      "glm-5 via z-ai could not respond (request timed out); using deepseek-v4 via deepseek.",
      "glm-5", "deepseek-v4", "timeout",
    );
    expectSwitch(
      "opus via anthropic could not respond (HTTP 529 overloaded); using sonnet via anthropic.",
      "opus", "sonnet", "overloaded",
    );
    expectSwitch(
      "gpt-5 via openai could not respond (HTTP 401 invalid API key); using claude via custom.",
      "gpt-5", "claude", "auth",
    );
    expectSwitch("Using another model now.", null, null, null);
  });

  it("handles real Hermes pre_agent_fallback_notice strings with bare unavailable and 'for this response'", () => {
    expectSwitch(
      "⚠️ Provider fallback: claude-opus-5-5 via anthropic unavailable; using gpt-6.1-sol via openai-codex for this response.",
      "claude-opus-5-5", "gpt-6.1-sol", "unavailable",
    );

    expectSwitch(
      "⚠️ Provider fallback: openai unavailable; using openrouter for this response.",
      "openai", "openrouter", "unavailable",
    );
  });

  it("preserves dotted providers, ignores inner '; using ' inside error text, and never classifies cooldown seconds or model numbers", () => {
    expectSwitch(
      "glm-5 via z.ai could not respond (request timed out); using deepseek-v4 via api.deepseek.com.",
      "glm-5", "deepseek-v4", "timeout",
    );

    expectSwitch(
      "claude-opus-5-5 via custom could not respond (rate limit: bad header; using legacy proxy); using gpt-6.1-sol via openai-codex.",
      "claude-opus-5-5", "gpt-6.1-sol", "rateLimit",
    );

    expectSwitch(
      "model-429 via provider-503 could not respond; using backup-502 via openrouter. Primary retry eligible in ~429 s; recovery is not guaranteed.",
      "model-429", "backup-502", null,
    );

    expectSwitch(
      "model-a via prov-a could not respond. Using backup-429 via provider-503.",
      "model-a", "backup-429", null,
    );
  });
});

describe("FallbackNotice", () => {
  it("renders a collapsed one-line switch pill with descriptive aria-label and aria-controls without dumping raw HTTP 429 text", () => {
    const detail =
      "claude-opus-5-5 via custom could not respond (rate limit: HTTP 429: All credentials are cooling down); using gpt-6.1-sol via openai-codex. Primary retry eligible in ~22701 s; recovery is not guaranteed.";
    const html = renderToStaticMarkup(createElement(FallbackNotice, { detail }));
    expect(html).toContain('data-testid="backup-notice"');
    expect(html).toContain('data-testid="backup-toggle"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("aria-controls=");
    expect(html).toContain('title="Hermes switched to a backup model"');
    expect(html).toContain('aria-label="Hermes switched to a backup model: claude-opus-5-5 → gpt-6.1-sol, rate limit"');
    expect(html).toContain("claude-opus-5-5");
    expect(html).toContain("gpt-6.1-sol");
    expect(html).not.toContain('data-testid="system-detail"');
    expect(html).not.toContain("22701");
    expect(html).not.toContain("recovery is not guaranteed");
  });

  it("renders a localized static pill when detail is empty", () => {
    const html = renderToStaticMarkup(createElement(FallbackNotice, { detail: "" }));
    expect(html).toContain('data-testid="backup-notice"');
    expect(html).toContain("fb-pill-static");
    expect(html).toContain("Hermes switched to a backup model");
    expect(html).not.toContain("aria-expanded");
    expect(html).not.toContain("title=");
  });
});
