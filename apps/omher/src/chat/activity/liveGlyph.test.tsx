import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getStore, initialState, reduce, type ActivityItem, type Step, type Turn } from "../../state/store";
import Activity from "./Activity.slot";

const bot = "kami";
const step = (name: string, extra?: Partial<Step>): Step => ({
  name, id: name, startedAt: 1, detail: "private argument", ...extra,
});
function render(steps: Step[], extra?: Partial<Turn>, botChat = true) {
  const turn: Turn = { id: "turn", startedAt: 1, steps, status: "", skills: [], streaming: "", ...extra };
  const item: ActivityItem = { id: "activity", kind: "activity", ts: 1, turn };
  return renderToStaticMarkup(<Activity bot={bot} item={item} live={!turn.endedAt} botChat={botChat} />);
}

describe("the live activity marker", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ["terminal", "terminal"], ["read_file", "read"], ["web_extract", "read"],
    ["search_files", "search"], ["web_search", "search"], ["unknown-plugin", "working"],
  ])("uses the %s glyph kind and reserves the cursor for terminal commands", (name, kind) => {
    const html = render([step(name)]);
    expect(html).toContain(`data-testid="activity-glyph" data-kind="${kind}" aria-hidden="true"`);
    expect(html.includes('class="act-cursor"')).toBe(kind === "terminal");
  });

  it("shows the unfinished command beside a faster completed read, then returns to a neutral marker", () => {
    const html = render([step("terminal"), step("read_file", { endedAt: 2 })]);
    expect(html).toContain('data-kind="terminal"');
    expect(html.match(/activity-glyph/g)).toHaveLength(1);
    expect(render([step("terminal", { endedAt: 2 })])).toContain('data-kind="working"');
    expect(render([step("terminal", { stopped: true })])).toContain('data-kind="working"');
    expect(render([step("terminal")], { status: "Retrying" })).toContain('data-kind="working"');
    expect(render([], { status: "Checking the build", resumed: { receipts: [] } })).toContain('data-kind="working"');
  });

  it("leaves repeated statuses out of the tooltip and accessible description", () => {
    for (const html of [
      render([]),
      render([], { status: "Looking into it…" }),
      render([], { status: "◫ OMH — recalled 2 memories" }),
      render([step("terminal")], { toolStatus: true, status: "Running a command" }),
      render([step("terminal", { label: "Checking output" })], { toolStatus: true, status: "Checking  output…" }),
      render([step("read_file", { detail: "README.md" })], { toolStatus: true, status: "Reading" }),
      render([step("web_search")], { toolStatus: true, status: "Searching the web" }),
    ]) {
      expect(html).not.toMatch(/activity-now|aria-describedby/);
      expect(html).toContain('data-testid="activity-text"');
    }
  });

  it("keeps an accessible description for additional details until the tool finishes", () => {
    const read = step("read_file", { detail: "src/report.ts" });
    const status = { toolStatus: true, status: "Reading src/report.ts" };
    const html = render([read], status);
    const id = html.match(/aria-describedby="([^"]+)"/)?.[1];
    expect(id).toBeTruthy();
    expect(html).toContain(`id="${id}" role="tooltip"`);
    expect(html).toContain("Reading <code>src/report.ts</code>");
    expect(render([{ ...read, endedAt: 2 }], status)).not.toMatch(/activity-now|aria-describedby/);
    expect(render([step("terminal")], { toolStatus: true, status: "Running a command · #2" })).toContain("activity-now-text");
  });

  it("does not animate finished logs or other chat surfaces", () => {
    expect(render([step("terminal", { endedAt: 2 })], { endedAt: 3, outcome: "done" })).not.toContain("activity-glyph");
    expect(render([step("terminal")], {}, false)).not.toContain("activity-glyph");
  });

  it("defers to the existing quiet and approval states", () => {
    const quiet = reduce(initialState(), { type: "event", ev: { event: "turn.start", bot }, now: 1 });
    const state = vi.spyOn(getStore(), "getState").mockReturnValue(quiet);
    expect(render([])).not.toContain("activity-glyph");
    state.mockReturnValue(reduce(quiet, {
      type: "event", now: 2,
      ev: { event: "approval.request", bot, request_id: "request", title: "Run?", command: "pwd", choices: ["deny", "once"] },
    }));
    const html = render([step("terminal")]);
    expect(html).toContain("activity-waiting");
    expect(html).not.toContain("activity-glyph");
  });
});
