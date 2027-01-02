// The opt-in next-prompt suggestion (BOUNDARY rule 96): `prompt.suggestion` offers one official prompt, the empty composer shows it as
// ghost text, Tab or ArrowRight at the end fills the box, Esc drops it, nothing during an IME composition, and no key
// ever sends it. A new turn or an end that was not complete leaves none.
import { testBot } from "../../state/__fixtures__/bridge";
import { afterEach, describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot, BridgeEvent } from "../../lib/protocol";
import { createStore, getStore, type BridgeLike } from "../../state/store";
import { clearDrafts, setDraft } from "../../app/drafts";
import { Composer } from "./Composer";
import { commandLike, suggestionKey, type SuggestionKeyEvent } from "./nextPrompt";
import { toWire } from "./skillTokens";

const BOT: Bot = testBot({ is_default: true });
const OFFER = "Run the linter next";
const admission = "submit-1";
const start = (extra: object = {}): BridgeEvent => ({ event: "turn.start", bot: BOT.name, admission_key: admission, ...extra });
const end = (extra: object = {}): BridgeEvent => ({ event: "turn.end", bot: BOT.name, outcome: "done", ...extra });
const candidate = (extra: object = {}): BridgeEvent => ({ event: "prompt.suggestion", bot: BOT.name, text: OFFER, turn_id: "screen-1", admission_key: admission, ...extra });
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
    for (const text of ["./thread split it", "./thread", "  ./thread go", "$plan the release", "$plan", "/new", "/new other", "  !echo x", "/btw a question"]) expect(commandLike(text, []), text).toBe(true);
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
    store.dispatch({ type: "conn", status: "open" });
    store.dispatch({ type: "select", bot: BOT.name });
    return { store, calls, event: (ev: BridgeEvent) => store.dispatch({ type: "event", ev, now: 2 }) };
  };

  it("only accepts a standalone candidate for a matched, complete turn, once", () => {
    const f = fixture();
    const shown = () => f.store.getState().chats.kami?.suggestion;
    f.event(start());
    f.event(candidate());
    expect(shown()).toBeUndefined();
    f.event(end({ suggestion: { text: "legacy", source: "state" } }));
    expect(shown()).toBeUndefined();
    f.event(candidate({ admission_key: "foreign" }));
    expect(shown()).toBeUndefined();
    f.event(candidate());
    expect(shown()).toBe(OFFER);
    f.store.actions.dropSuggestion(BOT.name);
    f.event(candidate());
    expect(shown()).toBeUndefined();
    for (const extra of [{ outcome: "interrupted" }, { outcome: "error" }, { quiet: true }]) {
      f.event(start());
      f.event(end(extra));
      f.event(candidate());
      expect(shown()).toBeUndefined();
    }
    expect(f.calls).toEqual([]);
  });

  it("invalidates on profile notifications, reconnect, a new turn, and navigation", () => {
    const f = fixture();
    const shown = () => f.store.getState().chats.kami?.suggestion;
    const finish = () => { f.event(start()); f.event(end()); f.event(candidate()); };
    finish();
    expect(shown()).toBe(OFFER);
    f.event({ event: "suggestion.profile.changed", bot: BOT.name, pending: true });
    finish();
    expect(shown()).toBeUndefined();
    f.event({ event: "suggestion.profile.changed", bot: BOT.name, pending: false });
    f.event(candidate());
    expect(shown()).toBeUndefined();
    finish();
    expect(shown()).toBe(OFFER);
    f.store.dispatch({ type: "conn", status: "closed" });
    f.store.dispatch({ type: "conn", status: "open" });
    f.event(candidate());
    expect(shown()).toBeUndefined();
    finish();
    f.event(start({ admission_key: "next" }));
    f.event(candidate());
    expect(shown()).toBeUndefined();
    f.event(end());
    f.store.dispatch({ type: "select", bot: "other" });
    f.store.dispatch({ type: "select", bot: BOT.name });
    f.event(candidate({ admission_key: "next" }));
    expect(shown()).toBeUndefined();
  });

  it("a thread's candidate is neither admitted to an unseen thread nor shown in main", () => {
    const f = fixture();
    const thread = { session: "th-1" };
    f.event(start(thread));
    f.event(end(thread));
    f.event(candidate(thread));
    expect(Object.values(f.store.getState().chats).filter((c) => c.suggestion)).toHaveLength(0);
    f.store.dispatch({ type: "ui.thread", bot: BOT.name, thread: "th-1" });
    f.event(start(thread));
    f.event(end(thread));
    f.event(candidate(thread));
    expect(f.store.getState().chats.kami?.suggestion).toBeUndefined();
    expect(f.store.getState().chats["fold:kami:th-1"].suggestion).toBe(OFFER);
  });
});

describe("the composer shows it as ghost text in the empty box only", () => {
  afterEach(() => {
    getStore().dispatch({ type: "suggestion.drop", bot: BOT.name });
    clearDrafts();
  });
  const offer = (text = OFFER) => {
    const store = getStore();
    store.dispatch({ type: "conn", status: "open" });
    store.dispatch({ type: "select", bot: BOT.name });
    for (const ev of [start(), end(), candidate({ text })]) store.dispatch({ type: "event", ev, now: 1 });
  };
  const render = (props: { running?: boolean; offline?: boolean; asking?: boolean } = {}) =>
    renderToStaticMarkup(
      <Composer bot={BOT} running={!!props.running} asking={props.asking} offline={!!props.offline} onSend={() => {}} onStop={() => {}} />,
    );

  it("draws it in the mirror, with its key, in place of the placeholder", () => {
    offer();
    const html = render();
    for (const fragment of ['data-testid="composer-suggestion"', "Run the linter next", 'placeholder=""'])
      expect(html).toContain(fragment);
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
      offer(text);
      const html = render();
      expect(html, text).not.toContain('data-testid="composer-suggestion"');
      expect(html, text).not.toContain("aria-describedby");
    }
  });

  it("hides the candidate without replacing or trimming an existing Korean draft", () => {
    offer();
    setDraft(BOT.name, "한글 초안 ");
    const html = render();
    expect(html).toContain("한글 초안 ");
    expect(html).not.toContain('data-testid="composer-suggestion"');
  });

  it("shows nothing once it was dropped", () => {
    offer();
    getStore().dispatch({ type: "suggestion.drop", bot: BOT.name });
    expect(render()).not.toContain('data-testid="composer-suggestion"');
  });
});