import { Markdown } from "../chat/parts/Markdown";
import { locale, t } from "../i18n";

function firstBlock(text: string) {
  const gap = /\n[ \t]*\n+/.exec(text);
  return gap ? [text.slice(0, gap.index), text.slice(gap.index + gap[0].length)] : [text, ""];
}

// A caveat belongs next to the answer, at body size. Never cut a Markdown span
// or guess a sentence break in a decimal, abbreviation or unsupported WebView.
function opening(lead: string) {
  if (typeof Intl.Segmenter !== "function" || /[\\`*_~&<>@\[\]]|www\.|:\/\//i.test(lead)) return "";
  const first = new Intl.Segmenter(locale(), {granularity:"sentence"}).segment(lead).containing(0)?.segment.trimEnd();
  if (!first || first.length > 105 || /\b(?:[a-z]|mr|mrs|ms|dr|prof|sr|jr|vs|etc|inc|ltd|no)\.$/i.test(first)) return "";
  return first;
}

// Only separate a standalone answer and a compact list at paragraph boundaries.
// Leave the rest intact, including blank lines in code and linked references.
function splitAnswer(text: string) {
  const [lead, body] = firstBlock(text.replace(/\r\n?/g, "\n"));
  if (!lead || lead.length > 200 || /^[\s#>+\-`~]|^\d{1,9}[.)]\s|^\*\s|[\n<|]/.test(lead) ||
      /^ {0,3}\[.+?\]:/m.test(text)) return null;
  const headline = opening(lead);
  const rest = lead.slice(headline.length).trimStart();
  const [facts, details] = firstBlock(body);
  const lines = facts.split("\n");
  if (lines.length <= 3 && lines.every(line => /^[-*+] \S.{0,95}$/.test(line))) {
    return { headline, answer: rest ? rest + "\n\n" + facts : facts, details };
  }
  return { headline, answer: rest, details: body };
}

export function SwarmResult({ text, final }: { text: string; final: boolean }) {
  const parts = final ? splitAnswer(text) : null;
  const answer = parts?.answer ?? text;
  return <div className="sw-result">
    <div className={parts ? "md sw-answer" : "md"}>
      {parts?.headline && <p className="sw-headline">{parts.headline}</p>}
      {answer && <Markdown text={answer} allowImages={false}/>}
    </div>
    {parts?.details && <details className="sw-more">
      <summary>{t("swarm.details")}</summary>
      <div className="md"><Markdown text={parts.details} allowImages={false}/></div>
    </details>}
  </div>;
}
