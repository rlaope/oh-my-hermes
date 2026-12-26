// The page omher's web server gives a phone: bots only (docs/OMHER-BOUNDARY.md rule 113). It is its own build, into
// dist/phone, so what the desktop page loads is never part of it. The chat code is the desktop's; the modules below
// that lead from it to terminals, coding agents or the side panel are swapped for the small ones in src/phone/without,
// and the build fails when anything in FORBIDDEN is loaded all the same.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const APP = path.dirname(fileURLToPath(import.meta.url));
const src = (p: string) => path.join(APP, "src", p);

/** A desktop module -> what the phone page loads in its place. */
const INSTEAD: Record<string, string> = {
  "features.ts": "slots.ts",
  "sessions/sessions.ts": "sessions.ts",
  "sessions/termShare.ts": "termShare.ts",
  "home/FirstReplyCard.tsx": "FirstReplyCard.tsx",
  "app/shortcuts.ts": "shortcuts.ts",
  "chat/connect/ConnectBlock.tsx": "ConnectBlock.tsx",
  "chat/computer/ComputerLine.tsx": "ComputerLine.tsx",
  "lib/userDevice.ts": "userDevice.ts",
  "onboarding/OmhPromptLine.tsx": "OmhPromptLine.tsx",
  "peers/PeerChip.tsx": "PeerChip.tsx",
  "peers/forward.ts": "forward.ts",
  "peers/links.ts": "links.ts",
  "chat/parts/Header.tsx": "Header.tsx",
  "chat/parts/PanelButton.tsx": "PanelButton.tsx",
  "chat/parts/AgentChip.tsx": "AgentChip.tsx",
  "chat/parts/TermLinkChip.tsx": "TermLinkChip.tsx",
  "spaces/MoveToProjectMenu.tsx": "MoveToProjectMenu.tsx",
  "elsewhere/TurnFilesSummary.tsx": "TurnFilesSummary.tsx",
};
const instead = new Map(Object.entries(INSTEAD).map(([from, to]) => [src(from), src(`phone/without/${to}`)]));

/** Terminals and the screens that show them. Reaching one of these from the phone page is a build error. */
const FORBIDDEN = [
  /\/node_modules\/(?:\.pnpm\/)?@xterm[+/]/,
  /\/src\/sessions\/(?:sessions|SessionView|SessionPlans|SessionsSection|NewTerminal|TermMediaViewer|TermShareCard|termShare)\.tsx?$/,
  /\/src\/sessions\/term\/(?:engine|engine-input|TermView|TermMenu)\.tsx?$/,
  /\/src\/terminal\/(?:Panel|terms|host)\.tsx?$/,
  /\/src\/settings\/(?:agents|providers)\//,
  /\/src\/peers\/(?:AttachCard|ForwardAsk|RemoteMachines|UserDeviceSection|links)\.tsx?$/,
];

const forbidden = (file: string) => FORBIDDEN.some((re) => re.test(file.split(path.sep).join("/")));

const phoneOnly = () => ({
  name: "omher-phone-only",
  enforce: "pre" as const,
  async resolveId(this: { resolve: (s: string, i?: string, o?: object) => Promise<{ id: string } | null> }, source: string, importer: string | undefined, options: object) {
    if (!importer || !/^[./]/.test(source)) return null;
    const found = await this.resolve(source, importer, { ...options, skipSelf: true });
    const file = found?.id.split("?")[0];
    if (!file) return null;
    const other = instead.get(file);
    if (!other && forbidden(file)) throw new Error(`omher: the phone page must not load ${file}, which ${importer} imports (vite.phone.config.ts)`);
    return other ?? null;
  },
  // the dev server's first page is the phone's, as remote/server.mjs gives it
  configureServer(server: { middlewares: { use: (fn: (req: { url?: string }, res: unknown, next: () => void) => void) => void } }) {
    server.middlewares.use((req, _res, next) => {
      if (/^\/(?:$|\?|index\.html)/.test(req.url ?? "")) req.url = `/phone.html${/\?.*/.exec(req.url!)?.[0] ?? ""}`;
      next();
    });
  },
  load(id: string) {
    const file = id.split("?")[0];
    if (forbidden(file)) throw new Error(`omher: the phone page must not load ${file} (vite.phone.config.ts)`);
    return null;
  },
  // the same look before the first paint as the desktop page, from the one script in index.html
  transformIndexHtml: {
    order: "pre" as const,
    handler(html: string) {
      const look = /<script>[\s\S]*?<\/script>/.exec(fs.readFileSync(path.join(APP, "index.html"), "utf8"))?.[0];
      if (!look) throw new Error("omher: index.html has no look script for phone.html");
      return html.replace(/<!-- omher:look [^>]*-->/, () => look);
    },
  },
});

export default defineConfig({
  plugins: [phoneOnly(), react()],
  clearScreen: false,
  // no fallback to index.html (the desktop page) for an address that is not there
  appType: "mpa",
  cacheDir: process.env.OMHER_VITE_CACHE_DIR ? `${process.env.OMHER_VITE_CACHE_DIR}-phone` : "node_modules/.vite-phone",
  publicDir: false,
  optimizeDeps: { entries: ["phone.html"] },
  server: { port: 5208, strictPort: true },
  // manifest.json lists every chunk and what it was built from: scripts/phone-build.test.mjs reads it
  build: { outDir: "dist/phone", emptyOutDir: true, manifest: "manifest.json", rollupOptions: { input: path.join(APP, "phone.html") } },
});
