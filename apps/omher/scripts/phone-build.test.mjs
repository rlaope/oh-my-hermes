// The page a phone gets (vite.phone.config.ts), built here and read back: which modules are in it, and that nothing of a
// terminal is (docs/OMHER-BOUNDARY.md rule 113).
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { beforeAll, describe, expect, it } from "vitest";
import { phoneOnly } from "../vite.phone.config.ts";

const APP = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
describe.each([
  ["the phone page's build", "vite.phone.config.ts"],
  ["the phone page's build for the omh-mobile app", "vite.phone-app.config.ts"],
])("%s", (_name, configFile) => {
  let chunks = [];
  beforeAll(async () => {
    const out = await build({ root: APP, configFile: path.join(APP, configFile), logLevel: "silent", build: { write: false } });
    chunks = (Array.isArray(out) ? out[0] : out).output.filter((x) => x.type === "chunk");
  }, 120_000);
  const modules = () => chunks.flatMap((c) => Object.entries(c.modules)).filter(([, m]) => m.renderedLength > 0)
    .map(([id]) => path.relative(APP, id.replace(/^\0/, "").split("?")[0]).split(path.sep).join("/"));

  it("has the bot chat and no terminal, coding-agent or side-panel module in any chunk", () => {
    const all = modules();
    expect(all).toContain("src/phone/PhoneApp.tsx");
    expect(all).toContain("src/chat/parts/Timeline.tsx");
    expect(all.filter((m) => /@xterm|^src\/(?:main|terminal\/|app\/App|preview\/PreviewPane|settings\/(?:agents|providers|terminal)|layout\/|sidebar\/Sidebar\.|spaces\/MoveTo|files\/)/.test(m))).toEqual([]);
    // what is left of src/sessions are the few plain helpers the store and the message text use
    expect(all.filter((m) => m.startsWith("src/sessions/")).sort()).toEqual([
      "AgentMark.tsx", "agents.ts", "convMove.ts", "custom.ts", "editOverlap.ts", "entry.ts", "fgResume.ts", "mockAcpAgents.json",
      "rterm.ts", "term/settings.ts", "termAsks.ts", "termConv.ts", "termLink.ts",
    ].map((m) => `src/sessions/${m}`));
  });

  it("names no command that starts, reads or types into a terminal", () => {
    const code = chunks.map((c) => c.code).join("\n");
    for (const cmd of ["shell_start", "session_start", "session_write", "session_attach", "chat_start", "rterm_start", "account_login_start", "worktree_create", "set_agent_cli_enabled", "peers_list", "peers_watch"])
      expect(code.includes(`"${cmd}"`) || code.includes(`\`${cmd}\``), cmd).toBe(false);
  });
});

// The page is built on Windows for a release, where `path` writes `\\` and Vite writes ids with `/`.
describe.each([
  ["Windows", "D:\\a\\omh\\apps\\omher", "D:/a/omh/apps/omher"],
  ["Windows, the drive in the other case", "d:\\a\\omh\\apps\\omher", "D:/a/omh/apps/omher"],
  ["Windows, an id with backslashes", "D:\\a\\omh\\apps\\omher", "D:\\a\\omh\\apps\\omher"],
  ["macOS and Linux", "/work/apps/omher", "/work/apps/omher"],
])("the phone build's guard on %s", (_name, app, vite) => {
  const guard = phoneOnly(app);
  const id = (file) => vite + (vite.includes("\\") ? `/src/${file}`.replaceAll("/", "\\") : `/src/${file}`);
  const root = vite.replaceAll("\\", "/");
  const resolve = (file, source = "./x", query = "") =>
    guard.resolveId.call({ resolve: async () => ({ id: id(file) + query }) }, source, id("peers/SshMarker.tsx"), {});

  it("swaps a desktop module for the phone's, in Vite's own spelling", async () => {
    expect(await resolve("peers/links.ts")).toBe(`${root}/src/phone/without/links.ts`);
    expect(await resolve("sessions/sessions.ts", "./x", "?v=1")).toBe(`${root}/src/phone/without/sessions.ts`);
    expect(await resolve("features.ts", id("features.ts"))).toBe(`${root}/src/phone/without/slots.ts`);
    expect(await resolve("chat/parts/Timeline.tsx")).toBeNull();
  });

  it("stops at a terminal module, imported or loaded", async () => {
    for (const file of ["terminal/Panel.tsx", "sessions/SessionView.tsx", "sessions/term/engine.ts", "settings/agents/List.tsx", "peers/AttachCard.tsx", "Terminal/panel.tsx"]) {
      await expect(resolve(file), file).rejects.toThrow("must not load");
      expect(() => guard.load(id(file)), file).toThrow("must not load");
      expect(() => guard.load(`${id(file)}?v=1`), file).toThrow("must not load");
    }
    expect(() => guard.load(id("peers/links.ts"))).toThrow("must not load"); // the desktop's own, had the swap missed it
    expect(() => guard.load(id("../node_modules/.pnpm/@xterm+xterm@5.5.0/node_modules/@xterm/xterm/lib/xterm.js"))).toThrow("must not load");
    expect(guard.load(id("phone/without/links.ts"))).toBeNull();
  });
});
