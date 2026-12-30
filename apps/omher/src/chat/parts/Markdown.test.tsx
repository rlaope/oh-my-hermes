import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DICT, LANGS, setLang } from "../../i18n";
import * as store from "../../state/store";
import { Markdown } from "./Markdown";
import { MentionContext } from "./Mention";

vi.mock("react-markdown", { spy: true });

const html = (text: string) => renderToStaticMarkup(<Markdown text={text} allowImages={false} />);

describe("Hermes GenUI markers", () => {
  const marker = '::genui{id="6798b134d5471540"}';

  afterEach(() => setLang("en"));

  it.each(LANGS)("explains an unavailable card in %s without displaying its key", (language) => {
    setLang(language);
    const result = html(marker);
    expect(result).toContain(DICT[language]["chat.genuiUnavailable"]);
    expect(result).not.toContain("6798b134d5471540");
  });

  it.each(LANGS)("shows only the loading message before a local card's first response in %s", (language) => {
    setLang(language);
    const connection = vi.spyOn(store, "useBridgeConnection").mockReturnValue(1);
    try {
      const result = renderToStaticMarkup(<Markdown text={marker} genuiBot="kami" />);
      expect(result).toContain(DICT[language]["tl.loading"]);
      expect(result).not.toContain(DICT[language]["chat.genuiUnavailable"]);
      expect(result).not.toContain("6798b134d5471540");
    } finally {
      connection.mockRestore();
    }
  });

  it("explains a standalone card marker while keeping the answer", () => {
    const result = html(`${marker}\n\nThe board read succeeded.`);
    expect(result).toContain("Open this conversation in Hermes Desktop to view the GenUI card.");
    expect(result).toContain("The board read succeeded.");
    expect(result).not.toContain("::genui");
  });

  it("leaves quoted, fenced, inline, escaped, and invalid markers literal", () => {
    for (const text of [`> ${marker}`, `\`\`\`\n${marker}\n\`\`\``, `Example: ${marker}`, `\\${marker}`, '::genui{id="wrong"}']) {
      expect(html(text)).toContain("::genui");
      expect(html(text)).not.toContain("view the GenUI card");
    }
  });
});

describe("single-paragraph bot replies", () => {
  it("renders plain text and one space-delimited strong span like Markdown without creating a processor", () => {
    const replies = [
      "The build finished in 2.7 seconds.", "오류가 없습니다 👋", "結果は正常です", "Status: we've finished",
      "**All done**", "**진행 상황** 확인", "The **next check** is ready.", "部署 **成功**", "a **🌍** b",
    ];
    const expected = replies.map((s) => renderToStaticMarkup(<ReactMarkdown>{s}</ReactMarkdown>));
    vi.mocked(ReactMarkdown).mockClear();
    expect(replies.map(html)).toEqual(expected);
    expect(ReactMarkdown).not.toHaveBeenCalled();
  });

  it("leaves block syntax, whitespace, escapes, links and ambiguous emphasis to the full parser", () => {
    const replies = [
      "", " ", "  trim", "trailing ", "\ufeffheading", "a\u0000b", "line\nnext", "indented\ttext", "# Title",
      "- list", "+ list", "> quote", "---", "1.", "12) item", "    code", "`code`", "~~old~~", "a &amp; b",
      "quoted \\*star", "<b>html</b>", "[note](a)", "HTTP://example.org", "WWW.Example.org", "me@example.org",
      "obsidian://open?file=note", "omher://terminal/abc", "*강조*", "__strong__", "a**b**c", "**not closed",
      "**first** and **second**", "a ** leading** b", "a **trailing ** b", "***nested***", "**[go](abc)**",
    ];
    for (const text of replies) {
      vi.mocked(ReactMarkdown).mockClear();
      html(text);
      expect(ReactMarkdown, text).toHaveBeenCalledOnce();
    }
  });

  it("uses the standard parser for lists, paragraphs and code without extension syntax", () => {
    const text = "# Changes\n\n- **Fixed** the `build`\n- Ran _all_ tests";
    vi.mocked(ReactMarkdown).mockClear();
    const result = html(text);
    expect(vi.mocked(ReactMarkdown).mock.calls[0][0].remarkPlugins).toBeUndefined();
    expect(result).toEqual(renderToStaticMarkup(<ReactMarkdown>{text}</ReactMarkdown>));
  });

  it("retains GFM and app extensions wherever their syntax may occur", () => {
    for (const text of [
      "head\n:---\ncell", "a|b\n-|-\n1|2", "note[^1]\n\n[^1]: details", "- [x] done", "~~old~~",
      "WWW.Example.org", "me@example.org", "https://example.org", "**@amy**", "omher://terminal/abc",
      "obsidian://open?file=note", "www&#46;example.org", "www\\.example.org",
    ]) {
      vi.mocked(ReactMarkdown).mockClear();
      html(text);
      expect(vi.mocked(ReactMarkdown).mock.calls[0][0].remarkPlugins?.length, text).toBeGreaterThan(0);
    }
    expect(html("head\n:---\ncell")).toContain("<table>");
    expect(html("- [x] done")).toContain('type="checkbox"');
  });

  it("keeps the bot lookup, image restriction and Hangul emphasis in rich messages", () => {
    const mentions = { current: "amy", resolve: () => "amy", nameOf: () => "Amy", open: vi.fn() };
    const reply = renderToStaticMarkup(
      <MentionContext.Provider value={mentions}>
        <Markdown text="**@amy**" allowImages={false} />
      </MentionContext.Provider>,
    );
    expect(reply).toContain('data-bot="amy"');
    expect(html("![photo](https://example.org/photo)")).not.toContain("<img");
    expect(html("*완료*")).toContain('<em class="hangul">완료</em>');
  });
});
