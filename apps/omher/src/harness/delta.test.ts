import { describe, expect, it } from "vitest";
import { applyConversationDelta, chatPieces, type NodeSession } from "./session";

describe("applyConversationDelta (Wave 6 live conversation-delta streaming)", () => {
  it("appends assistant text chunks, updates tool results, and adds thinking/child items without duplication", () => {
    const base: NodeSession = {
      kind: "claude",
      ref: "claude:-w-app/11111111-2222-4333-8444-555555555555",
      prompt: "Check build",
      steps: [{ tool: "Bash", input: '{"command":"pnpm test"}', result: "", ok: true }],
      answer: "Checking",
      children: [],
      items: [
        { type: "user", text: "Check build", ts: 100 },
        { type: "step", tool: "Bash", input: '{"command":"pnpm test"}', result: "", ok: true, ts: 101 },
        { type: "assistant", text: "Checking", ts: 102 },
      ],
    };

    const next = applyConversationDelta(base, {
      ref: base.ref,
      state: "running",
      model: "claude-sonnet-4-5",
      ops: [
        { op: "update_step", index: 1, result: "15 passed", ok: true },
        { op: "append_text", index: 2, chunk: " tests — all passed.", ts: 103 },
        { op: "append_item", index: 3, item: { type: "thinking", text: "Verified suite timings.", ts: 103 } },
        {
          op: "append_item",
          index: 4,
          item: { type: "child", ref: "claude-sub:w/s/a1", kind: "claude", goal: "Audit types", state: "done", summary: "Clean" },
        },
      ],
    });

    expect(next.model).toBe("claude-sonnet-4-5");
    expect(next.answer).toBe("Checking tests — all passed.");
    expect(next.steps[0]?.result).toBe("15 passed");
    expect(next.children).toHaveLength(1);
    const pieces = chatPieces(next);
    expect(pieces.some((p) => p.kind === "thinking" && p.text === "Verified suite timings.")).toBe(true);
    expect(pieces.some((p) => p.kind === "child" && p.ref === "claude-sub:w/s/a1")).toBe(true);

    // Repeated legitimate tokens (e.g. indentation or horizontal rules) are preserved in order; seq guards duplicates.
    const repeated = applyConversationDelta(next, {
      ref: base.ref,
      ops: [{ op: "append_text", index: 2, chunk: "\n---", ts: 104 }],
    });
    const repeatedTwice = applyConversationDelta(repeated, {
      ref: base.ref,
      ops: [{ op: "append_text", index: 2, chunk: "\n---", ts: 105 }],
    });
    expect(repeatedTwice.answer).toBe("Checking tests — all passed.\n---\n---");
  });
});
