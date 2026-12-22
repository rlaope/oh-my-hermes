import { describe, expect, it } from "vitest";
import {
  addCustomKey,
  addPresetKey,
  AGENT_KEY_PRESETS,
  consumeArmedLatches,
  countCustomKeys,
  DEFAULT_KEYBAR_ITEMS,
  defaultKeyBarConfig,
  emptyLatches,
  MAX_CUSTOM_KEYS,
  moveKeyItem,
  parseKeyBarConfig,
  removeKeyItem,
  toggleLatch,
} from "./keyBarConfig";
import { keyText } from "./keys";

describe("mobile key bar config & sticky modifier latches (rule 96)", () => {
  it("supports adding up to 64 custom keys, reordering, removing, presets, and safe JSON round-trip", () => {
    let cfg = defaultKeyBarConfig();
    expect(cfg.items.length).toBe(DEFAULT_KEYBAR_ITEMS.length);

    cfg = addPresetKey(cfg, AGENT_KEY_PRESETS[0]);
    expect(cfg.items.some((x) => x.id === AGENT_KEY_PRESETS[0].id)).toBe(true);
    // Duplicate preset is a no-op
    const same = addPresetKey(cfg, AGENT_KEY_PRESETS[0]);
    expect(same.items.length).toBe(cfg.items.length);

    for (let i = 0; i < MAX_CUSTOM_KEYS; i++) {
      const next = addCustomKey(cfg, { label: `K${i}`, text: `echo ${i}` });
      expect(next).not.toBeNull();
      cfg = next!;
    }
    expect(countCustomKeys(cfg.items)).toBe(MAX_CUSTOM_KEYS);
    // 65th custom key is refused cleanly
    expect(addCustomKey(cfg, { label: "Overflow", text: "nope" })).toBeNull();

    const moved = moveKeyItem(cfg, 0, 1);
    expect(moved.items[1].id).toBe(cfg.items[0].id);

    const removed = removeKeyItem(moved, "custom-1");
    expect(removed.items.some((x) => x.id === "custom-1")).toBe(false);

    const reparsed = parseKeyBarConfig(JSON.stringify(removed));
    expect(reparsed.items.length).toBe(removed.items.length);
    expect(parseKeyBarConfig("not-json").items.length).toBe(DEFAULT_KEYBAR_ITEMS.length);
  });

  it("handles sticky Ctrl/Alt/Shift armed one-shot vs locked states and chord byte generation", () => {
    let latches = emptyLatches();
    latches = { ...latches, ctrl: toggleLatch(latches.ctrl) };
    expect(latches.ctrl).toBe("armed");
    latches = { ...latches, alt: toggleLatch(latches.alt, true) };
    expect(latches.alt).toBe("locked");

    const after = consumeArmedLatches(latches);
    expect(after.ctrl).toBe("off");
    expect(after.alt).toBe("locked");

    expect(keyText({ kind: "named", key: "tab", ctrl: false, shift: true }, false)).toBe("\x1b[Z");
    expect(keyText({ kind: "named", key: "enter", ctrl: false, shift: true }, false)).toBe("\x1b[13;2u");
    expect(keyText({ kind: "text", text: "x", ctrl: false, alt: true }, false)).toBe("\x1bx");
    expect(keyText({ kind: "text", text: "a", ctrl: false, shift: true }, false)).toBe("A");
    expect(keyText({ kind: "named", key: "pgup", ctrl: false }, false)).toBe("\x1b[5~");
    expect(keyText({ kind: "named", key: "f1", ctrl: false }, false)).toBe("\x1bOP");
    expect(keyText({ kind: "named", key: "up", ctrl: true, alt: true, shift: true }, false)).toBe("\x1b[1;8A");
  });

  it("the terminal keys offer the camera on a phone: right after the file upload, and a saved bar keeps it", () => {
    const ids = defaultKeyBarConfig().items.map((x) => x.id);
    expect(ids.indexOf("camera")).toBe(ids.indexOf("upload") + 1);
    const camera = { id: "camera", kind: "action", action: "camera" };
    expect(parseKeyBarConfig(JSON.stringify({ v: 1, items: [camera] })).items).toEqual([camera]);
  });
});
