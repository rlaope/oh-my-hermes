// The opt-in next-prompt suggestion (BOUNDARY rule 96): `turn.end` offers one prompt, the empty composer shows it as
// ghost text, Tab or ArrowRight at the end fills the box, Esc drops it, nothing during an IME composition, and no key
// ever sends it. A new turn or an end that was not complete leaves none.
import { afterEach, describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot, BridgeEvent } from "../../lib/protocol";
import { createStore, getStore, type BridgeLike } from "../../state/store";
import { clearDrafts } from "../../app/drafts";
import { Composer } from "./Composer";
import { commandLike, suggestionKey, type SuggestionKeyEvent } from "./nextPrompt";
import { toWire } from "./skillTokens";

const BOT: Bot = {
  name: "kami",
  display_name: "Kami",
  is_default: true,
  model: "m",
  provider: "p",
  description: "",
  status: "online",
  running: false,
};
const OFFER = { text: "Run the linter next", source: "hermes" as const };
const key = (k: string, mods: Partial<SuggestionKeyEvent> = {}): SuggestionKeyEvent => ({
  key: k,
  shiftKey: false,
  altKey: false,
  ctrlKey: false,
  metaKey: false,
  ...mods,
});

describe("suggestionKey", () => {
  it("fills on a bare Tab, or ArrowRight at the end, and drops on Escape", () => {
    expect(suggestionKey(key("Tab"), "go on", false, true)).toBe("fill");
    expect(suggestionKey(key("ArrowRight"), "go on", false, true)).toBe("fill");
    expect(suggestionKey(key("ArrowRight"), "go on", false, false)).toBeNull();
    expect(suggestionKey(key("Escape"), "go on", false, true)).toBe("drop");
  });

  it("leaves every other key alone, Enter above all: nothing is ever sent", () => {
    for (const k of ["Enter", "a", "Backspace", "ArrowUp", "ArrowLeft"]) expect(suggestionKey(key(k), "go on", false, true)).toBeNull();
    expect(suggestionKey(key("Tab", { shiftKey: true }), "go on", false, true)).toBeNull();
    expect(suggestionKey(key("ArrowRight", { altKey: true }), "go on", false, true)).toBeNull();
    expect(suggestionKey(key("Tab", { metaKey: true }), "go on", false, true)).toBeNull();
  });

  it("does nothing while an input method composes, or with no ghost", () => {
    for (const k of ["Tab", "ArrowRight", "Escape"]) {
      expect(suggestionKey(key(k), "go on", true, true)).toBeNull();
      expect(suggestionKey(key(k), "", false, true)).toBeNull();
    }
  });
});

describe("commandLike", () => {
  it("names what this composer would run as a command", () => {
    for (const text of ["./thread split it", "./thread", "  ./thread go", "$plan the release", "$plan", "/new"]) expect(commandLike(text, []), text).toBe(true);
    for (const text of ["Run the tests", "./threads.sh twice", "Use $5 of budget", "Check ./thread.ts"]) expect(commandLike(text, []), text).toBe(false);
  });

  it("refuses a skill token anywhere, which sending would lift to a leading /skill", () => {
    expect(toWire("Please run $deploy now", ["deploy"])).toBe("/deploy Please run now");
    expect(commandLike("Please run $deploy now", ["deploy"])).toBe(true);
    // not a skill of this bot, a shell variable, or inside code: sent as typed, so offered
    expect(commandLike("Please run $deploy now", ["plan"])).toBe(false);
    expect(commandLike("Print $HOME first", ["deploy"])).toBe(false);
    expect(commandLike("Run `echo $deploy` first", ["deploy"])).toBe(false);
  });
});

describe("the store keeps one suggestion per chat, for the turn it came from", () => {
  const fixture = () => {
    const calls: string[] = [];
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string) => {
        calls.push(op);
        return {};
      }) as BridgeLike["request"],
    };
    const store = createStore(bridge);
    store.dispatch({ type: "event", ev: { event: "turn.start", bot: "kami" } as BridgeEvent, now: 1 });
    return { store, calls, event: (e: BridgeEvent) => store.dispatch({ type: "event", ev: e, now: 2 }) };
  };
  const end = (extra: object) => ({ event: "turn.end", bot: "kami", outcome: "done", ...extra }) as BridgeEvent;

  it("a complete turn's end offers it; a new turn, a drop and other ends do not", () => {
    const f = fixture();
    f.event(end({ suggestion: OFFER }));
    expect(f.store.getState().chats.kami.suggestion).toBe("Run the linter next");
    f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
    expect(f.store.getState().chats.kami.suggestion).toBeUndefined();
    f.event(end({ suggestion: OFFER }));
    f.store.actions.dropSuggestion("kami");
    expect(f.store.getState().chats.kami.suggestion).toBeUndefined();
    for (const extra of [{ outcome: "interrupted" }, { outcome: "error", error: "x" }, { quiet: true }]) {
      f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
      f.event(end({ suggestion: OFFER, ...extra }));
      expect(f.store.getState().chats.kami.suggestion).toBeUndefined();
    }
    expect(f.calls).toEqual([]); // offering, showing and dropping it ask the bridge for nothing, least of all a send
  });

  it("is kept per chat: a thread's suggestion is not the main chat's", () => {
    const f = fixture();
    f.event({ event: "turn.end", bot: "kami", session: "th-1", outcome: "done", suggestion: OFFER } as BridgeEvent);
    expect(f.store.getState().chats.kami.suggestion).toBeUndefined();
    expect(Object.values(f.store.getState().chats).filter((c) => c.suggestion)).toHaveLength(1);
  });
});

describe("the composer shows it as ghost text in the empty box only", () => {
  afterEach(() => {
    getStore().dispatch({ type: "suggestion.drop", bot: BOT.name });
    clearDrafts();
  });
  const offer = () =>
    getStore().dispatch({ type: "event", ev: { event: "turn.end", bot: BOT.name, outcome: "done", suggestion: OFFER } as BridgeEvent, now: 1 });
  const render = (props: { running?: boolean; offline?: boolean; asking?: boolean } = {}) =>
    renderToStaticMarkup(
      <Composer bot={BOT} running={!!props.running} asking={props.asking} offline={!!props.offline} onSend={() => {}} onStop={() => {}} />,
    );

  it("draws it in the mirror, with its key, in place of the placeholder", () => {
    offer();
    const html = render();
    expect(html).toContain('data-testid="composer-suggestion"');
    expect(html).toContain("Run the linter next");
    expect(html).toContain('placeholder=""');
    // the box is described by a visually hidden node (aria-describedby), not aria-description
    const said = /<span id="([^"]+)" class="cm-ghost-say"/.exec(html);
    expect(said).not.toBeNull();
    expect(html).toContain(`aria-describedby="${said![1]}"`);
    expect(html).not.toContain("aria-description=");
    expect(html).toContain('class="composer"'); // nothing in the box: Send stays off until the person fills it
  });

  it("hides it while a turn runs, the bot is offline or a card asks", () => {
    offer();
    for (const props of [{ running: true }, { offline: true }, { asking: true }]) {
      expect(render(props)).not.toContain('data-testid="composer-suggestion"');
    }
  });

  it("never shows one this box would run as a command", () => {
    for (const text of ["./thread split the work", "$plan the release"]) {
      getStore().dispatch({ type: "event", ev: { event: "turn.end", bot: BOT.name, outcome: "done", suggestion: { text, source: "hermes" } } as BridgeEvent, now: 1 });
      const html = render();
      expect(html, text).not.toContain('data-testid="composer-suggestion"');
      expect(html, text).not.toContain("aria-describedby");
    }
  });

  it("shows nothing once it was dropped", () => {
    offer();
    getStore().dispatch({ type: "suggestion.drop", bot: BOT.name });
    expect(render()).not.toContain('data-testid="composer-suggestion"');
  });
});
