import type { BridgeLike } from "../store";
import type { BridgeEvent } from "../../lib/protocol";

/** A fresh connection per fixture. Only the event-driven stores retain a listener. */
export function testConnection(
  subscribe?: (listener: (event: BridgeEvent) => void) => void,
): Pick<BridgeLike, "connect" | "onAny" | "onStatus"> {
  return {
    connect: async () => {},
    onAny: subscribe
      ? (handler) => {
          subscribe(handler);
          return () => {};
        }
      : () => () => {},
    onStatus: () => () => {},
  };
}

export function quietBridge(): BridgeLike {
  return {
    ...testConnection(),
    request: (async () => ({})) as BridgeLike["request"],
  };
}

/** Default replies after the fixture has handled its scenario-specific operations. */
export function emptyWorkspaceReply(op: string) {
  if (op === "elsewhere.list") return { sessions: [] };
  if (op === "routines.list") return { routines: [] };
  if (op === "automations.list") return { automations: [] };
  if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
  return {};
}
