import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { HL_MAX, HighlightedCode, highlightNow, hlLang, loadLang, type HlLang } from "./highlight";
import { Markdown } from "./Markdown";

describe("hlLang", () => {
  it("reads a fence's word through the alias table", () => {
    const cases: [string, HlLang][] = [
      ["ts", "typescript"], ["TypeScript", "typescript"], ["tsx", "tsx"], ["js", "javascript"], ["mjs", "javascript"],
      ["jsx", "jsx"], ["json", "json"], ["jsonc", "json"], ["py", "python"], ["python3", "python"], ["rs", "rust"],
      ["go", "go"], ["golang", "go"], ["sh", "bash"], ["zsh", "bash"], ["shell", "bash"], ["console", "bash"],
      ["yml", "yaml"], ["yaml", "yaml"], ["toml", "toml"], ["html", "markup"], ["xml", "markup"], ["css", "css"],
      ["sql", "sql"], ["diff", "diff"], ["patch", "diff"], ["md", "markdown"], ["language-py", "python"],
      ["ts {1,3}", "typescript"],
    ];
    for (const [word, lang] of cases) expect(hlLang(word), word).toBe(lang);
  });

  it("anything else is plain text", () => {
    for (const word of ["", "text", "plaintext", "kotlin", "brainfuck", "constructor", "__proto__", "toString", undefined, null])
      expect(hlLang(word as string)).toBeNull();
  });
});

describe("highlighting", () => {
  it("is plain until the language has loaded, then tokens as elements", async () => {
    const code = "const n: number = 42; // the answer\n";
    expect(highlightNow(code, "typescript")).toBeNull();
    expect(renderToStaticMarkup(<HighlightedCode code={code} lang="typescript" />)).toBe("const n: number = 42; // the answer\n");
    await loadLang("typescript");
    const html = renderToStaticMarkup(<HighlightedCode code={code} lang="typescript" />);
    expect(html).toContain('<span class="token keyword">const</span>');
    expect(html).toContain('<span class="token number">42</span>');
    expect(html).toContain('<span class="token comment">// the answer</span>');
  });

  it("every listed language loads and colours its own words", async () => {
    const samples: [HlLang, string, string][] = [
      ["python", "def f(x):\n    return 'a'\n", "token keyword"],
      ["rust", "fn main() { let x = 1; }", "token keyword"],
      ["go", "func main() {}", "token keyword"],
      ["bash", "echo \"hi\" && exit 1", "token string"],
      ["yaml", "name: omher\n", "token key"],
      ["toml", "[package]\nname = \"x\"", "token string"],
      ["json", '{"a": 1}', "token property"],
      ["markup", "<div class=\"a\">x</div>", "token tag"],
      ["css", ".a { color: red; }", "token selector"],
      ["sql", "SELECT * FROM t", "token keyword"],
      ["diff", "-old\n+new\n", "token deleted"],
      ["markdown", "# Title\n", "token title"],
      ["tsx", "const a = <div>{1}</div>;", "token tag"],
      ["jsx", "const a = <b />;", "token tag"],
      ["javascript", "let a = `x`;", "token template-string"],
    ];
    for (const [lang, code, cls] of samples) {
      await loadLang(lang);
      expect(renderToStaticMarkup(<HighlightedCode code={code} lang={lang} />), lang).toContain(`class="${cls}`);
    }
  });

  it("text that looks like markup stays text, and a block over the cap stays plain", async () => {
    await loadLang("markup");
    const html = renderToStaticMarkup(<HighlightedCode code={'<img src=x onerror="alert(1)">'} lang="markup" />);
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;");
    await loadLang("python");
    const big = "x = 1\n".repeat(Math.ceil(HL_MAX / 6) + 1);
    expect(highlightNow(big, "python")).toBeNull();
    expect(renderToStaticMarkup(<HighlightedCode code={big} lang="python" />)).not.toContain("token");
  });

  it("a chat's fenced block is highlighted by its language word; an unknown one stays as it was", async () => {
    await loadLang("python");
    const html = renderToStaticMarkup(<Markdown text={"```py\nimport os\n```\n\n```kotlin\nval a = 1\n```"} />);
    expect(html).toContain('data-hl="python"');
    expect(html).toContain('<span class="token keyword">import</span>');
    expect(html).toContain('<code class="language-kotlin">val a = 1\n</code>');
    expect(html).toContain('data-testid="copy-code"');
  });
});
