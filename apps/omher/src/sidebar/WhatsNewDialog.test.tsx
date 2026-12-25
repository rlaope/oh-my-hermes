import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { setLang, t } from "../i18n";
import { WhatsNewContent } from "./WhatsNewDialog";
import { WHATS_NEW } from "./whatsNew";

describe("WhatsNewContent", () => {
  afterEach(() => setLang("en"));

  it("renders the version heading, bundled bullets, Got it button, and release notes link", () => {
    const html = renderToStaticMarkup(<WhatsNewContent version="1.3.10" onClose={() => {}} />);
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain('data-testid="whats-new-dialog"');
    expect(html).toContain("What&#x27;s new in 1.3.10");
    expect(html).toContain(">Got it</button>");
    expect(html).toContain(">Full release notes</button>");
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

  it("renders a safe empty fallback if opened manually for an uncatalogued version", () => {
    const html = renderToStaticMarkup(<WhatsNewContent version="0.0.0-dev" onClose={() => {}} />);
    expect(html).toContain('data-testid="whats-new-empty"');
    expect(html).toContain("0.0.0-dev");
    expect(html).not.toContain('data-testid="whats-new-list"');
  });
});
