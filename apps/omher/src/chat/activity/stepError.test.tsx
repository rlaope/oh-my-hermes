// A failed step says why (rule 57): the store keeps a failed step's error from its end, the row shows the red edge and
// the "error" chip and opens to the Error block, and the block draws colour codes as elements, never as HTML.
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ERRORS_KEPT, initialState, reduce, type Action, type AppState, type ActivityItem, type Step } from "../../state/store";
import type { BridgeEvent } from "../../lib/protocol";
import { StepRow } from "./Activity.slot";
import { fileLabels } from "./groups";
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

describe("how many failed steps keep their text", () => {
  const fail = (id: string): BridgeEvent[] => [
    { event: "tool.start", bot: "kami", tool_id: id, name: "terminal", detail: id },
    { event: "tool.end", bot: "kami", tool_id: id, name: "terminal", ok: false, ms: 1, error: `why ${id}`, error_cut: true },
  ];
  const turn = (ids: string[]): BridgeEvent[] => [{ event: "turn.start", bot: "kami" }, ...ids.flatMap(fail), { event: "turn.end", bot: "kami", outcome: "done" }];
  const steps = (s: AppState) =>
    s.chats.kami.items.filter((i): i is ActivityItem => i.kind === "activity").flatMap((i) => i.turn.steps);

  it("only the newest ERRORS_KEPT of a chat, across its turns; an older one is marked as dropped", () => {
    const first = Array.from({ length: 8 }, (_, i) => `a${i}`);
    const second = Array.from({ length: ERRORS_KEPT }, (_, i) => `b${i}`);
    const s = run([...turn(first), ...turn(second)]);
    const all = steps(s);
    expect(all).toHaveLength(8 + ERRORS_KEPT);
    expect(all.filter((x) => x.error !== undefined).map((x) => x.id)).toEqual(second);
    for (const x of all.slice(0, 8)) {
      expect(x).toMatchObject({ ok: false, errorDropped: true });
      expect(x.error).toBeUndefined();
      expect(x.errorCut).toBeUndefined();
    }
    expect(all[8]).toMatchObject({ error: "why b0", errorCut: true });
    expect(all[8].errorDropped).toBeUndefined();
    // the last turn, as the chat keeps it, agrees
    expect(s.chats.kami.lastTurn?.steps.every((x) => x.error !== undefined)).toBe(true);
  });

  it("under the cap nothing is dropped", () => {
    const s = run(turn(Array.from({ length: ERRORS_KEPT }, (_, i) => `c${i}`)));
    expect(steps(s).every((x) => x.error !== undefined && !x.errorDropped)).toBe(true);
  });

  it("a step whose text was dropped still opens, and says it is no longer kept", () => {
    const html = renderToStaticMarkup(<StepRow step={{ id: "t1", name: "terminal", detail: "make", startedAt: T0, endedAt: T0 + 1, ok: false, errorDropped: true }} live={false} now={T0 + 5} />);
    expect(html).toContain('role="button"');
    expect(html).not.toContain("activity-step-error-chip");
  });
});

const step = (over: Partial<Step>): Step => ({ id: "t1", name: "terminal", detail: "make build", startedAt: T0, endedAt: T0 + 2000, ...over });
const row = (s: Step) => renderToStaticMarkup(<StepRow step={s} live={false} now={T0 + 5000} />);

it("shows the leaf first and makes the full path available separately from the clickable row", () => {
  const file = step({ name: "read_file", detail: "~/work/my project/package.json" });
  const render = (detail: boolean) => renderToStaticMarkup(
    <StepRow step={file} live={false} now={T0 + 5000} file={fileLabels([file]).get(file)}
      disclosure={{ preview: false, detail, toggle: () => { throw new Error("unexpected toggle"); } }} />,
  );
  const closed = render(false);
  expect(closed).toContain('role="button"');
  expect(closed).toContain('tabindex="0"');
  expect(closed).toContain('aria-expanded="false"');
  expect(closed).toContain('title="~/work/my project/package.json"');
  expect(closed).toContain('aria-description="~/work/my project/package.json"');
  expect(closed).toContain(">package.json</code>");
  expect(closed).not.toContain(">~/work/my project/package.json</code>");
  const open = render(true);
  expect(open).toContain('aria-expanded="true"');
  expect(open).toMatch(/<\/div><code[^>]*>~\/work\/my project\/package.json<\/code>/);
});

it("draws a symbol rename as its verb, both names as code and the file edits' icon", () => {
  const html = row(step({ name: "lsp_rename", detail: "LIMIT → CAP", ok: true }));
  expect(html).toContain('<span class="k">Renamed</span>');
  expect(html).toContain('title="LIMIT → CAP">LIMIT → CAP</code>');
  const [renamed, edited] = [html, row(step({ name: "patch", detail: "a.ts", ok: true }))].map((h) => h.match(/<svg.*?<\/svg>/)?.[0]);
  expect(renamed).toBeTruthy();
  expect(renamed).toBe(edited);
});

describe("a failed step's row", () => {
  it("has the red edge and its reason's first line under it, no chip, and opens when it knows why", () => {
    const html = row(step({ ok: false, error: "vite building...\n\x1b[31merror\x1b[39m TS2322: bad type\n  src/calc.ts:12:5" }));
    expect(html).toContain('class="act-step fail has-diff"');
    expect(html).not.toContain("activity-step-error-chip");
    // the time is a time, not "failed · 2s": the red edge already says it failed
    expect(html).toContain('data-testid="activity-step-time">2s</span>');
    expect(html).toContain('role="button"');
    expect(html).toContain('aria-expanded="false"');
    // the line that reads as an error, without its colour codes; the full block is drawn only when opened
    expect(html).toContain('data-testid="activity-step-why" title="error TS2322: bad type">error TS2322: bad type</span>');
    expect(html).not.toContain("activity-step-error-block");
  });

  it("without a reason it reads \"no output\", and does not open", () => {
    const html = row(step({ ok: false }));
    expect(html).toContain('data-testid="activity-step-why" title="no output">no output</span>');
    expect(html).not.toContain('role="button"');
  });

  it("says softly whether the turn carried on after it", () => {
    const rec = (r: "carried" | "unrecovered") => renderToStaticMarkup(<StepRow step={step({ ok: false })} live={false} now={T0 + 5000} recover={r} />);
    expect(rec("carried")).toContain("↳ Work continued");
    expect(rec("unrecovered")).toContain("↳ No later step");
    expect(row(step({ ok: true }))).not.toContain("activity-step-recovery");
  });

  it("keeps a labelled command preview separate from its diagnostic", () => {
    const failed = step({ ok: false, label: "Building", error: "error: failed" });
    const render = (preview: boolean, detail: boolean) => renderToStaticMarkup(
      <StepRow step={failed} live={false} now={T0 + 5000} disclosure={{ preview, detail, toggle: () => {} }} />,
    );
    expect(render(false, false)).not.toContain("make build");
    expect(render(true, false)).toContain("make build");
    expect(render(true, false)).not.toContain("activity-step-error-block");
    expect(render(false, true)).toContain("activity-step-error-block");
    expect(render(false, true)).not.toContain("make build");
    expect(row(step({ ok: false }))).toContain('tabindex="-1"');
  });

  it("a step that succeeded or was stopped has no reason line", () => {
    expect(row(step({ ok: true }))).not.toContain("activity-step-why");
    expect(row(step({ ok: false, stopped: true, error: "x" }))).not.toContain("activity-step-why");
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
    // an exact colour carries its form for each theme: near-black is lifted on the dark one
    expect(html).toContain('<span style="--rgb-d:rgb(48,96,145);--rgb-l:rgb(1,2,3);font-weight:650" class="ansi-rgb">bold</span>');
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
