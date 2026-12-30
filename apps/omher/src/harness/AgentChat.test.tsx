import { afterEach, describe, expect, it } from "vitest";
import { LANGS, setLang, t } from "../i18n";
import { emptySessionNotice } from "./AgentChat";

afterEach(() => {
  setLang("en");
});

describe("emptySessionNotice", () => {
  it("names the link when idle and while working across all locales", () => {
    for (const l of LANGS) {
      setLang(l);
      for (const hasOverlay of [false, true]) {
        expect(
          emptySessionNotice({
            res: { session: null, why: "linked" },
            own: true,
            narrow: false,
            hasOverlay,
          }),
          `${l} hasOverlay=${hasOverlay}`,
        ).toEqual({ text: t("tchat.linked"), why: "linked" });
      }
    }
  });

  it("keeps tchat.empty when no file exists yet and hides it while working", () => {
    expect(
      emptySessionNotice({
        res: { session: null },
        own: true,
        narrow: false,
        hasOverlay: false,
      }),
    ).toEqual({ text: t("tchat.empty"), why: "empty" });

    expect(
      emptySessionNotice({
        res: { session: null },
        own: true,
        narrow: false,
        hasOverlay: true,
      }),
    ).toBeNull();
  });

  it("keeps harness.noCli for missing remote fanout sessions when idle", () => {
    expect(
      emptySessionNotice({
        res: { session: null, why: "no_cli_session", executor: "codex" },
        own: false,
        narrow: false,
        hasOverlay: false,
      }),
    ).toEqual({ text: t("harness.noCli", { agent: "Codex" }), why: "no_cli_session" });
  });

  it("returns null once a session is loaded even if why was previously set", () => {
    expect(
      emptySessionNotice({
        res: {
          session: { kind: "claude", prompt: "hi", steps: [], answer: "", children: [], items: [] },
          why: "linked",
        },
        own: true,
        narrow: false,
        hasOverlay: false,
      }),
    ).toBeNull();
  });
});
