import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
// Tauri mobile dev serves the page to the device over the LAN: TAURI_DEV_HOST is the address the CLI picks.
const host = process.env.TAURI_DEV_HOST;
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 5217, strictPort: true, host: host || false, hmr: host ? { protocol: "ws", host, port: 5218 } : undefined },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
} as never);
