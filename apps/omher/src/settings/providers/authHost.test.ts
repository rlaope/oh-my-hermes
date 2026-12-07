import { afterEach, describe, expect, it, vi } from "vitest";
import { KNOWN_PROVIDERS, authCommand, authHost, keyProviders, signInHost } from "./authHost";
import { signInCommand } from "../../chat/connect/ConnectBlock";

const invokeMock = vi.fn(async () => undefined);
vi.mock("@tauri-apps/api/core", () => ({
  invoke: invokeMock,
}));

describe("authHost & provider commands", () => {
  afterEach(() => {
    invokeMock.mockClear();
    delete (globalThis as { window?: unknown }).window;
  });

  it("offers openai-api instead of invalid openai in KNOWN_PROVIDERS", () => {
    expect(KNOWN_PROVIDERS).toContain("openai-api");
    expect(KNOWN_PROVIDERS).not.toContain("openai");
    expect(keyProviders(["og", "openai-api"])).toEqual([
      "anthropic",
      "openai-api",
      "openrouter",
      "nous",
      "gemini",
      "xai",
      "deepseek",
      "og",
    ]);
  });

  it("formats authCommand and signInCommand with -p <bot> whenever bot is provided (including default)", () => {
    expect(authCommand("openrouter")).toBe("hermes auth add openrouter --type api-key");
    expect(authCommand("openrouter", "default")).toBe("hermes -p default auth add openrouter --type api-key");
    expect(authCommand("openrouter", "work")).toBe("hermes -p work auth add openrouter --type api-key");

    expect(signInCommand("nous")).toBe("hermes auth add nous");
    expect(signInCommand("nous", "default")).toBe("hermes -p default auth add nous");
    expect(signInCommand("nous", "work")).toBe("hermes -p work auth add nous");
  });

  it("forwards optional bot to open_hermes_auth and open_hermes_sign_in via Tauri invoke", async () => {
    (globalThis as unknown as { window?: Record<string, unknown> }).window = { __TAURI_INTERNALS__: {} };

    await authHost()!.open("openai-api", "work");
    expect(invokeMock).toHaveBeenLastCalledWith("open_hermes_auth", { provider: "openai-api", bot: "work" });

    await authHost()!.open("openai-api");
    expect(invokeMock).toHaveBeenLastCalledWith("open_hermes_auth", { provider: "openai-api" });

    await signInHost()!.open("nous", "kami");
    expect(invokeMock).toHaveBeenLastCalledWith("open_hermes_sign_in", { provider: "nous", bot: "kami" });

    await signInHost()!.open("openai-codex");
    expect(invokeMock).toHaveBeenLastCalledWith("open_hermes_sign_in", { provider: "openai-codex" });
  });
});
