import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Bubble } from "./Bubble";

it("a progress row keeps its interim styling and copy button while suppressing embedded images", () => {
  const note = { kind: "progress" as const, id: "p1", turnId: "t1", ts: 1, text: "Checking **one** file.\n\n![untrusted](https://example.test/a.png)" };
  const out = renderToStaticMarkup(<Bubble item={note} />);
  expect(out).toContain('data-testid="bubble-progress"');
  expect(out).toContain("<strong>one</strong>");
  expect(out).not.toContain("<img");
  expect(out).toContain("copy-answer");
  const final = renderToStaticMarkup(<Bubble item={{ kind: "assistant", text: note.text }} />);
  expect(final).toContain('data-testid="bubble-bot"');
  expect(final).toContain("<img");
});
