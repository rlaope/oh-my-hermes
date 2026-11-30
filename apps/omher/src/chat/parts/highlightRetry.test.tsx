// The highlighter's own chunk failing to load once is tried again by the next block. A file of its own, so the module
// starts with nothing loaded.
import { expect, it } from "vitest";
import { hlChunk, highlightNow, loadLang } from "./highlight";

it("a core chunk that failed once loads on the next try, and blocks are highlighted then", async () => {
  const real = hlChunk.core;
  hlChunk.core = () => Promise.reject(new Error("Failed to fetch dynamically imported module"));
  await expect(loadLang("python")).rejects.toThrow("Failed to fetch");
  expect(highlightNow("import os", "python")).toBeNull();
  hlChunk.core = real;
  await expect(loadLang("python")).resolves.toBeUndefined();
  expect(highlightNow("import os", "python")).not.toBeNull();
});
