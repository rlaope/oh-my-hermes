import { isValidElement, memo, useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { MentionLink, useMentions } from "./Mention";
import { remarkMentions } from "./remarkMentions";
import { isBare, LinkChip } from "./LinkChip";
import { keepTermLinks, remarkTermLinks } from "./remarkTermLinks";
import { remarkObsidianLinks } from "./remarkObsidianLinks";
import { TermLinkChip } from "./TermLinkChip";
import { parseTermLink } from "../../sessions/termLink";
import { CopyButton } from "./Copy";
import { HighlightedCode, hlLang } from "./highlight";
import { GenuiCard, remarkGenui } from "./GenuiCard";

// One `~` is text, only `~~two~~` strike, as on GitHub: remark-gfm's default `singleTilde: true` struck everything
// between two ranges in one paragraph ("85~95 % ... 5~15 %", common in Korean and Japanese) and hid both tildes.
const gfm: [typeof remarkGfm, { singleTilde: boolean }] = [remarkGfm, { singleTilde: false }];
const GENUI = /^::genui\{id="[a-f0-9]{16}"\}$/;

type GenuiNode = {
  type: string;
  value?: string;
  children?: GenuiNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
};

// A GenUI marker is a pointer, not the card. When omher cannot render a live card here, leave samples in
// code, quotes and prose alone, and match the source rather than decoded markdown so escaping still works.
function remarkGenuiFallback() {
  return (root: GenuiNode, file: { value: unknown }) => {
    if (typeof file.value !== "string") return;
    for (const node of root.children ?? []) {
      if (node.type !== "paragraph") continue;
      const start = node.position?.start.offset;
      const end = node.position?.end.offset;
      if (start === undefined || end === undefined || !GENUI.test(file.value.slice(start, end))) continue;
      node.children = [{ type: "text", value: "Open this conversation in Hermes Desktop to view the GenUI card." }];
    }
  };
}

const plain = [gfm, remarkTermLinks, remarkObsidianLinks];

// GFM autolinks and our link and mention plugins need a scheme, www or @. A table
// delimiter needs | or : (even for a single column). Footnotes and tasks use [, strike
// uses ~. Keep escapes, HTML and entities on the extended path as they can hide syntax.
const EXTENDED = /[:|@~\\&<\[]|www\./i;

const HANGUL = /[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]/;

/** Plain text inside an element, for deciding how to emphasise it. */
function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node && typeof node === "object" && "props" in node) return textOf((node as { props: { children?: ReactNode } }).props.children);
  return "";
}

/** A fenced block's one `code` child: its text and its `language-*` word, or null for anything else. */
function fenced(children: ReactNode): { text: string; className?: string; lang?: string } | null {
  if (!isValidElement(children)) return null;
  const props = children.props as { className?: unknown; children?: unknown };
  if (typeof props.children !== "string") return null;
  const className = typeof props.className === "string" ? props.className : undefined;
  return { text: props.children, className, lang: className ? /(?:^|\s)language-(\S+)/.exec(className)?.[1] : undefined };
}

/** A full remark processor per bubble dominates opening a long history. Limit the shortcut
 *  to a literal paragraph, optionally with one unambiguous, space-delimited strong span.
 *  Keep block starts, whitespace normalization, inline syntax and every link/mention with remark. */
function simpleParagraph(text: string) {
  if (!text || /^\s|\s$|^[#>+-]|^\d{1,9}[.)](?: |$)/.test(text)) return null;
  if (/[\u0000-\u001f\\`_~&<@\[\]]|www\.|:\/\//i.test(text)) return null;
  if (!text.includes("*")) return <p>{text}</p>;
  const strong = /^([^*]* )?\*\*([^\s*](?:[^*]*[^\s*])?)\*\*( [^*]*)?$/.exec(text);
  return strong ? <p>{strong[1]}<strong>{strong[2]}</strong>{strong[3]}</p> : null;
}

/** Bot markdown. Inside a MentionContext (the app), `@name` of a known bot opens that bot's chat. */
export const Markdown = memo(function Markdown({ text, allowImages = true, genuiBot }: { text: string; allowImages?: boolean; genuiBot?: string }) {
  const resolve = useMentions()?.resolve;
  const genui = Boolean(genuiBot && text.includes("::genui{"));
  const genuiFallback = !genui && text.includes('::genui{id="');
  const plugins = useMemo(() => {
    const base = resolve ? [...plain, [remarkMentions, { resolve }] as const] : plain;
    return genui ? [...base, remarkGenui] : genuiFallback ? [...base, remarkGenuiFallback] : base;
  }, [resolve, genui, genuiFallback]);
  const paragraph = useMemo<Components["p"]>(() => genui && genuiBot ? ({ node, ...p }) => {
    const key = node?.properties["data-genui-key"];
    return typeof key === "string" ? <GenuiCard key={`${genuiBot}:${key}`} bot={genuiBot} componentKey={key} /> : <p {...p} />;
  } : undefined, [genui, genuiBot]);
  const simple = genui || genuiFallback ? null : simpleParagraph(text);
  if (simple) return simple;
  return (
    <ReactMarkdown
      remarkPlugins={genui || genuiFallback || EXTENDED.test(text) ? plugins as typeof plain : undefined}
      disallowedElements={allowImages ? undefined : ["img"]}
      urlTransform={keepTermLinks}
      components={{
        ...(paragraph ? { p: paragraph } : {}),
        // a bare URL becomes a chip (service mark + short label); a link with its own text keeps it, after the mark
        // an omher terminal link: the omher chip (the session's mark, title and state), its own text kept as the label
        a: ({ node: _n, href, children, ...p }) =>
          href && parseTermLink(href) ? (
            <TermLinkChip url={href} label={textOf(children).trim() && textOf(children).trim() !== href ? textOf(children).trim() : undefined} />
          ) : href && /^https?:\/\//i.test(href) ? (
            <LinkChip url={href}>{isBare(href, textOf(children)) ? undefined : children}</LinkChip>
          ) : (
            <a {...p} href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
        // an obsidian:// link (remarkObsidianLinks): a chip that names the note and opens nothing, its own text kept
        span: ({ node: _n, ...p }) => {
          const bot = (p as Record<string, unknown>)["data-mention"];
          const note = (p as Record<string, unknown>)["data-obsidian"];
          if (typeof note === "string") return <LinkChip url={note}>{isBare(note, textOf(p.children)) ? undefined : p.children}</LinkChip>;
          return typeof bot === "string" ? <MentionLink bot={bot}>{p.children}</MentionLink> : <span {...p} />;
        },
        // a code block: syntax colours for a language it knows (highlight.tsx), its own copy control in the corner,
        // shown on hover
        pre: ({ node: _n, children, ...p }) => {
          const code = fenced(children);
          const lang = code?.lang ? hlLang(code.lang) : null;
          return (
            <div className="md-pre">
              <pre {...p}>
                {code && lang ? (
                  <code className={code.className} data-hl={lang}>
                    <HighlightedCode code={code.text} lang={lang} />
                  </code>
                ) : (
                  children
                )}
              </pre>
              <CopyButton className="md-pre-copy" text={() => textOf(children).replace(/\n$/, "")} testId="copy-code" />
            </div>
          );
        },
        // Hangul has no italic face; a synthetic slant reads as broken, so emphasis there is weight instead
        em: ({ node: _n, children, ...p }) => (
          <em {...p} className={HANGUL.test(textOf(children)) ? "hangul" : undefined}>
            {children}
          </em>
        ),
      }}
    >
      {text}
    </ReactMarkdown>
  );
});
