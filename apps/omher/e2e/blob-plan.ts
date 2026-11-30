// One small plan for the blob specs (blobs.spec.ts), stepped through its states with the mock's `mock.runSet`: a dag
// run of Friren's (who has none of his own in the mock), shaped as the bridge writes one.
export const BLOB_BOT = "friren";
export const BLOB_RUN = "dag:20261130_101500_b10b5000/release-notes";

/** [id, state, extra]: `retried` is how many attempts settled as a retry before the current one. */
export type PlanNode = [string, "waiting" | "running" | "done" | "failed" | "blocked" | "parked" | "cancelled", { retried?: number; label?: string }?];

const LABELS: Record<string, string> = {
  write: "Write the release notes",
  check: "Check the links",
  draft: "Draft the summary",
};

export function blobPlan(nodes: PlanNode[]) {
  const now = Date.now() / 1000;
  const live = nodes.some(([, s]) => s === "running" || s === "waiting");
  return {
    id: BLOB_RUN,
    kind: "dag",
    owner: { type: "bot", id: BLOB_BOT },
    title: "Release notes",
    goal: "Write the release notes for the next version and check their links.",
    state: live ? "running" : nodes.some(([, s]) => s === "failed") ? "failed" : "done",
    started: now - 600,
    updated: now,
    nodes: nodes.map(([id, state, extra], i) => {
      const retried = extra?.retried ?? 0;
      const started = now - 300 + i * 20;
      const out = state !== "waiting";
      const attempts = out
        ? [
            ...Array.from({ length: retried }, (_, k) => ({ n: k + 1, outcome: "retry", reason: "the provider timed out; no work done", started: started - 60 * (retried - k), ended: started - 60 * (retried - k - 1) })),
            { n: retried + 1, outcome: state === "running" ? "open" : state === "done" ? "accepted" : state, started, ...(state === "running" ? {} : { ended: now - 5 }) },
          ]
        : [];
      return {
        id,
        label: extra?.label ?? LABELS[id] ?? `Part ${i + 1}`,
        deps: [],
        layer: 0,
        state,
        model: "claude-sonnet-5-5",
        provider: "anthropic",
        effort: "medium",
        attempts,
        ...(out ? { started } : {}),
        ...(out && state !== "running" ? { ended: now - 5 } : {}),
      };
    }),
  };
}
