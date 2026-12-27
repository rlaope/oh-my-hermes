import fs from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
// Tauri mobile dev serves the page to the device over the LAN: TAURI_DEV_HOST is the address the CLI picks.
// The look before the first paint is omher's own script, as its phone page has it (apps/omher/vite.phone.config.ts).
const look = {
  name: "omher-look",
  transformIndexHtml(html: string) {
    const script = /<script>[\s\S]*?<\/script>/.exec(fs.readFileSync(new URL("../omher/index.html", import.meta.url), "utf8"))?.[0];
    if (!script) throw new Error("omh-mobile: apps/omher/index.html has no look script");
    return html.replace(/<!-- omher:look [^>]*-->/, () => script);
  },
};
const host = process.env.TAURI_DEV_HOST;
export default defineConfig({
  plugins: [look, react()],
  clearScreen: false,
  server: { port: 5217, strictPort: true, host: host || false, hmr: host ? { protocol: "ws", host, port: 5218 } : undefined },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
} as never);
