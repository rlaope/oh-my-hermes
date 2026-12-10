import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown } from "./Markdown";

const html = (md: string) => renderToStaticMarkup(<Markdown text={md} />);

describe("tildes in bot markdown (#3514)", () => {
  it("two ranges with one tilde each in a paragraph stay text, tildes shown", () => {
    const md = "LNG는 메탄을 약 85~95 % 함유하며, 공기 중 가연범위는 농도 약 5~15 %이다.";
    const out = html(md);
    expect(out).not.toContain("<del>");
    expect(out).toContain("85~95 %");
    expect(out).toContain("5~15 %");
  });

  it("a single-tilde pair around a word is text too", () => {
    const out = html("from ~a~ to ~b~");
    expect(out).not.toContain("<del>");
    expect(out).toContain("~a~");
  });

  it("~~two tildes~~ still strike", () => {
    expect(html("this is ~~gone~~ now")).toContain("<del>gone</del>");
  });

  it("a fenced ~~~ block is still a code block", () => {
    expect(html("~~~sh\necho hi\n~~~")).toContain("<code");
  });
});
