import { defineConfig } from "@playwright/test";

const port = Number(process.env.OMHER_MOBILE_E2E_PORT ?? 1420);
const baseURL = `http://127.0.0.1:${port}`;
const outDir = "node_modules/.cache/omher-mobile-e2e";

export default defineConfig({
  testDir: "e2e",
  outputDir: process.env.OMHER_MOBILE_E2E_RESULTS ?? "node_modules/.cache/omher-mobile-test-results",
  reporter: "list",
  timeout: 45_000,
  fullyParallel: true,
  workers: 2,
  use: { baseURL, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    {
      name: "chromium-mobile",
      use: {
        browserName: "chromium",
        colorScheme: "dark",
        isMobile: true,
        hasTouch: true,
        viewport: { width: 390, height: 844 },
      },
    },
  ],
  webServer: {
    command: `corepack pnpm exec vite build --outDir ${outDir} && corepack pnpm exec vite preview --outDir ${outDir} --host 127.0.0.1 --port ${port} --strictPort`,
    env: { VITE_OMHER_MOBILE_TEST: "1" },
    url: baseURL,
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: "pipe",
  },
});
