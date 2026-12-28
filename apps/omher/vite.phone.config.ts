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

/** One spelling of a file path: `/` between folders, as Vite writes ids on Windows too. Vite's own normalizePath does this
 *  only when it runs on Windows, where no test of this repository builds the page. */
const slashed = (file: string) => path.posix.normalize(file.replace(/\\/g, "/"));
/** The same for a comparison: Windows gives one drive as `D:` or `d:`. */
const spelled = (file: string) => slashed(file).replace(/^[A-Z]:/, (d) => d.toLowerCase());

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
  "preview/chatPreview.ts": "chatPreview.ts",
  "lib/openMedia.ts": "openMedia.ts",
};
const instead = new Map(Object.entries(INSTEAD));
/** The file the phone page loads for a desktop module, spelled as Vite spelled that one, or null. */
const swapped = (file: string, app: string): string | null => {
  const src = `${spelled(app)}/src/`, at = spelled(file);
  const other = at.startsWith(src) ? instead.get(at.slice(src.length)) : undefined;
  return other ? `${slashed(file).slice(0, src.length)}phone/without/${other}` : null;
};

/** Terminals and the screens that show them. Reaching one of these from the phone page is a build error,
 *  however its name is spelled: macOS and Windows find a file in any case. */
const FORBIDDEN = [
  /\/node_modules\/(?:\.pnpm\/)?@xterm[+/]/i,
  /\/src\/sessions\/(?:sessions|SessionView|SessionPlans|SessionsSection|NewTerminal|TermMediaViewer|TermShareCard|termShare)\.tsx?$/i,
  /\/src\/sessions\/term\/(?:engine|engine-input|TermView|TermMenu)\.tsx?$/i,
  /\/src\/terminal\/(?:Panel|terms|host)\.tsx?$/i,
  /\/src\/settings\/(?:(?:agents|providers)\/|Settings\.slot\.tsx$)/i,
  /\/src\/connections\/ConnectionsPage\.tsx$/i, // Settings › Connections is the computer's (rule 122)
  /\/src\/sessions\/theme-host\.ts$/i, // theme files are the computer's (rule 120)
  /\/src\/peers\/(?:AttachCard|ForwardAsk|RemoteMachines|UserDeviceSection|links)\.tsx?$/i,
];

const forbidden = (file: string) => FORBIDDEN.some((re) => re.test(slashed(file)));

export const phoneOnly = (app = APP) => ({
  name: "omher-phone-only",
  enforce: "pre" as const,
  async resolveId(this: { resolve: (s: string, i?: string, o?: object) => Promise<{ id: string } | null> }, source: string, importer: string | undefined, options: object) {
    if (!importer || !/^(?:[./]|[a-z]:[\\/])/i.test(source)) return null;
    const found = await this.resolve(source, importer, { ...options, skipSelf: true });
    const file = found?.id.split("?")[0];
    if (!file) return null;
    const other = swapped(file, app);
    if (!other && forbidden(file)) throw new Error(`omher: the phone page must not load ${file}, which ${importer} imports (vite.phone.config.ts)`);
    return other;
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
