import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { setLang, t } from "../i18n";
import { WhatsNewContent } from "./WhatsNewDialog";
import { WHATS_NEW, whatsNewItems } from "./whatsNew";

describe("WhatsNewContent", () => {
  afterEach(() => setLang("en"));

  it("renders the version heading, bundled bullets, Got it button, and release notes link", () => {
    const html = renderToStaticMarkup(<WhatsNewContent version="1.3.10" onClose={() => {}} />);
    for (const fragment of [
      'role="dialog"', 'aria-modal="true"', 'data-testid="whats-new-dialog"', "What&#x27;s new in 1.3.10",
      ">Got it</button>", ">Full release notes</button>",
    ]) expect(html).toContain(fragment);
    for (const item of WHATS_NEW["1.3.10"]) {
      const escaped = item.replace(/'/g, "&#x27;");
      expect(html).toContain(escaped);
    }
  });

  it("localizes the frame chrome across languages", () => {
    for (const lang of ["ko", "ja", "zh"] as const) {
      setLang(lang);
      const html = renderToStaticMarkup(<WhatsNewContent version="1.3.10" onClose={() => {}} />);
      expect(html).toContain(t("wn.title", { version: "1.3.10" }));
      expect(html).toContain(t("wn.gotIt"));
      expect(html).toContain(t("wn.releaseNotes"));
    }
  });

  it("changes the release body with the dialog language without reloading the catalog", () => {
    const first = { ko: "승인 카드", ja: "承認カード", zh: "审批卡片", en: "Approval cards" };
    for (const language of ["ko", "ja", "zh", "en"] as const) {
      setLang(language);
      const html = renderToStaticMarkup(<WhatsNewContent version="1.3.10" onClose={() => {}} />);
      expect(html).toContain(`<li>${first[language]}`);
      if (language !== "en") expect(html).not.toContain(WHATS_NEW["1.3.10"][0]);
    }
  });

  it("covers every release in all three translations and keeps English as the default", () => {
    setLang("ko");
    for (const [version, english] of Object.entries(WHATS_NEW)) {
      expect(whatsNewItems(` ${version} `)).toEqual(english);
      for (const language of ["ko", "ja", "zh"] as const) {
        const items = whatsNewItems(version, language);
        expect(items).toHaveLength(english.length);
        expect(new Set(items).size).toBe(items.length);
        for (const line of items) {
          expect(line).toMatch({ ko: /[가-힣]/, ja: /[ぁ-ん]/, zh: /[一-龥]/ }[language]);
          expect(line).not.toMatch(/[\r\n]/);
          expect(line.length).toBeLessThanOrEqual(120);
        }
        expect(whatsNewItems("0.0.0-dev", language)).toEqual([]);
      }
    }
  });

  it("renders a safe empty fallback if opened manually for an uncatalogued version", () => {
    const html = renderToStaticMarkup(<WhatsNewContent version="0.0.0-dev" onClose={() => {}} />);
    expect(html).toContain('data-testid="whats-new-empty"');
    expect(html).toContain("0.0.0-dev");
    expect(html).not.toContain('data-testid="whats-new-list"');
  });
});
