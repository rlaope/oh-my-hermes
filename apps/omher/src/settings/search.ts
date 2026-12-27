// Settings search: the field at the top of the Settings list finds pages and the settings on them. Each page, and each
// setting row or section heading with a label, is one entry: its title, the page it is on, and an alias string of
// extra words (in the four dictionaries next to the title's key; the Korean, Japanese and Chinese ones carry the
// English words too, so English finds a setting in any language).
//
// Matching: the query and the text are compared as every list search here compares them (`searchKey`: case
// ignored, Unicode composed, so a decomposed (NFD) query matches) and with white space taken out, so "다크 모드"
// finds "다크모드" and the other way round. The query is split into words and every word must be found somewhere in
// the entry. Ranking: the exact title, then a title that starts with the query, then one that holds it, then entries
// whose words all sit in the title or the page name, and last those that need the alias; ties keep the Settings order.
//
// Only what is shown is offered. The pages render one at a time, so the rows cannot be read from the screen; they are
// listed here, each with the same condition its page shows it under (`when`), and the keyboard shortcuts come from
// the same list the General page draws (`shortcuts.ts`). search.test.ts reads the pages' source and fails when a
// labelled row or heading has no entry here, when an entry names a row its page no longer has, or when a row behind
// a platform or mode check is listed without that condition.
import { t, type Key } from "../i18n";
import { searchKey } from "../lib/textMatch";
import { SHORTCUTS } from "./shortcuts";

/** What the conditions read: the platform, the server mode, whether this computer listed its shells, whether it keeps terminal themes as files, the bots. */
export type SearchCtx = {
  mac: boolean;
  remote: boolean;
  shells: boolean;
  themes: boolean;
  /** A phone's browser on a server: it has no Connections page. */
  phone?: boolean;
  bots: readonly { name: string; display_name: string }[];
};

/** A row shown only on macOS, only in remote-only mode, only off it, only once this computer's shells are known, or
 *  only where terminal themes can be files. */
export type When = "mac" | "remote" | "local" | "shells" | "themes";

const HOLDS: Record<When, (c: SearchCtx) => boolean> = {
  mac: (c) => c.mac,
  remote: (c) => c.remote,
  local: (c) => !c.remote,
  shells: (c) => c.shells,
  themes: (c) => c.themes,
};

export type RowDef = { title: Key; alias: Key; when?: When };
/** The General page's keyboard rows, from `SHORTCUTS`. */
const KEYBOARD = "keyboard";

/** The labelled rows and headings of each page, in the order the page shows them. */
export const SETTING_ROWS: Record<"accounts" | "bot" | "general" | "usage" | "memory" | "terminal" | "agents" | "connections" | "providers" | "computer", readonly (RowDef | typeof KEYBOARD)[]> = {
  accounts: [{ title: "acc.gh.title", alias: "acc.gh.titleAlias" }],
  bot: [
    { title: "bp.threadMode", alias: "bp.threadModeAlias" },
    { title: "bp.persona", alias: "bp.personaAlias" },
    { title: "bp.memory", alias: "bp.memoryAlias" },
    { title: "bp.automations", alias: "bp.automationsAlias" },
    { title: "bp.elsewhere", alias: "bp.elsewhereAlias" },
    { title: "bp.threads", alias: "bp.threadsAlias" },
    { title: "set.profile", alias: "set.profileAlias" },
    { title: "set.profileId", alias: "set.profileIdAlias" },
    { title: "set.model", alias: "set.modelAlias" },
    { title: "set.modelMain", alias: "set.modelMainAlias" },
    { title: "set.reasoning", alias: "set.reasoningAlias" },
    { title: "set.change", alias: "set.changeAlias" },
    { title: "set.work", alias: "set.workAlias" },
    { title: "set.mainChat", alias: "set.mainChatAlias" },
    { title: "set.routines", alias: "set.routinesAlias" },
    { title: "set.askBefore", alias: "set.askBeforeAlias" },
    { title: "wait.title", alias: "wait.alias" },
    { title: "set.useComputer", alias: "set.useComputerAlias" },
  ],
  general: [
    { title: "set.appearance", alias: "set.appearanceAlias" },
    { title: "look.theme", alias: "look.themeAlias" },
    { title: "look.colour", alias: "look.colourAlias" },
    { title: "look.bubbles", alias: "look.bubblesAlias" },
    { title: "look.size", alias: "look.sizeAlias" },
    { title: "look.zoom", alias: "look.zoomAlias" },
    { title: "look.extras", alias: "look.extrasAlias" },
    { title: "look.aura", alias: "look.auraAlias" },
    { title: "look.blobs", alias: "look.blobsAlias" },
    { title: "look.her", alias: "look.herAlias" },
    { title: "layout.section", alias: "layout.sectionAlias" },
    { title: "layout.view", alias: "layout.viewAlias" },
    { title: "layout.opsBar", alias: "layout.opsBarAlias" },
    { title: "layout.sidebarCompact", alias: "layout.sidebarCompactAlias" },
    { title: "layout.guide", alias: "layout.guideAlias" },
    { title: "lang.title", alias: "lang.titleAlias" },
    { title: "set.notifications", alias: "set.notificationsAlias" },
    { title: "set.notify", alias: "set.notifyAlias" },
    { title: "set.notifyErrors", alias: "set.notifyErrorsAlias" },
    { title: "sounds.title", alias: "sounds.titleAlias" },
    { title: "disk.setting", alias: "disk.settingAlias" },
    { title: "cpu.setting", alias: "cpu.settingAlias" },
    { title: "phoneApp.title", alias: "phoneApp.alias", when: "local" },
    { title: "set.sidebar", alias: "set.sidebarAlias" },
    { title: "tasks.barSetting", alias: "tasks.barSettingAlias" },
    { title: "set.hoverCards", alias: "set.hoverCardsAlias" },
    { title: "set.system", alias: "set.systemAlias" },
    { title: "autostart.title", alias: "autostart.titleAlias" },
    { title: "win.close", alias: "win.closeAlias" },
    { title: "awake.title", alias: "awake.titleAlias" },
    { title: "set.keyboard", alias: "set.keyboardAlias" },
    KEYBOARD,
    { title: "upd.row", alias: "upd.rowAlias" },
    { title: "upd.omh", alias: "upd.omhAlias", when: "local" },
    { title: "upd.hermes", alias: "upd.hermesAlias", when: "local" },
    { title: "wn.row", alias: "wn.rowAlias" },
    { title: "report.row", alias: "report.rowAlias" },
    { title: "feedback.row", alias: "feedback.rowAlias" },
    { title: "trace.row", alias: "trace.rowAlias" },
    { title: "set.hermesHome", alias: "set.hermesHomeAlias" },
    { title: "set.hermesVersion", alias: "set.hermesVersionAlias", when: "remote" },
    { title: "set.connection", alias: "set.connectionAlias" },
    { title: "remote.server", alias: "remote.serverAlias", when: "remote" },
    { title: "remote.change", alias: "remote.changeAlias", when: "remote" },
    { title: "remote.useHere", alias: "remote.useHereAlias", when: "remote" },
    { title: "ud.section", alias: "ud.sectionAlias" },
    { title: "ud.modeTitle", alias: "ud.modeAlias" },
    { title: "ud.grantsTitle", alias: "ud.grantsAlias" },
    { title: "peer.machines", alias: "peer.machinesAlias" },
    { title: "peer.add", alias: "peer.addAlias", when: "local" },
  ],
  usage: [
    { title: "use.setMeters", alias: "use.setMetersAlias" },
    { title: "use.setSources", alias: "use.setSourcesAlias" },
  ],
  memory: [
    { title: "mem.sectionStore", alias: "mem.sectionStoreAlias" },
    { title: "mem.reflectTitle", alias: "mem.reflectTitleAlias" },
    { title: "mem.wikiTitle", alias: "mem.wikiTitleAlias" },
    { title: "mem.sectionIcons", alias: "mem.sectionIconsAlias" },
    { title: "mem.discordTitle", alias: "mem.discordTitleAlias" },
    { title: "mem.slackTitle", alias: "mem.slackTitleAlias" },
  ],
  terminal: [
    { title: "term.theme", alias: "term.themeAlias" },
    { title: "term.bg", alias: "term.bgAlias", when: "themes" },
    { title: "term.text", alias: "term.textAlias" },
    { title: "term.font", alias: "term.fontAlias" },
    { title: "term.fontSize", alias: "term.fontSizeAlias" },
    { title: "term.lineHeight", alias: "term.lineHeightAlias" },
    { title: "term.contrast", alias: "term.contrastAlias" },
    { title: "term.padding", alias: "term.paddingAlias" },
    { title: "term.dim", alias: "term.dimAlias" },
    { title: "term.cursor", alias: "term.cursorAlias" },
    { title: "term.cursorStyle", alias: "term.cursorStyleAlias" },
    { title: "term.blink", alias: "term.blinkAlias" },
    { title: "term.more", alias: "term.moreAlias" },
    { title: "term.defaultShell", alias: "term.defaultShellAlias", when: "shells" },
    { title: "term.scrollback", alias: "term.scrollbackAlias" },
    { title: "term.optionMeta", alias: "term.optionMetaAlias", when: "mac" },
    { title: "term.gpu", alias: "term.gpuAlias" },
    { title: "term.kittyKeys", alias: "term.kittyKeysAlias" },
    { title: "term.images", alias: "term.imagesAlias" },
    { title: "term.agentAsks", alias: "term.agentAsksAlias" },
    { title: "term.ports", alias: "term.portsAlias" },
    { title: "term.portPreview", alias: "term.portPreviewAlias" },
    { title: "term.folderGit", alias: "term.folderGitAlias" },
    { title: "term.overlapWarn", alias: "term.overlapWarnAlias" },
    { title: "term.claudeHooks", alias: "term.claudeHooksAlias" },
    { title: "term.fileLinks", alias: "term.fileLinksAlias" },
    { title: "term.remoteTerms", alias: "term.remoteTermsAlias" },
    { title: "term.moveConv", alias: "term.moveConvAlias" },
    { title: "term.agentCli", alias: "term.agentCliAlias" },
    { title: "term.autoTileSplit", alias: "term.autoTileSplitAlias" },
    { title: "term.vimPaneKeys", alias: "term.vimPaneKeysAlias" },
    { title: "term.focusBorder", alias: "term.focusBorderAlias" },
    { title: "term.clipboard", alias: "term.clipboardAlias" },
    { title: "term.copyOnSelect", alias: "term.copyOnSelectAlias" },
    { title: "term.rightClickPaste", alias: "term.rightClickPasteAlias" },
    { title: "term.confirmPaste", alias: "term.confirmPasteAlias" },
    { title: "term.programResume", alias: "term.programResumeAlias" },
    { title: "term.shellIntegration", alias: "term.shellIntegrationAlias" },
    { title: "term.osc52", alias: "term.osc52Alias" },
    { title: "term.history", alias: "term.historyAlias" },
    { title: "term.keepHistory", alias: "term.keepHistoryAlias" },
    { title: "term.keepOnUpdate", alias: "term.keepOnUpdateAlias", when: "mac" },
    { title: "term.undoClose", alias: "term.undoCloseAlias" },
  ],
  agents: [
    { title: "ag.offered", alias: "ag.offeredAlias" },
    { title: "ag.catalog", alias: "ag.catalogAlias" },
    { title: "ag.yours", alias: "ag.yoursAlias" },
    { title: "ag.reg.title", alias: "ag.reg.titleAlias" },
  ],
  connections: [],
  providers: [],
  computer: [
    { title: "cu.thisComputer", alias: "cu.thisComputerAlias", when: "local" },
    { title: "cu.bots", alias: "cu.botsAlias", when: "local" },
  ],
};

/** The App pages, in the Settings list's order (Accounts and the bots come before them). */
const APP_PAGES = [
  { id: "general", title: "set.general", alias: "set.generalAlias" },
  { id: "usage", title: "set.usage", alias: "set.usageAlias" },
  { id: "memory", title: "set.memory", alias: "set.memoryAlias" },
  { id: "terminal", title: "set.terminal", alias: "set.terminalAlias" },
  { id: "agents", title: "set.agents", alias: "set.agentsAlias" },
  { id: "connections", title: "set.connections", alias: "set.connectionsAlias" },
  { id: "providers", title: "set.providers", alias: "set.providersAlias" },
  { id: "computer", title: "set.computer", alias: "set.computerAlias" },
] as const satisfies readonly { id: keyof typeof SETTING_ROWS; title: Key; alias: Key }[];

export type SearchEntry = {
  /** Unique in the list. */
  id: string;
  /** The Settings page it opens (`openSettings`). */
  page: string;
  title: string;
  /** The page it is on (for a page: its group in the list). */
  where: string;
  alias: string;
  /** The row's title as the page shows it, to scroll to; none for a page. */
  row?: string;
};

/** Every entry the Settings list offers now, in its order. */
export function settingsEntries(c: SearchCtx): SearchEntry[] {
  const out: SearchEntry[] = [];
  const rows = (page: string, where: string, defs: readonly (RowDef | typeof KEYBOARD)[]) => {
    for (const d of defs) {
      if (d === KEYBOARD) {
        for (const [keys, what] of SHORTCUTS) {
          const title = t(what);
          out.push({ id: `${page}:${what}`, page, title, where, alias: `${keys} ${t("set.keyboardAlias")}`, row: title });
        }
      } else if (!d.when || HOLDS[d.when](c)) {
        const title = t(d.title);
        out.push({ id: `${page}:${d.title}`, page, title, where, alias: t(d.alias), row: title });
      }
    }
  };
  const accounts = t("nav.accounts");
  out.push({ id: "accounts", page: "accounts", title: accounts, where: t("set.you"), alias: t("nav.accountsAlias") });
  rows("accounts", accounts, SETTING_ROWS.accounts);
  out.push({ id: "bots", page: "bots", title: t("set.allBots"), where: t("set.bots"), alias: t("set.allBotsAlias") });
  for (const b of c.bots) {
    const page = `bot:${b.name}`;
    out.push({ id: page, page, title: b.display_name, where: t("set.bots"), alias: `${b.name} ${t("set.botPageAlias")}` });
    rows(page, b.display_name, SETTING_ROWS.bot);
  }
  for (const p of APP_PAGES) {
    if (p.id === "connections" && c.phone) continue;
    const title = t(p.title);
    out.push({ id: p.id, page: p.id, title, where: t("set.app"), alias: t(p.alias) });
    rows(p.id, title, SETTING_ROWS[p.id]);
  }
  return out;
}

/** `text` as the search compares it: `searchKey`, white space taken out. */
const flat = (text: string) => searchKey(text).replace(/\s+/gu, "");

/** Where `e` ranks for `query` (0 first), or `null` when some word of the query is not in it. */
export function rank(e: SearchEntry, query: string): number | null {
  const words = searchKey(query).split(/\s+/u).filter(Boolean).map(flat);
  if (!words.length) return null;
  const title = flat(e.title);
  const where = flat(e.where);
  const alias = flat(e.alias);
  if (!words.every((w) => title.includes(w) || where.includes(w) || alias.includes(w))) return null;
  const q = words.join("");
  if (title === q) return 0;
  if (title.startsWith(q)) return 1;
  if (title.includes(q)) return 2;
  if (words.every((w) => title.includes(w) || where.includes(w))) return 3;
  return 4;
}

/** The entries `query` finds, best first, ties in the Settings order. */
export function searchSettings(entries: readonly SearchEntry[], query: string): SearchEntry[] {
  return entries
    .map((e, i) => ({ e, i, r: rank(e, query) }))
    .filter((x): x is { e: SearchEntry; i: number; r: number } => x.r !== null)
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .map((x) => x.e);
}
