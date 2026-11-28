// A failed step says why (rule 55): the store keeps a failed step's error from its end, the row shows the red edge and
// the "error" chip and opens to the Error block, and the block draws colour codes as elements, never as HTML.
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { initialState, reduce, type Action, type AppState, type Step } from "../../state/store";
import type { BridgeEvent } from "../../lib/protocol";
import { StepRow } from "./Activity.slot";
import { ERROR_SHOWN, StepText } from "./StepText";

const T0 = 1_800_000_000_000;
function run(evs: BridgeEvent[]): AppState {
  let s = initialState();
  evs.forEach((ev, i) => (s = reduce(s, { type: "event", ev, now: T0 + i * 100 } as Action)));
  return s;
}
const start: BridgeEvent[] = [
  { event: "turn.start", bot: "kami" },
  { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "make build" },
];
const stepOf = (s: AppState) => s.chats.kami.turn!.steps[0];

describe("a failed step's error in the store", () => {
  it("is kept on a failed step, with its cut mark", () => {
    const s = run([...start, { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: false, ms: 2000, error: "make: *** Error 2", error_cut: true }]);
    expect(stepOf(s)).toMatchObject({ ok: false, error: "make: *** Error 2", errorCut: true });
  });

  it("is never kept on a step that succeeded, nor when it is not text", () => {
    const ok = run([...start, { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: true, ms: 1, error: "x" }]);
    expect(stepOf(ok).error).toBeUndefined();
    const odd = run([...start, { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: false, ms: 1, error: 7 } as unknown as BridgeEvent]);
    expect(stepOf(odd)).toMatchObject({ ok: false });
    expect(stepOf(odd).error).toBeUndefined();
    const none = run([...start, { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: false, ms: 1 }]);
    expect(stepOf(none).error).toBeUndefined();
    expect(stepOf(none).errorCut).toBeUndefined();
  });
});

const step = (over: Partial<Step>): Step => ({ id: "t1", name: "terminal", detail: "make build", startedAt: T0, endedAt: T0 + 2000, ...over });
const row = (s: Step) => renderToStaticMarkup(<StepRow step={s} live={false} now={T0 + 5000} />);

describe("a failed step's row", () => {
  it("has the red edge and the error chip, and opens when it knows why", () => {
    const html = row(step({ ok: false, error: "boom" }));
    expect(html).toContain('class="act-step fail has-diff"');
    expect(html).toContain('data-testid="activity-step-error-chip"');
    expect(html).toContain('role="button"');
    expect(html).toContain('aria-expanded="false"');
    // closed by default: the text is not drawn until it is opened
    expect(html).not.toContain("boom");
  });

  it("without a reason it still reads failed, and does not open", () => {
    const html = row(step({ ok: false }));
    expect(html).toContain("activity-step-error-chip");
    expect(html).not.toContain('role="button"');
  });

  it("a step that succeeded or was stopped has no chip", () => {
    expect(row(step({ ok: true }))).not.toContain("activity-step-error-chip");
    expect(row(step({ ok: false, stopped: true, error: "x" }))).not.toContain("activity-step-error-chip");
  });
});

describe("the Error block", () => {
  const lines = Array.from({ length: 10 }, (_, i) => `line ${i + 1}`).join("\n");
  const block = (text: string) =>
    renderToStaticMarkup(<StepText text={text} kind="error" label="Error" testId="b" fold={{ shown: ERROR_SHOWN, cap: 400 }} />);

  it("shows its first lines and how many more there are", () => {
    const html = block(lines);
    expect(html).toContain("line 1\nline 2\nline 3</pre>");
    expect(html).not.toContain("line 4");
    expect(html).toContain("+7 lines");
  });

  it("draws colour codes as styled spans and step text never as HTML", () => {
    const html = block("\x1b[31m<b>red</b>\x1b[0m & \x1b[1;38;2;1;2;3mbold\x1b[2J");
    expect(html).toContain('<span style="color:var(--ansi-1)">&lt;b&gt;red&lt;/b&gt;</span> &amp; ');
    expect(html).toContain('<span style="color:rgb(1,2,3);font-weight:650">bold</span>');
    expect(html).not.toContain("<b>");
    expect(html).not.toContain("\x1b");
    // escape codes: the Raw toggle is offered
    expect(html).toContain('data-testid="b-raw"');
  });

  it("offers no Raw toggle when the text has no codes", () => {
    expect(block("plain")).not.toContain("b-raw");
    expect(block("plain")).toContain('data-testid="b-copy"');
  });
});
