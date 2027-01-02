import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { DICT, LANGS, setLang, type Key } from "../i18n";
import { rank, searchSettings, settingsEntries, SETTING_ROWS, type SearchCtx, type SearchEntry, type When } from "./search";
import { SHORTCUTS } from "./shortcuts";

const ctx = (over: Partial<SearchCtx> = {}): SearchCtx => ({
  mac: true,
  remote: false,
  shells: true,
  themes: true,
  bots: [{ name: "kami", display_name: "Kami" }],
  ...over,
});
const titles = (q: string, c = ctx()) => searchSettings(settingsEntries(c), q).map((e) => `${e.title} · ${e.where}`);
const entry = (title: string, where = "", alias = ""): SearchEntry => ({ id: title, page: "general", title, where, alias });

describe("Settings search: matching and ranking", () => {
  afterEach(() => setLang("en"));

  it("finds a page and its settings, the page first", () => {
    const got = titles("terminal");
    expect(got[0]).toBe("Terminal · App");
    expect(got).toContain("Font · Terminal");
  });

  it("needs every word of the query somewhere in the entry", () => {
    // "font" in the title, "terminal" in the page name
    expect(titles("terminal font")).toEqual(expect.arrayContaining(["Font · Terminal", "Font size · Terminal"]));
    expect(titles("terminal font")).not.toContain("Text size · General");
    expect(rank(entry("Font", "Terminal"), "font zzz")).toBeNull();
    expect(rank(entry("Font", "Terminal"), "   ")).toBeNull();
  });

  it("ranks the exact title, then a title starting with or holding the query, then the page name, then the alias", () => {
    const list = [
      entry("Text size", "General", "font zoom"), // alias only
      entry("Line height", "Font"), // the page name only
      entry("Default font", "Terminal"), // holds it
      entry("Font size", "Terminal"), // starts with it
      entry("Font", "Terminal"), // exact
    ];
    expect(searchSettings(list, "font").map((e) => e.title)).toEqual(["Font", "Font size", "Default font", "Line height", "Text size"]);
    expect(list.map((e) => rank(e, "FONT"))).toEqual([4, 3, 2, 1, 0]);
  });

  it("keeps the Settings order between entries that rank the same", () => {
    const got = searchSettings(settingsEntries(ctx()), "paste").map((e) => e.title);
    expect(got.indexOf("Right-click pastes")).toBeLessThan(got.indexOf("Confirm multi-line paste"));
  });

  it("ignores white space, so Korean matches with and without spaces", () => {
    setLang("ko");
    // the theme row's alias holds "다크 모드"
    for (const q of ["다크 모드", "다크모드", "다크  모드"]) expect(titles(q), q).toContain("테마 · 일반");
    // a title written with a space, typed without one
    expect(titles("줄높이")).toContain("줄 높이 · 터미널");
    expect(titles("줄 높이")[0]).toBe("줄 높이 · 터미널");
  });

  it("matches a decomposed (NFD) query and letter case as typed", () => {
    setLang("ko");
    const nfd = "글꼴".normalize("NFD");
    expect(nfd).not.toBe("글꼴");
    expect(titles(nfd)[0]).toBe("글꼴 · 터미널");
    setLang("en");
    expect(titles("FoNt")[0]).toBe("Font · Terminal");
  });

  it("finds English words in every language through the aliases", () => {
    setLang("ja");
    expect(titles("font")).toContain("フォント · ターミナル");
    setLang("zh");
    expect(titles("clipboard")).toContain("剪贴板 · 终端");
  });

  it("puts alias-only hits after title hits", () => {
    const got = searchSettings(settingsEntries(ctx()), "tray");
    const r = got.map((e) => rank(e, "tray"));
    expect(r).toEqual([...r].sort((a, b) => (a ?? 0) - (b ?? 0)));
    expect(got.find((e) => e.title === "When the window closes")).toBeTruthy();
    expect(rank(got.find((e) => e.title === "When the window closes")!, "tray")).toBe(4);
  });

  it("finds next-message suggestions on the desktop profile page only", () => {
    setLang("ko");
    for (const q of ["프롬프트", "다음 메시지", "prompt suggestions"]) {
      expect(titles(q)).toContain("다음 메시지 제안 · Kami");
      expect(titles(q, ctx({ remote: true }))).not.toContain("다음 메시지 제안 · Kami");
      expect(titles(q, ctx({ phone: true }))).not.toContain("다음 메시지 제안 · Kami");
      expect(titles(q, ctx({ wsl: true }))).not.toContain("다음 메시지 제안 · Kami");
    }
  });

  it("offers each bot's page and its settings under the bot's name", () => {
    expect(titles("kami")[0]).toBe("Kami · Bots");
    expect(titles("persona")).toContain("Persona · Kami");
    expect(titles("main model")).toEqual(["Main chat model · Kami"]);
    expect(titles("persona", ctx({ bots: [] }))).toEqual([]);
  });
});

describe("Settings search: only what is shown is offered", () => {
  it("offers a macOS-only row on macOS only", () => {
    expect(titles("option")).toContain("Option as Meta · Terminal");
    expect(titles("option", ctx({ mac: false }))).not.toContain("Option as Meta · Terminal");
  });

  it("links to the local component rows or the remote server's version, never both", () => {
    expect(titles("Hermes Agent")).toContain("Hermes Agent · General");
    expect(titles("version")).toContain("Hermes Agent · General");
    expect(titles("OMH")).toContain("OMH · General");
    const remote = settingsEntries(ctx({ remote: true })).map((entry) => entry.title);
    expect(remote).toContain("Hermes version");
    expect(remote).not.toContain("Hermes Agent");
    expect(remote).not.toContain("OMH");
  });

  it("offers the server rows in remote-only mode and the computer sections off it", () => {
    expect(titles("change server")).toEqual([]);
    expect(titles("change server", ctx({ remote: true }))[0]).toBe("Change server · General");
    expect(titles("this computer")).toContain("This computer · Computer");
    expect(titles("this computer", ctx({ remote: true }))).not.toContain("This computer · Computer");
  });

  it("offers Default shell once this computer's shells are known", () => {
    expect(titles("default shell")[0]).toBe("Default shell · Terminal");
    expect(titles("default shell", ctx({ shells: false }))).not.toContain("Default shell · Terminal");
  });

  it("takes the keyboard rows from the same list the General page draws", () => {
    const keys = settingsEntries(ctx()).filter((e) => e.id.startsWith("general:key."));
    expect(keys.map((e) => e.id)).toEqual(SHORTCUTS.map(([, what]) => `general:${what}`));
    expect(titles("shortcut split")).toContain("Split the terminal right · down · General");
  });

  it("gives every entry a unique id and a title and alias in all four languages", () => {
    const ids = settingsEntries(ctx({ remote: false })).map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const defs of Object.values(SETTING_ROWS)) {
      for (const d of defs) {
        if (typeof d === "string") continue;
        for (const l of LANGS) {
          expect(DICT[l][d.title], `${l} ${d.title}`).toBeTruthy();
          expect(DICT[l][d.alias], `${l} ${d.alias}`).toBeTruthy();
          // the other languages carry the English words too (Korean says 셸, never "shell": i18n.test.ts)
          if (l !== "en")
            for (const w of DICT.en[d.alias].split(" ")) if (!(l === "ko" && w === "shell")) expect(DICT[l][d.alias], `${l} ${d.alias}`).toContain(w);
        }
      }
    }
  });
});

// ---------------------------------------------------------------------------------------------------------------
// Registry completeness: the pages' own source, read as text
// ---------------------------------------------------------------------------------------------------------------

const SRC = join(__dirname, "..");
// line ends as the repository has them: a Windows checkout may hold CRLF, and guard() below matches across lines
const read = (p: string) => readFileSync(join(SRC, p), "utf-8").replace(/\r\n/g, "\n");
const slot = read("settings/Settings.slot.tsx");
const between = (text: string, from: string, to?: string) => {
  const a = text.indexOf(from);
  const b = to ? text.indexOf(to, a) : text.length;
  expect(a, from).toBeGreaterThanOrEqual(0);
  return text.slice(a, b);
};

/** Each page's source, as the page is drawn: its own component and the parts it renders. */
const PAGE_SOURCE: Record<keyof typeof SETTING_ROWS, string[]> = {
  accounts: [read("settings/accounts/AccountsPage.tsx"), read("settings/accounts/GithubAccounts.tsx")],
  bot: [read("settings/BotSections.tsx"), read("settings/WaitTime.tsx"), between(slot, "function BotPage(", "function BotsPage(")],
  general: [between(slot, "function GeneralPage("), read("settings/Appearance.tsx"), read("peers/RemoteMachines.tsx"), read("peers/UserDeviceSection.tsx")],
  usage: [read("settings/UsagePage.tsx")],
  memory: [read("settings/memory/MemoryPage.tsx")],
  terminal: [read("settings/terminal/TerminalPage.tsx")],
  agents: [read("settings/agents/AgentsPage.tsx")],
  connections: [read("connections/ConnectionsPage.tsx")],
  providers: [read("settings/providers/ProvidersPage.tsx")],
  computer: [read("settings/computer/ComputerPage.tsx")],
};

/** Labels on a page that are not entries, and why. */
const NOT_OFFERED: Partial<Record<keyof typeof SETTING_ROWS, Record<string, string>>> = {
  accounts: { "nav.accounts": "the page's own title: the page is the entry" },
  agents: { "ag.addTitle": "the add form's heading, shown only while the form is open" },
  connections: {
    "set.connections": "the page's own title: the page is the entry",
    "cn.agents": "a link line to Accounts, which is an entry",
    "vl.logins": "a line for each bot that opens its site logins; the page's own entry answers to login, password and the managers' names",
    "kv.keys": "a line for each bot that opens its model keys; the page's own entry answers to key and model key",
    "ak.keys": "a line for each bot that opens its app keys; the page's own entry answers to app and key",
  },
  providers: { "set.providers": "the page's own title: the page is the entry" },
  computer: {
    "set.computer": "the page's own title: the page is the entry",
    "cu.cannotTell": "a status line: what Hermes reported",
    "cu.platform": "shown only once Hermes answered",
    "cu.driver": "shown only once Hermes answered, on a supported platform",
    "cu.accessibility": "shown only once Hermes answered, on macOS with the driver",
    "cu.screenRecording": "shown only once Hermes answered, on macOS with the driver",
    "cu.hermesSaid": "an error line",
    "cu.unsupported": "a status line: this platform has no computer use",
  },
  general: {
    "peer.noMachines": "an empty-list line, not a setting",
    "ud.auditTitle": "shown only once remote local actions exist in this session",
    "wsl.section": "shown only on Windows when WSL2 distributions are installed or active",
    "wsl.activeBadge": "a status line shown only when WSL2 backend mode is active",
    "wsl.distro": "shown only on Windows when WSL2 distributions are installed",
    "wsl.useWindows": "shown only when WSL2 backend mode is active",
  },
};

type Found = { key: string; at: number; text: string };

/** The i18n keys a page's source uses as a setting row's label or a section heading, with where each sits. */
function labels(text: string): Found[] {
  const out: Found[] = [];
  const add = (re: RegExp) => {
    for (const m of text.matchAll(re)) out.push({ key: m[1], at: m.index ?? 0, text });
  };
  // <Row title={t("key")} …>, the tag's own title
  for (const m of text.matchAll(/<(?:Row|ComponentUpdateRow|SuggestionProfile)\b/g)) {
    const tag = text.slice(m.index, text.indexOf(">", text.indexOf("title=", m.index)));
    const title = /title=\{t\("([\w.-]+)"/.exec(tag);
    if (title && !tag.slice(4).includes("<")) out.push({ key: title[1], at: m.index ?? 0, text });
  }
  // a row written out: <div className="st-k"><b>{t("key")}</b>
  add(/className="st-k[^"]*">\s*<b[^>]*>\{t\("([\w.-]+)"\)\}/g);
  // a section heading, plain or with its label in a span
  add(/className="st-gh[^"]*">\s*(?:<span>)?\{t\("([\w.-]+)"\)/g);
  // Connections' groups, one line of its table each
  add(/\{ id: "[\w-]+",(?: about: "\w+",)? title: "([\w.-]+)", sub: /g);
  // Accounts › GitHub's heading
  add(/className="acc-gh">[\s\S]{0,200}?<b>\{t\("([\w.-]+)"\)\}<\/b>/g);
  return out;
}

/** The condition a label sits behind in its source, from the checks the pages use. */
function guard(f: Found): When | undefined {
  const before = f.text.slice(Math.max(0, f.at - 160), f.at);
  if (/\{desktop && \s*$/.test(before)) return "desktop";
  if (/\{remote && \(\s*$/.test(before)) return "remote";
  if (/\{!remote && \s*$/.test(before)) return "local";
  if (/isMac(Platform)?\(\) && \(\s*$/.test(before)) return "mac";
  if (/shells && shells\.length > 0 && \(\s*$/.test(before)) return "shells";
  if (/\{themeHost\(\) && \(\s*<>\s*<div $/.test(before)) return "themes";
  // the else side of a `{remote ? (…) : (` in the lines just before
  const tern = f.text.lastIndexOf("{remote ? (", f.at);
  if (tern >= 0 && f.at - tern < 600 && f.text.slice(tern, f.at).includes(") : (")) return "local";
  // the Computer page returns early in remote-only mode: what follows that branch's own return is shown off it only
  const remoteBranch = f.text.indexOf("if (remote) {\n    return (");
  if (remoteBranch >= 0 && f.at > f.text.indexOf("return (", f.text.indexOf("return (", remoteBranch) + 1)) return "local";
  if (f.text.startsWith("function GeneralPage(") && f.at > f.text.indexOf("function ServerBlock(")) return "remote";
  return undefined;
}

describe("Settings search: the registry covers every labelled row", () => {
  for (const [page, sources] of Object.entries(PAGE_SOURCE) as [keyof typeof SETTING_ROWS, string[]][]) {
    it(`${page}: every label has an entry with its page's condition, and every entry is on the page`, () => {
      const found = sources.flatMap(labels);
      const defs = SETTING_ROWS[page].filter((d) => typeof d !== "string");
      const skip = NOT_OFFERED[page] ?? {};
      const listed = new Map(defs.map((d) => [d.title as string, d.when]));
      for (const f of found) {
        if (f.key in skip) continue;
        expect(listed.has(f.key), `${page}: "${f.key}" is a labelled row with no search entry`).toBe(true);
        expect(listed.get(f.key), `${page}: "${f.key}" is shown under a condition its entry does not carry`).toBe(guard(f));
      }
      const keys = new Set(found.map((f) => f.key));
      for (const d of defs) expect(keys.has(d.title), `${page}: entry "${d.title}" names a row the page no longer has`).toBe(true);
      for (const k of Object.keys(skip)) expect(keys.has(k), `${page}: NOT_OFFERED "${k}" is not on the page`).toBe(true);
    });
  }

  it("covers the keyboard rows through SHORTCUTS, not one by one", () => {
    const general = between(slot, "function GeneralPage(");
    expect(general).toContain("{SHORTCUTS.map(([keys, what]) => (");
    // the key is the row's own i18n name: on macOS two rows show the same keys (`⌘K`), and React warns about a
    // duplicate key when the shown keys are the key
    expect(general).toContain("<Row key={what} title={t(what)}>");
  });

  it("a labelled row the registry lacks fails the check", () => {
    const page = 'function GeneralPage() {\n  <Row title={t("set.brandNew")} hint={t("x")}>';
    expect(labels(page).map((f) => f.key)).toEqual(["set.brandNew"]);
    expect(SETTING_ROWS.general.some((d) => typeof d !== "string" && (d.title as string) === "set.brandNew")).toBe(false);
    const mac = 'x\n        {isMac() && (\n          <Row title={t("term.optionMeta")} hints={[]}>';
    expect(labels(mac).map(guard)).toEqual(["mac"]);
  });
});

// the alias keys are typed: a key that is not in the dictionaries does not compile
const _typed: Key[] = Object.values(SETTING_ROWS).flatMap((d) => d.flatMap((x) => (typeof x === "string" ? [] : [x.title, x.alias])));
void _typed;
