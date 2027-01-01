import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  testMatch: "**/prompt-profile.spec.ts",
  testIgnore: [],
  retries: 0,
  forbidOnly: true,
});
