import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LANGS, setLang, t } from "../../i18n";
import { initialState, type AppState } from "../../state/store";
import { OmhBookIcon } from "../../ui";
import type { MemoryApi, MemorySummary } from "./client";

let current: AppState = initialState();
vi.mock("../../state/store", async (orig) => ({ ...(await orig<typeof import("../../state/store")>()), useStore: () => current }));

const {
  MemoryPage,
  isCurrentMemoryReply,
  runDiscordSyncAction,
  runGuardedFolderExport,
  runReflectAction,
  runSlackIconsAction,
  runWikiExportAction,
} = await import("./MemoryPage");

const SUMMARY_SYNCED: MemorySummary = {
  bot: "default",
  approved_count: 14,
  drawer_count: 6,
  graph_entities: 19,
  graph_edges: 11,
  wing_count: 3,
  recall_glyphs: { default: "◫", console: "◫", discord: "<:omh_book:987654321098765432>", slack: "◫", telegram: "◫" },
  discord_connected: true,
  discord_emoji_synced: true,
};

function mockApi(overrides: Partial<MemoryApi> = {}): MemoryApi {
  return {
    summary: vi.fn(async () => SUMMARY_SYNCED),
    reflect: vi.fn(async () => ({ ok: true, entities: 21, edges: 13, duplicate_clusters: 2, contradiction_candidates: 0 })),
    exportWiki: vi.fn(async (outputDir) => ({ ok: true, output_dir: outputDir, files_written: 5, record_count: 14 })),
    exportIcons: vi.fn(async (outputDir) => ({ ok: true, dir: outputDir, svg: `${outputDir}/omh-memory-book.svg`, png: `${outputDir}/omh-memory-book.png` })),
    syncDiscordEmoji: vi.fn(async () => ({ ok: true, bot: "default", emoji_name: "omh_book", emoji_id: "987654321098765432", glyph: "<:omh_book:987654321098765432>", created: true })),
    ...overrides,
  };
}

beforeEach(() => {
  current = initialState();
  setLang("en");
});

afterEach(() => {
  setLang("en");
});

describe("MemoryPage rendering", () => {
  it("renders Star Codex header, live stats, and all four 1-click rows", () => {
    const html = renderToStaticMarkup(<MemoryPage api={mockApi()} initialSummary={SUMMARY_SYNCED} />);
    expect(html).toContain('data-testid="memory-settings"');
    // Star Codex 4-point star path
    expect(html).toContain("M13.8 7.3l.75 2.05");
    expect(html).toContain('data-testid="memory-stat-approved"');
    expect(html).toContain(">14<");
    expect(html).toContain('data-testid="memory-stat-drawers"');
    expect(html).toContain(">6<");
    expect(html).toContain('data-testid="memory-stat-links"');
    expect(html).toContain(">11<");
    expect(html).toContain('data-testid="memory-reflect-btn"');
    expect(html).toContain('data-testid="memory-wiki-btn"');
    expect(html).toContain('data-testid="memory-discord-sync-btn"');
    expect(html).toContain('data-testid="memory-slack-export-btn"');
    expect(html).toContain('data-testid="memory-discord-badge"');
    expect(html).toContain(t("mem.discordSynced"));
  });

  it("disables Discord sync when no Discord token is configured", () => {
    const html = renderToStaticMarkup(
      <MemoryPage api={mockApi()} initialSummary={{ ...SUMMARY_SYNCED, discord_connected: false, discord_emoji_synced: false }} />,
    );
    expect(html).toContain(t("mem.discordNotConnected"));
    expect(html).toMatch(/disabled=""[^>]*data-testid="memory-discord-sync-btn"|data-testid="memory-discord-sync-btn"[^>]*disabled=""/);
  });

  it("renders cleanly in all four locales with concise titles", () => {
    for (const lang of LANGS) {
      setLang(lang);
      const html = renderToStaticMarkup(<MemoryPage api={mockApi()} initialSummary={SUMMARY_SYNCED} />);
      expect(html, lang).toContain(t("set.memory"));
      expect(html, lang).toContain(t("mem.reflectTitle"));
      expect(html, lang).toContain(t("mem.wikiTitle"));
      expect(html, lang).toContain(t("mem.discordTitle"));
      expect(html, lang).toContain(t("mem.slackTitle"));
    }
  });

  it("OmhBookIcon uses the locked Star Codex SVG paths", () => {
    const html = renderToStaticMarkup(<OmhBookIcon size={16} />);
    expect(html).toContain('stroke-width="1.55"');
    expect(html).toContain("M5 19.2V5.3A2.3 2.3 0 0 1 7.3 3H18.5a1 1 0 0 1 1 1v13H7.2A2.2 2.2 0 0 0 5 19.2Z");
    expect(html).toContain("M13.8 7.3l.75 2.05 2.05.75-2.05.75-.75 2.05-.75-2.05-2.05-.75 2.05-.75Z");
  });
});

describe("MemoryPage 1-click actions", () => {
  it("runs reflect, obsidian wiki export, discord sync, and slack icon export", async () => {
    const api = mockApi();

    const r = await runReflectAction(api, "default");
    expect(r).toEqual({ ok: true, text: "13 links · 2 duplicates checked" });
    expect(api.reflect).toHaveBeenCalledWith("default");

    const w = await runWikiExportAction(api, "/tmp/vault", "default");
    expect(w).toEqual({ ok: true, text: "Exported 14 memories (5 files)" });
    expect(api.exportWiki).toHaveBeenCalledWith("/tmp/vault", true, "default");

    const d = await runDiscordSyncAction(api, "default");
    expect(d).toEqual({ ok: true, text: "Synced <:omh_book:987654321098765432>" });
    expect(api.syncDiscordEmoji).toHaveBeenCalledWith("default");

    const s = await runSlackIconsAction(api, "/tmp/icons", "default");
    expect(s).toEqual({ ok: true, text: "Saved SVG & PNG to /tmp/icons" });
    expect(api.exportIcons).toHaveBeenCalledWith("/tmp/icons", "default");
  });

  it("surfaces bridge errors cleanly as non-ok notes", async () => {
    const api = mockApi({
      syncDiscordEmoji: vi.fn(async () => {
        throw { code: "discord_auth_failed", message: "Discord rejected the configured bot token." };
      }),
    });
    const d = await runDiscordSyncAction(api, "default");
    expect(d.ok).toBe(false);
    expect(d.text).toContain("Discord rejected the configured bot token.");
  });

  it("drops stale summary replies when sequence, bot, or mounted flag no longer matches", () => {
    expect(isCurrentMemoryReply(2, 2, "kami", "kami", true)).toBe(true);
    expect(isCurrentMemoryReply(1, 2, "kami", "kami", true)).toBe(false);
    expect(isCurrentMemoryReply(2, 2, "default", "kami", true)).toBe(false);
    expect(isCurrentMemoryReply(2, 2, "kami", "kami", false)).toBe(false);
  });

  it("locks busy before opening folder picker, prevents overlapping pickers, and cleans up on cancel/error", async () => {
    type Busy = "reflect" | "wiki" | "discord" | "slack" | null;
    let busy: Busy = null;
    const states: Busy[] = [];
    const notes: ({ ok: boolean; text: string } | null)[] = [];
    let resolvePick!: (v: string | null) => void;
    const chooseFolder = vi.fn(
      () =>
        new Promise<string | null>((res) => {
          resolvePick = res;
        }),
    );
    const run = vi.fn(async (folder: string) => ({ ok: true, text: `ok:${folder}` }));

    const first = runGuardedFolderExport({
      kind: "wiki",
      targetBot: "default",
      getBusy: () => busy,
      setBusy: (n) => {
        busy = n;
        states.push(n);
      },
      chooseFolder,
      run,
      isStillActive: () => true,
      onNote: (n) => notes.push(n),
      onPickError: () => ({ ok: false, text: "pick-error" }),
    });

    // Busy is set synchronously before awaiting the folder picker; a second click is ignored
    expect(busy).toBe("wiki");
    await runGuardedFolderExport({
      kind: "slack",
      targetBot: "default",
      getBusy: () => busy,
      setBusy: (n) => {
        busy = n;
        states.push(n);
      },
      chooseFolder,
      run,
      isStillActive: () => true,
      onNote: (n) => notes.push(n),
      onPickError: () => ({ ok: false, text: "pick-error" }),
    });
    expect(chooseFolder).toHaveBeenCalledTimes(1);

    // Cancelling the picker clears busy and never calls run()
    resolvePick(null);
    await first;
    expect(busy).toBeNull();
    expect(run).not.toHaveBeenCalled();
    expect(states).toEqual(["wiki", null]);

    // Throwing from picker surfaces error note and clears busy
    const failing = runGuardedFolderExport({
      kind: "slack",
      targetBot: "default",
      getBusy: () => busy,
      setBusy: (n) => {
        busy = n;
      },
      chooseFolder: async () => {
        throw new Error("dialog failed");
      },
      run,
      isStillActive: () => true,
      onNote: (n) => notes.push(n),
      onPickError: () => ({ ok: false, text: "pick-error" }),
    });
    await failing;
    expect(busy).toBeNull();
    expect(notes.at(-1)).toEqual({ ok: false, text: "pick-error" });
  });
});
