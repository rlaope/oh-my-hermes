// The phone page as the omh-mobile app carries it (apps/omh-mobile, `pnpm chat` there writes it into public/, which `pnpm dev`
// serves and `pnpm build` copies into dist/): the same page and the same guard
// against terminals as vite.phone.config.ts, under /chat/, with `phoneApp()` true (src/app/remote.ts).
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig } from "vite";
import phone from "./vite.phone.config";

const APP = path.dirname(fileURLToPath(import.meta.url));
export default mergeConfig(phone, defineConfig({
  base: "/chat/",
  define: { "import.meta.env.VITE_OMHER_PHONE_APP": JSON.stringify("1") },
  build: { outDir: path.join(APP, "../omh-mobile/public/chat"), emptyOutDir: true, manifest: false },
}));
