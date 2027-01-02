import { describe, expect, it, vi } from "vitest";
import { noteServerMode } from "./remote";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot, SuggestionProfileState } from "../lib/protocol";
import { createStore, type BridgeLike } from "../state/store";
import { SuggestionProfileControls } from "../settings/SuggestionProfile";

const BOTS = ["kami", "workstation:kami"].map((name): Bot => ({
  name, display_name: name, is_default: false, model: "m", provider: "p", description: "", status: "online", running: false,
}));
const PROFILE: SuggestionProfileState = {
  host: "workstation", profile: "kami", configured: null, effective: true, writable: true, revision: "old", runtime_verified: false,
};
const saved = { ...PROFILE, configured: false, effective: false, revision: "new" };
const bot = BOTS[1].name;

function fixture() {
  let value = PROFILE;
  const request = vi.fn(async (op: string, _params: unknown) => {
    if (op === "suggestion.profile.get") return value;
    if (op === "suggestion.profile.set") return (value = saved);
    throw new Error(`Unexpected op ${op}`);
  });
  const bridge: BridgeLike = {
    connect: async () => {}, onAny: () => () => {}, onStatus: () => () => {}, request: request as BridgeLike["request"],
  };
  const store = createStore(bridge);
  store.dispatch({ type: "bots", bots: BOTS });
  store.dispatch({ type: "conn", status: "open" });
  const open = () => store.actions.openSettings(`bot:${bot}`);
  const shown = () => store.getState().suggestionProfiles?.[bot];
  const ready = async () => { open(); await vi.waitFor(() => expect(shown()?.value).toEqual(PROFILE)); };
  const change = (pending: boolean, target = bot) => store.dispatch({ type: "event", now: 1, ev: { event: "suggestion.profile.changed", bot: target, pending } });
  return { store, request, open, shown, ready, change, setValue: (next: SuggestionProfileState) => { value = next; } };
}

const render = (value?: SuggestionProfileState, readError?: string) => renderToStaticMarkup(
  <SuggestionProfileControls title="Next message suggestions" bot={bot} connected entry={{ value, readError }} pending={false} refresh={() => {}} save={() => {}} />,
);

describe("profile-wide suggestion setting", () => {
  it("puts the profile state and actions before optional details, without mistaking a default for a choice", () => {
    const html = render(PROFILE);
    expect(html).toContain("<details");
    const summary = html.split("<details")[0];
    for (const word of ["On", "Hermes default", "other apps", "may incur", "suggestion-profile-disable"]) {
      expect(summary).toContain(word);
    }
    expect(summary).not.toContain("already prepared");
    expect(summary).toContain("Save as on");
    expect(render({ ...PROFILE, effective: false })).toContain("Save as off");
    expect(render(saved)).not.toContain("Save as off");
    expect(summary).not.toContain('aria-pressed="true"');
    expect(render(saved)).toContain('aria-pressed="true"');
    expect(render({ ...saved, effective: true })).toContain("Off");
    expect(render({ ...saved, effective: true })).toContain("On");
    expect(render({ ...PROFILE, host: "local" })).toContain("SSH");
    expect(render({ ...PROFILE, writable: false })).not.toContain('data-testid="suggestion-profile-enable"');
  });

  it("shows the registered target, inherited state, profile-wide impact, and cost without claiming runtime apply", () => {
    const html = render(PROFILE);
    for (const detail of ["workstation", "kami", "Not set", "On", "all conversations", "other apps", "may incur", "already prepared", "not verified"]) {
      expect(html, detail).toContain(detail);
    }
    expect(html).not.toContain('data-testid="suggestion-profile-confirm"');
    const explicitOff = render(saved);
    expect(explicitOff).not.toContain("Not set");
    expect(explicitOff).toContain("Off");
  });

  it("does not read or write the hidden profile control on WSL", async () => {
    const f = fixture();
    await f.ready();
    noteServerMode({ mode: "wsl", distro: "Ubuntu" });
    try {
      await f.store.actions.saveSuggestionProfile(bot, false, PROFILE.revision);
      await f.store.actions.refreshSuggestionProfile(bot);
      expect(f.request.mock.calls).toEqual([["suggestion.profile.get", { bot }]]);
    } finally {
      noteServerMode({ mode: "local" });
    }
  });

  it("does not write on opening; only a fresh revision for this bot can be confirmed", async () => {
    const f = fixture();
    await f.ready();
    expect(f.request.mock.calls).toEqual([["suggestion.profile.get", { bot }]]);
    await f.store.actions.saveSuggestionProfile("kami", false, PROFILE.revision);
    await f.store.actions.saveSuggestionProfile(bot, false, "stale");
    expect(f.request.mock.calls).toEqual([["suggestion.profile.get", { bot }]]);
    await Promise.all([f.store.actions.saveSuggestionProfile(bot, false, PROFILE.revision), f.store.actions.saveSuggestionProfile(bot, false, PROFILE.revision)]);
    expect(f.request.mock.calls).toEqual([
      ["suggestion.profile.get", { bot }],
      ["suggestion.profile.set", { bot, enabled: false, expected: "old", confirmed: true }],
      ["suggestion.profile.get", { bot }],
    ]);
    expect(f.shown()).toMatchObject({ value: saved, notice: "saved" });
  });

  it("locks/unavailable states fail closed and distinguish an unsupported backend", async () => {
    const f = fixture();
    const locked = { ...PROFILE, writable: false };
    f.setValue(locked);
    f.open();
    await vi.waitFor(() => expect(f.shown()?.value).toEqual(locked));
    expect(render(locked)).toContain("locked by Hermes policy");
    expect(render(undefined, "suggestion_unsupported")).toContain("does not support");
    expect(render(undefined, "suggestion_unsupported")).not.toContain('data-testid="suggestion-profile-change"');
    await f.store.actions.saveSuggestionProfile(bot, false, PROFILE.revision);
    expect(f.request.mock.calls).toEqual([["suggestion.profile.get", { bot }]]);
  });

  it("re-reads on notifications, reconnect, reopening, and a manual/focus refresh without writing", async () => {
    const f = fixture();
    await f.ready();
    f.change(true, "kami");
    expect(f.shown()?.value).toEqual(PROFILE);
    f.change(true);
    expect(f.shown()?.value).toBeUndefined();
    f.setValue(saved);
    f.change(false);
    await vi.waitFor(() => expect(f.shown()?.value).toEqual(saved));
    f.setValue(PROFILE);
    f.store.dispatch({ type: "conn", status: "closed" });
    f.store.dispatch({ type: "conn", status: "open" });
    await vi.waitFor(() => expect(f.shown()?.value).toEqual(PROFILE));
    f.store.actions.closeSettings();
    f.setValue(saved);
    f.open();
    await vi.waitFor(() => expect(f.shown()?.value).toEqual(saved));
    f.setValue(PROFILE);
    await f.store.actions.refreshSuggestionProfile(bot);
    expect(f.shown()?.value).toEqual(PROFILE);
    expect(f.request.mock.calls).toEqual(Array.from({ length: 5 }, () => ["suggestion.profile.get", { bot }]));
  });

  it("reconciles a lost save reply by reading, not retrying or claiming a verified save", async () => {
    const f = fixture();
    await f.ready();
    f.request.mockImplementationOnce(async () => { f.setValue(saved); throw { code: "suggestion_unverified" }; });
    await f.store.actions.saveSuggestionProfile(bot, false, PROFILE.revision);
    expect(f.shown()).toMatchObject({ value: saved, notice: "suggestion_unverified" });
    expect(f.request.mock.calls.map(([op]) => op)).toEqual(["suggestion.profile.get", "suggestion.profile.set", "suggestion.profile.get"]);
  });

  it("ignores a stale read from the prior connection", async () => {
    const f = fixture();
    let release!: (value: SuggestionProfileState) => void;
    f.request.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    f.open();
    f.store.dispatch({ type: "conn", status: "closed" });
    f.setValue(saved);
    f.store.dispatch({ type: "conn", status: "open" });
    await vi.waitFor(() => expect(f.shown()?.value).toEqual(saved));
    release(PROFILE);
    await Promise.resolve();
    expect(f.shown()?.value).toEqual(saved);
  });
});
