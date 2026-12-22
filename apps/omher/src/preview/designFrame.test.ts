import { describe, expect, it } from "vitest";
import { previewFrameOrigin, readDesignFrameMessage } from "./designPick";

const frame = {} as Window;
const other = {} as Window;
const PICK = { tag: "BUTTON", selector: "#save", text: "  Save\n changes ", rect: { x: 1.4, y: 2, width: 30, height: 10.6 } };
const event = (over: Partial<Pick<MessageEvent, "source" | "origin" | "data" | "ports">> = {}) => ({
  source: frame,
  origin: "null",
  data: { type: "omher-design-pick", payload: PICK },
  ports: [] as readonly MessagePort[],
  ...over,
});

describe("preview frame Design Mode messages", () => {
  it("expects the opaque origin from a sandboxed frame and the proxy origin otherwise", () => {
    expect(previewFrameOrigin("https://omher.example", true)).toBe("null");
    expect(previewFrameOrigin("http://127.0.0.1:4100", false)).toBe("http://127.0.0.1:4100");
    expect(previewFrameOrigin(null, true)).toBeNull();
  });

  it("accepts a pick from the preview frame and its origin, sanitized", () => {
    expect(readDesignFrameMessage(event(), frame, "null")).toEqual({
      kind: "pick",
      pick: { tag: "button", selector: "#save", text: "Save changes", rect: { x: 1, y: 2, width: 30, height: 11 } },
    });
  });

  it("rejects a pick from another window or another origin", () => {
    expect(readDesignFrameMessage(event({ source: other }), frame, "null")).toBeNull();
    expect(readDesignFrameMessage(event({ source: null }), frame, "null")).toBeNull();
    expect(readDesignFrameMessage(event(), null, "null")).toBeNull();
    expect(readDesignFrameMessage(event({ origin: "https://evil.example" }), frame, "null")).toBeNull();
    expect(readDesignFrameMessage(event(), frame, null)).toBeNull();
  });

  it("rejects malformed payloads and unknown types", () => {
    for (const data of [null, "omher-design-pick", { type: "omher-design-pick" }, { type: "omher-design-pick", payload: { tag: 3 } }, { type: "omher-design-pick", payload: [] }, { type: "other", payload: PICK }]) {
      expect(readDesignFrameMessage(event({ data }), frame, "null")).toBeNull();
    }
  });

  it("reads the bridge's ready message with the port it hands over", () => {
    const { port1 } = new MessageChannel();
    expect(readDesignFrameMessage(event({ data: { type: "omher-design-ready" }, ports: [port1] }), frame, "null")).toEqual({ kind: "ready", port: port1 });
    expect(readDesignFrameMessage(event({ data: { type: "omher-design-ready" } }), frame, "null")).toEqual({ kind: "ready", port: null });
    port1.close();
  });
});
