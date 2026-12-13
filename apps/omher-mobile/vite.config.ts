import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const sharedVoice = fileURLToPath(new URL("../omher/src/chat/voice/", import.meta.url));
const voiceAdapter = fileURLToPath(new URL("./src/voiceAdapter.ts", import.meta.url));

// The shared hooks use the desktop store and destination hook. Bind just those
// imports to the mobile routes; other consumers keep the shared modules intact.
export default defineConfig({
  plugins: [
    {
      name: "omher-mobile-voice",
      enforce: "pre",
      resolveId(source, importer) {
        if (importer?.startsWith(sharedVoice) && (source === "../../state/store" || source === "./useVoiceTarget")) {
          return voiceAdapter;
        }
      },
    },
    react(),
  ],
  clearScreen: false,
  resolve: {
    dedupe: ["react", "react-dom", "@tauri-apps/api"],
    alias: {
      "@tauri-apps/plugin-notification": fileURLToPath(new URL("./src/desktopNotifications.ts", import.meta.url)),
    },
  },
  server: { port: 1420, strictPort: true, fs: { allow: [fileURLToPath(new URL("..", import.meta.url))] } },
  test: { environment: "node", include: ["src/**/*.test.ts", "src/**/*.test.tsx"] },
});
