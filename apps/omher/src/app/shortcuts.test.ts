// App-wide keyboard shortcuts: Ctrl+` on every OS, cross-platform tiling/navigation chords, non-Latin physical keys,
// and never while an input method composes.
import { describe, expect, it } from "vitest";
import { shortcutFor } from "./shortcuts";

type K = Parameters<typeof shortcutFor>[0];
const k = (key: string, code: string | undefined, m: Partial<K> = {}): K => ({ key, code, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...m });

describe("Ctrl+` opens the terminal panel", () => {
  it("is Ctrl+` on macOS and on Windows/Linux alike", () => {
    for (const mac of [true, false]) {
      expect(shortcutFor(k("`", "Backquote", { ctrlKey: true }), mac)).toEqual({ kind: "terminal" });
    }
  });

  it("goes by the key's place, so non-US layouts work (Korean, German, French, Japanese)", () => {
    for (const mac of [true, false]) {
      // Korean 2-set: the same key, but the layout may report ₩ or ` ; German: ^ ; French AZERTY: ²
      for (const key of ["`", "₩", "^", "²", "Dead", "半角/全角"]) {
        expect(shortcutFor(k(key, "Backquote", { ctrlKey: true }), mac), `${key} mac=${mac}`).toEqual({ kind: "terminal" });
      }
    }
    // an engine with no `code`: the character decides
    expect(shortcutFor(k("`", undefined, { ctrlKey: true }), false)).toEqual({ kind: "terminal" });
  });

  it("is not ⌘`, Ctrl+Shift+` (on macOS), Ctrl+Alt+` or a plain `", () => {
    expect(shortcutFor(k("`", "Backquote", { metaKey: true }), true)).toEqual({ kind: "prev-target" });
    expect(shortcutFor(k("~", "Backquote", { ctrlKey: true, shiftKey: true }), true)).toBeNull();
    expect(shortcutFor(k("`", "Backquote", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("`", "Backquote", { ctrlKey: true, metaKey: true }), true)).toBeNull();
    expect(shortcutFor(k("`", "Backquote"), true)).toBeNull();
    // another key that prints ` on some layout is not the shortcut
    expect(shortcutFor(k("`", "Equal", { ctrlKey: true }), false)).toBeNull();
  });

  it("does nothing while an input method is composing", () => {
    expect(shortcutFor(k("`", "Backquote", { ctrlKey: true, isComposing: true }), true)).toBeNull();
    expect(shortcutFor(k("Process", "Backquote", { ctrlKey: true, keyCode: 229 }), false)).toBeNull();
  });

  it("leaves ⌘J as next-ask (not the terminal)", () => {
    expect(shortcutFor(k("j", "KeyJ", { metaKey: true }), true)).toEqual({ kind: "next-ask" });
    expect(shortcutFor(k("j", "KeyJ", { ctrlKey: true }), false)).toEqual({ kind: "next-ask" });
  });
});

describe("cross-platform navigation and tiling shortcuts", () => {
  it("maps ⌘N / Ctrl+N to the + menu and ⌘T / Ctrl+Shift+T to a new shell at once", () => {
    expect(shortcutFor(k("n", "KeyN", { metaKey: true }), true)).toEqual({ kind: "new-session" });
    expect(shortcutFor(k("n", "KeyN", { ctrlKey: true }), false)).toEqual({ kind: "new-session" });
    expect(shortcutFor(k("t", "KeyT", { metaKey: true }), true)).toEqual({ kind: "new-shell" });
    expect(shortcutFor(k("T", "KeyT", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "new-shell" });
    // Ctrl+T without Shift on Win/Linux is left to the terminal/program
    expect(shortcutFor(k("t", "KeyT", { ctrlKey: true }), false)).toBeNull();
  });

  it("maps ⌘B / Ctrl+Shift+B to toggle-sidebar, ⌘P / Ctrl+Shift+P to goto-picker, ⌘` / Ctrl+Shift+` to prev-target", () => {
    expect(shortcutFor(k("b", "KeyB", { metaKey: true }), true)).toEqual({ kind: "toggle-sidebar" });
    expect(shortcutFor(k("B", "KeyB", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "toggle-sidebar" });
    expect(shortcutFor(k("p", "KeyP", { metaKey: true }), true)).toEqual({ kind: "goto-picker" });
    expect(shortcutFor(k("P", "KeyP", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "goto-picker" });
    expect(shortcutFor(k("`", "Backquote", { metaKey: true }), true)).toEqual({ kind: "prev-target" });
    expect(shortcutFor(k("~", "Backquote", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "prev-target" });
  });

  it("maps ⌘⌥1..9 / Ctrl+Alt+1..9 to space jump and skips AltGraph", () => {
    // macOS Option+1 produces "¡" on US layout
    expect(shortcutFor(k("¡", "Digit1", { metaKey: true, altKey: true }), true)).toEqual({ kind: "space", index: 0 });
    expect(shortcutFor(k("9", "Digit9", { ctrlKey: true, altKey: true }), false)).toEqual({ kind: "space", index: 8 });
    expect(
      shortcutFor(k("1", "Digit1", { ctrlKey: true, altKey: true, getModifierState: (m) => m === "AltGraph" }), false),
    ).toBeNull();
    // European Windows AltGr / Ctrl+Alt printable punctuation (e.g. German Ctrl+Alt+7 -> "{") without AltGraph flag
    expect(shortcutFor(k("{", "Digit7", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("[", "Digit8", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("]", "Digit9", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("@", "Digit2", { ctrlKey: true, altKey: true }), false)).toBeNull();
    // European non-ASCII AltGr digits (², ³, €, £) also never jump spaces
    expect(shortcutFor(k("²", "Digit2", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("€", "Digit5", { ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(shortcutFor(k("£", "Digit3", { ctrlKey: true, altKey: true }), false)).toBeNull();
    // German/Nordic non-bracket character on physical BracketRight/Left does not hijack session stepping
    expect(shortcutFor(k("+", "BracketRight", { metaKey: true, shiftKey: true }), true)).toBeNull();
  });

  it("maps ⌘= / ⌘- / ⌘0 and Ctrl+= / Ctrl+- / Ctrl+0 to global UI zoom", () => {
    expect(shortcutFor(k("=", "Equal", { metaKey: true }), true)).toEqual({ kind: "zoom-in" });
    expect(shortcutFor(k("+", "Equal", { metaKey: true, shiftKey: true }), true)).toEqual({ kind: "zoom-in" });
    expect(shortcutFor(k("-", "Minus", { metaKey: true }), true)).toEqual({ kind: "zoom-out" });
    expect(shortcutFor(k("0", "Digit0", { metaKey: true }), true)).toEqual({ kind: "zoom-reset" });
    expect(shortcutFor(k("=", "Equal", { ctrlKey: true }), false)).toEqual({ kind: "zoom-in" });
    expect(shortcutFor(k("-", "Minus", { ctrlKey: true }), false)).toEqual({ kind: "zoom-out" });
    expect(shortcutFor(k("0", "Digit0", { ctrlKey: true }), false)).toEqual({ kind: "zoom-reset" });
    // Ctrl+Shift+- (readline undo) is not hijacked
    expect(shortcutFor(k("_", "Minus", { ctrlKey: true, shiftKey: true }), false)).toBeNull();
  });

  it("maps Ctrl+Shift+J and Ctrl+Shift+G on Win/Linux for terminal-safe access", () => {
    expect(shortcutFor(k("J", "KeyJ", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "next-ask" });
    expect(shortcutFor(k("G", "KeyG", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "graph" });
    expect(shortcutFor(k("G", "KeyG", { metaKey: true, shiftKey: true }), true)).toEqual({ kind: "graph" });
  });

  it("works on Korean/Japanese/Russian layouts via physical e.code fallback (when not composing)", () => {
    // Korean 2-set: ㅔ=KeyP, ㅠ=KeyB, ㅅ=KeyT, ㅏ=KeyK, ㅓ=KeyJ, ㅎ=KeyG
    expect(shortcutFor(k("ㅔ", "KeyP", { metaKey: true }), true)).toEqual({ kind: "goto-picker" });
    expect(shortcutFor(k("ㅠ", "KeyB", { ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "toggle-sidebar" });
    expect(shortcutFor(k("ㅅ", "KeyT", { metaKey: true }), true)).toEqual({ kind: "new-shell" });
    expect(shortcutFor(k("ㅏ", "KeyK", { metaKey: true }), true)).toEqual({ kind: "search" });
    expect(shortcutFor(k("ㅓ", "KeyJ", { metaKey: true }), true)).toEqual({ kind: "next-ask" });
    expect(shortcutFor(k("ㅎ", "KeyG", { metaKey: true, shiftKey: true }), true)).toEqual({ kind: "graph" });
    // Russian: ю=Period, б=Comma, ₩=Backquote
    expect(shortcutFor(k("ю", "Period", { metaKey: true }), true)).toEqual({ kind: "details" });
    expect(shortcutFor(k("б", "Comma", { metaKey: true }), true)).toEqual({ kind: "settings" });
    expect(shortcutFor(k("₩", "Backquote", { metaKey: true }), true)).toEqual({ kind: "prev-target" });
    // Composing Korean still returns null
    expect(shortcutFor(k("ㅔ", "KeyP", { metaKey: true, isComposing: true }), true)).toBeNull();
  });
});

describe("⌘⇧[ ] step order", () => {
  it("follows the sidebar: one folder spelled with and without a trailing slash is one group", async () => {
    const { terminalOrder } = await import("./shortcuts");
    const rows = [
      { id: "a", cwd: "/w/app/" },
      { id: "b", cwd: "/w/other" },
      { id: "c", cwd: "/w/app" },
    ];
    expect(terminalOrder(rows, [])).toEqual(["a", "c", "b"]);
    expect(terminalOrder(rows, ["/w/other"])).toEqual(["b", "a", "c"]);
  });
});
