// An answered question in the chat timeline folds to one line per question: "question → answer".
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import Cards, { foldedRows } from "./Cards.slot";
import type { ApprovalItem, ClarifyItem } from "../../state/store";

const one: ClarifyItem = { kind: "clarify", id: "clarify-c1", ts: 1, request_id: "c1", question: "Which environment?", choices: ["staging — the safe one", "production"], answer: "staging — the safe one" };
const iv: ClarifyItem = {
  kind: "clarify",
  id: "clarify-iv",
  ts: 1,
  request_id: "iv",
  question: "Who is it for?",
  questions: [
    { qid: "q1", question: "Who is it for?", choices: ["Users", "Developers"] },
    { qid: "q2", question: "Which sections?", choices: ["Highlights", "Fixes"], multi_select: true },
    { qid: "q3", question: "Anything to leave out?" },
  ],
  answer: "2 of 3",
  answers: { q1: "Users", q2: JSON.stringify(["Highlights", "Fixes"]), q3: null },
};

const text = (html: string) => html.replace(/<[^>]+>/g, "");

describe("answered clarify card", () => {
  it("folds to 'question → answer', the choice's title without its description", () => {
    expect(foldedRows(one)).toEqual([{ qid: "q", question: "Which environment?", answer: "staging" }]);
    const html = renderToStaticMarkup(<Cards bot="kami" item={one} />);
    expect(html).toContain('data-testid="card-line"');
    expect(text(html)).toBe("✓Which environment?→staging");
    expect(html).not.toContain('data-testid="card-clarify"');
    // the full card opens on a click, not before
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain('data-testid="card-answered"');
  });

  it("several questions: one line each, a skipped one reads no answer", () => {
    expect(foldedRows(iv).map((r) => [r.question, r.answer])).toEqual([
      ["Who is it for?", "Users"],
      ["Which sections?", "Highlights, Fixes"],
      ["Anything to leave out?", null],
    ]);
    const html = renderToStaticMarkup(<Cards bot="kami" item={iv} />);
    expect(html.match(/data-testid="card-qa"/g)).toHaveLength(3);
    expect(text(html)).toContain("Anything to leave out?→no answer");
  });

  it("an approval card is unchanged: its line still reads what was allowed", () => {
    const ap: ApprovalItem = { kind: "approval", id: "a1", ts: 1, request_id: "a1", title: "Run shell command", command: "rm -rf build/", choices: ["once", "deny"], resolved: "once" };
    const html = renderToStaticMarkup(<Cards bot="kami" item={ap} />);
    expect(text(html)).toBe("✓Allowed once · rm -rf build/");
  });
});
