import { afterEach, describe, expect, it, vi } from "vitest";
import { isValidElement, type ReactElement } from "react";
import { detectLang, DICT, LANG_KEY, LANGS, listText, readLang, setLang, t, tx, type Key } from "./index";

const slots = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
const keys = Object.keys(DICT.en) as Key[];

describe("i18n", () => {
  afterEach(() => setLang("en"));

  it("carries every key in en, ko, ja and zh, none empty", () => {
    expect(LANGS).toEqual(["en", "ko", "ja", "zh"]);
    for (const l of LANGS) {
      expect(Object.keys(DICT[l]).sort(), l).toEqual([...keys].sort());
      for (const k of keys) expect(DICT[l][k].trim(), `${l} ${k}`).not.toBe("");
    }
  });

  it("keeps start lowercase in every language while translating the welcome message", () => {
    for (const l of LANGS) expect(t("gate.welcomeStart", undefined, l), l).toBe("start");
    expect(new Set(LANGS.map((l) => t("gate.promise", undefined, l))).size).toBe(LANGS.length);
  });

  it("puts no Korean particle right after a placeholder, which would depend on what fills it", () => {
    // "{version}이" reads "0.1.2이": a particle's form follows the last sound of the word before it, which a placeholder
    // does not know; a noun goes between ("{version} 버전이"). The keys below predate this check (main, 2026-11-29);
    // every other key, and every key added from now on, must pass.
    const before = new Set<string>([
    "plans.noneHow", "sessions.firstSend", "sessions.firstStart", "sessions.pressStart", "ss.missingOnly",
    "bp.tooBig", "pf.fix.intents", "pv.opened", "pv.manual", "pv.openFailed", "ab.nameReserved", "ab.nameOmh",
    "ab.checkList", "ab.createWhat", "ab.exitCode", "ab.unconfirmedRunning", "ab.omhSetupFailed",
    "ab.templateSkillMissing", "ab.templateUnreadable", "ab.templateSendFailed",
    "ab.omhUnavailable", "ab.created", "ab.createdApplied", "ab.held", "bp.templateWaits", "row.restartWith",
    "rs.busyTitle", "rs.failed", "plug.sheet.reload", "plug.sheet.needsRestart1", "plug.sheet.loadFailed",
    "tl.offline", "cn.manual", "cn.openFailed", "ty.writing", "note.approval", "note.question", "note.error",
    "pn.where", "pn.ran", "pn.noRuns", "pn.worked", "pn.foot", "pl.where", "ss.agentCouldNotStart",
    "ss.agentNotRunning", "ctl.queuedTip", "ss.couldNotStartWhy", "ss.signedOut", "ss.stopIn", "ss.stopQ",
    "ss.termFresh", "ss.missing", "ss.noChatMode", "ss.modelNextTip", "ss.gone",
    "peer.fail.timeout", "peer.fail.dropped", "peer.chipTip", "thread.newHint", "watch.form.hint",
    "thread.cmdHint", "thread.newWith", "remote.authOnServer",
    ]);
    const particle = /\{\w+\}(?:으로|이|가|을|를|은|는|로|와|과)/;
    for (const k of keys) if (!before.has(k)) expect(DICT.ko[k], `ko ${k}`).not.toMatch(particle);
    // the list only shrinks: a key fixed since is taken off it
    for (const k of before) expect(DICT.ko[k as Key], `ko ${k} is fixed: take it off the list`).toMatch(particle);
  });

  it("keeps each key's {slots} the same in every language", () => {
    for (const l of LANGS) for (const k of keys) expect(slots(DICT[l][k]), `${l} ${k}`).toEqual(slots(DICT.en[k]));
  });

  it("keeps setting values, the agents' mode names and technical terms in English in every language", () => {
    // demo 2026-11-16: what needs no translation stays as written (a translated term hides which setting it is)
    const same = ["ctl.mode.ask", "ctl.mode.plan", "ctl.mode.acceptEdits", "ctl.mode.readOnly", "ctl.mode.auto",
      "pn.diff", "pn.worktree", "pn.worktrees", "pn.detached", "rn.chainHead", "rn.fallback", "graph.effort", "graph.main",
      "term.scrollback", "term.gpu", "look.graphite", "look.ocean", "look.forest", "look.sunset", "look.rose", "look.amethyst"] as const;
    for (const l of LANGS) for (const k of same) expect(DICT[l][k], `${l} ${k}`).toBe(DICT.en[k]);
    const banned = /노력|스티어링|워크트리|변경 내용|종료 코드|스크롤백|ステア|ワークツリー|終了コード|差分|引导|工作树|退出码|差异|游离|回滚行数|令牌|外壳/;
    for (const l of LANGS) for (const [k, v] of Object.entries(DICT[l])) expect(v, `${l} ${k}`).not.toMatch(banned);
  });

  it("writes Korean in the polite 해요 style, never the formal 습니다 ending", () => {
    for (const [k, v] of Object.entries(DICT.ko)) expect(v, k).not.toMatch(/니다[.\s,)"]|니다$/);
  });

  it("names the bot in the lost-turn note without a 이(가) fallback particle", () => {
    for (const k of ["lost.paused", "lost.after", "lost.failed"] as const) expect(DICT.ko[k], k).not.toMatch(/\([이을은과]\)|\((가|를|는|와)\)/);
    expect(t("lost.paused", { bot: "OMH TUI" }, "ko")).toMatch(/^OMH TUI의 턴이 /);
  });

  it("names the run list Plans: 계획, 計画, 计划", () => {
    expect(LANGS.map((l) => t("plans.tab", undefined, l))).toEqual(["Plans", "계획", "計画", "计划"]);
  });

  it("fills slots, and leaves a slot it has no value for as written", () => {
    expect(t("graph.done", { done: 3, total: 7 })).toBe("3 of 7 done");
    expect(t("graph.done", { done: 3 })).toBe("3 of {total} done");
    setLang("ko");
    expect(t("graph.done", { done: 3, total: 7 })).toBe("7개 중 3개 완료");
  });

  it("uses the stored language; with none, an onboarded install stays English", () => {
    const store = (v: string | null) => ({ getItem: (k: string) => (k === LANG_KEY ? v : k === "omher.onboarded" ? "1" : null) });
    expect(readLang(store(null), ["zh-CN"])).toBe("en");
    expect(readLang(store("ja"), ["zh-CN"])).toBe("ja");
    expect(readLang(store("fr"), ["ko"])).toBe("en");
    expect(readLang(undefined, ["ko"])).toBe("en");
    expect(
      readLang({
        getItem: () => {
          throw new Error("no storage");
        },
      }),
    ).toBe("en");
  });

  it("on a first run (nothing stored, not onboarded) takes the system's language; any zh-* is zh", () => {
    const fresh = { getItem: () => null };
    expect(readLang(fresh, ["zh-CN", "en-US"])).toBe("zh");
    expect(readLang(fresh, ["zh-TW"])).toBe("zh");
    expect(readLang(fresh, ["zh-Hans-CN"])).toBe("zh");
    expect(readLang(fresh, ["ja-JP"])).toBe("ja");
    expect(readLang(fresh, ["ko-KR"])).toBe("ko");
    expect(readLang(fresh, ["fr-FR", "de"])).toBe("en");
    expect(readLang(fresh, ["fr-FR", "ko"])).toBe("ko");
    expect(readLang(fresh, [])).toBe("en");
    expect(detectLang(["en-GB", "zh-CN"])).toBe("en");
    expect(detectLang([])).toBe("en");
  });

  it("uses browser preferences on first run and falls back to English without a browser", () => {
    const fresh = { getItem: () => null };
    try {
      vi.stubGlobal("navigator", { languages: ["fr-FR", "ko-KR"], language: "fr-FR" });
      expect(readLang(fresh)).toBe("ko");
      vi.stubGlobal("navigator", undefined);
      expect(readLang(fresh)).toBe("en");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("sets <html lang> with the language (zh is zh-CN)", () => {
    const doc = { documentElement: { lang: "en" } };
    const g = globalThis as { document?: unknown };
    const had = g.document;
    g.document = doc;
    try {
      setLang("zh");
      expect(doc.documentElement.lang).toBe("zh-CN");
      setLang("ja");
      expect(doc.documentElement.lang).toBe("ja");
    } finally {
      g.document = had;
    }
  });

  it("tx keeps markup in a slot and the translation's word order", () => {
    setLang("zh");
    const out = tx("pv.manual", { cmd: "CMD" }) as ReactElement<{ children: unknown[] }>;
    expect(isValidElement(out)).toBe(true);
    const flat = (n: unknown): string =>
      Array.isArray(n) ? n.map(flat).join("") : isValidElement(n) ? flat((n.props as { children?: unknown }).children) : String(n ?? "");
    expect(flat(out.props.children)).toBe("请在终端中运行 CMD。");
  });

  it("joins a list the way each language does", () => {
    expect(listText(["Slack", "Discord", "Telegram"], "en")).toBe("Slack, Discord and Telegram");
    expect(listText(["Slack", "Discord"], "zh")).toBe("Slack和Discord");
  });

  it("keeps brand, model and command names in Latin in every language", () => {
    for (const l of LANGS) {
      for (const k of ["omh.pop.body", "update.thenMixed", "acc.headerLine", "gate.step1Text", "cmp.skillHint"] as Key[]) {
        for (const name of DICT.en[k].match(/Claude Code|Codex|Hermes|oh-my-hermes|omher|OmO|pi\b/g) ?? []) expect(DICT[l][k], `${l} ${k}`).toContain(name);
      }
    }
  });

  it("the terminal's contrast hints promise 4.5:1 for text colours and say dim text can stay below it", () => {
    for (const l of LANGS) {
      for (const k of ["term.contrastAutoHint", "term.contrastHighHint"] as Key[]) {
        expect(DICT[l][k], `${l} ${k}`).toContain("4.5:1");
        expect(DICT[l][k], `${l} ${k}`).toMatch(/dim/i);
      }
      expect(DICT[l]["term.contrastThemeHint"], l).not.toMatch(/dim|4\.5/i);
    }
    expect(DICT.en["term.contrastHighHint"]).toBe("Text colours are lifted to 4.5:1 on every background. Dim text can stay below that.");
  });

  it("ko never prints a particle fallback such as 을(를) or (으)로 after a name, and says 셸 in a sentence", () => {
    // a name's particle cannot be picked from a slot, so the sentence is phrased to need none after it
    const fallback = /을\(를\)|를\(을\)|이\(가\)|가\(이\)|은\(는\)|는\(은\)|와\(과\)|과\(와\)|\(으\)로|\(이\)라/;
    // lost.paused is the chat lane's sentence; it is rewritten there
    for (const k of keys.filter((k) => k !== "lost.paused")) expect(DICT.ko[k], k).not.toMatch(fallback);
    for (const k of keys) expect(DICT.ko[k].replace(/\{\w+\}/g, ""), k).not.toMatch(/\bshell\b/);
    setLang("ko");
    expect(t("ag.cardTitle", { name: "Cursor Agent" })).toBe("Cursor Agent 추가할까요?");
    expect(t("apps.confirmRemove", { name: "Linear", bot: "Kami" })).toMatch(/^Kami에서 Linear 앱을 제거할까요\?/);
    expect(t("acc.switched", { cli: "Codex", to: "Work", from: "This computer", reset: "" })).toBe("새 세션의 Codex 계정을 바꿨어요: Work (This computer 한도 도달)");
  });

  it("writes Simplified, not Traditional, Chinese", () => {
    // 窗 is the same character in both scripts (Simplified 窗口); 視 alone still catches the Traditional 視窗
    const traditional = /[們這個說時麼對會還點開關發連線帳號設處於與為將應單選擇檔顯視鍵輸]/;
    for (const k of keys) expect(DICT.zh[k], k).not.toMatch(traditional);
  });

  it("zh calls a bot's reply 回复, and Settings descriptions end with 。", () => {
    for (const k of ["sounds.hint", "set.reasoningHint", "key.stop", "row.answering", "ss.answering", "note.failed"] as Key[]) {
      expect(DICT.zh[k], k).toContain("回复");
      expect(DICT.zh[k], k).not.toContain("回答");
    }
    const hints = keys.filter((k) => /^(set|look)\.\w*Hint2?$/.test(k) || ["sounds.hint", "lang.hint", "set.profileDefault", "set.profileHere"].includes(k));
    for (const k of hints) expect(DICT.zh[k], k).toMatch(/。$/);
  });
});
