import { afterEach, describe, expect, it } from "vitest";
import {
  getModelFavorites,
  isModelFavorite,
  MODEL_FAVS_KEY,
  modelFavKey,
  readModelFavorites,
  resetModelFavoritesForTest,
  toggleModelFavorite,
} from "./modelFavorites";

describe("modelFavorites", () => {
  afterEach(() => resetModelFavoritesForTest());

  it("parses deduplicated valid keys from storage and ignores malformed data", () => {
    expect(readModelFavorites({ getItem: () => null })).toEqual([]);
    expect(readModelFavorites({ getItem: () => "not-json" })).toEqual([]);
    expect(readModelFavorites({ getItem: () => "{}" })).toEqual([]);
    expect(
      readModelFavorites({
        getItem: (k) => (k === MODEL_FAVS_KEY ? JSON.stringify(["anthropic/claude-opus-5-5", "bad", 42, "anthropic/claude-opus-5-5", "openai/gpt-6.1"]) : null),
      }),
    ).toEqual(["anthropic/claude-opus-5-5", "openai/gpt-6.1"]);
  });

  it("toggles favorites cleanly and checks membership by provider and model", () => {
    const key = modelFavKey("anthropic", "claude-opus-5-5");
    expect(isModelFavorite(getModelFavorites(), "anthropic", "claude-opus-5-5")).toBe(false);
    expect(toggleModelFavorite(key)).toBe(true);
    expect(isModelFavorite(getModelFavorites(), "anthropic", "claude-opus-5-5")).toBe(true);
    expect(toggleModelFavorite(key)).toBe(false);
    expect(isModelFavorite(getModelFavorites(), "anthropic", "claude-opus-5-5")).toBe(false);
  });
});
