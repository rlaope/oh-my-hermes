import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RoomMemoryCard } from "./RoomMemoryCard";
import type { RoomMemoryApi } from "../../settings/memory/client";

const NOOP_API: RoomMemoryApi = {
  list: async () => ({
    bot: "kami",
    records: [],
    candidates: [],
    counts: { approved: 0, pending: 0, pinned: 0 },
    truncated: false,
  }),
  lineage: async (recordId) => ({
    bot: "kami",
    found: false,
    record_id: recordId,
    record: null,
    ancestors: [],
    descendants: [],
    unresolved_refs: [],
    claim_boundary: "",
  }),
  approve: async (candidateId) => ({ ok: true, candidate_id: candidateId, record_id: "rec_1" }),
  reject: async (candidateId) => ({ ok: true, candidate_id: candidateId }),
  pin: async (recordId, pinned) => ({ ok: true, record_id: recordId, pinned }),
};

describe("RoomMemoryCard", () => {
  it("renders room notes cleanly separated and falls back gracefully before async memory loads", () => {
    const html = renderToStaticMarkup(
      <RoomMemoryCard
        bot="kami"
        roomNotes={"Releases wait for Sam's yes\nAlways verify empty CSV rows"}
        api={NOOP_API}
      />,
    );
    expect(html).toContain('data-testid="room-memory-card"');
    expect(html).toContain("Releases wait for Sam&#x27;s yes");
    expect(html).toContain("Always verify empty CSV rows");
    expect(html).toContain("2 rules");
  });

  it("renders empty state when neither OMH rules nor room notes exist", () => {
    const html = renderToStaticMarkup(<RoomMemoryCard bot={null} roomNotes="" api={NOOP_API} />);
    expect(html).toContain("0 rules");
    expect(html).toContain("No saved rules yet");
  });
});
