import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ConnectionsAnswer, ConnectionSource } from "../lib/protocol";
import { limitText, ServiceList, ServiceView, whyText } from "./ConnectionsPage";
import { activeLogin, found, groups, readKey, services, stateText, type Reads } from "./list";
import { decide, worst, type Fact } from "./status";

const NOW = Date.parse("2026-12-27T12:00:00Z");
const messenger = (status: string, reason = ""): Fact => ({ kind: "messenger", id: "discord", status, reason }) as Fact;
const app = (o: object = {}): Fact => ({ kind: "app", id: "notion", config: "installed", live: "", live_why: "", needs_auth: false, disabled: false, ...o }) as Fact;
const model = (o: object = {}): Fact => ({ kind: "model", id: "openrouter", ok: 0, exhausted: 0, dead: 0, unknown: 0, resets_at: null, ...o });
const plugin = (o: object = {}): Fact => ({ kind: "plugin", id: "weather", enabled: true, saved: 0, missing: [], missing_n: 0, optional: [], optional_n: 0, ...o });
const manager = (o: object = {}): Fact => ({ kind: "manager", id: "onepassword", name: "1Password", enabled: true, unlocked: false, ...o });
const gh = (state: string, login = "octocat", why: "" | "refused" | "other" | "unreachable" = ""): Fact => ({ kind: "github", login, host: "github.com", state, why });
const agent = (o: object | null | undefined): Fact =>
  ({ kind: "agent", login: o && { logged_in: true, email: null, plan: null, method: null, ...o } }) as Fact;

describe("the state of a service, cell by cell", () => {
  it.each<[string, Fact, string, string]>([
    ["messenger connected", messenger("connected"), "connected", "pf.st.connected"],
    ["messenger connected again after a refused token", messenger("connected", "discord_token_rejected"), "connected", "pf.st.connected"],
    ["messenger with a refused token", messenger("failed", "discord_token_rejected"), "signin", "pf.r.token"],
    ["messenger without its intents", messenger("failed", "discord_privileged_intents"), "error", "pf.r.intents"],
    ["messenger failed", messenger("failed"), "error", "pf.st.failed"],
    ["messenger disconnected", messenger("disconnected"), "error", "pf.st.disconnected"],
    ["messenger degraded", messenger("degraded"), "error", "pf.st.degraded"],
    ["messenger reconnecting", messenger("reconnecting", "transient"), "error", "pf.st.reconnecting"],
    ["messenger unknown", messenger("unknown", "discord_token_rejected"), "unchecked", "pf.st.unknown"],
    ["messenger connecting", messenger("connecting"), "unchecked", "pf.st.connecting"],
    ["messenger in a state omher does not know", messenger("sleeping"), "unchecked", "pf.st.unknown"],
    ["messenger turned off", messenger("disabled"), "off", "pf.st.disabled"],

    ["app connected", app({ live: "connected" }), "connected", "cn.why.live"],
    ["app connected with no sign-in on file", app({ live: "connected", config: "needs_signin" }), "connected", "cn.why.live"],
    ["app whose sign-in was refused", app({ live: "failed", needs_auth: true }), "signin", "cn.why.refused"],
    ["app with no sign-in on file", app({ config: "needs_signin", live_why: "offline" }), "signin", "cn.why.noLogin"],
    ["app that failed", app({ live: "failed" }), "error", "cn.why.appFailed"],
    ["app configured", app({ live: "configured" }), "unchecked", "cn.why.idle"],
    ["app lazy", app({ live: "lazy" }), "unchecked", "cn.why.idle"],
    ["app connecting", app({ live: "connecting" }), "unchecked", "cn.why.idle"],
    ["app of a bot that is off", app({ live_why: "offline" }), "unchecked", "cn.why.offline"],
    ["app whose gateway did not answer", app({ live_why: "timeout" }), "unchecked", "cn.why.timeout"],
    ["app whose files could not be read", app({ config: "unknown" }), "unchecked", "cn.why.failed"],
    ["app turned off in the files", app({ config: "disabled", live: "connected" }), "off", "cn.why.off"],
    ["app turned off in the gateway", app({ disabled: true, needs_auth: true }), "off", "cn.why.off"],

    ["model key nothing tried", model({ ok: 1 }), "unchecked", "cn.why.keySaved"],
    ["model with every sign-in refused", model({ dead: 2 }), "signin", "cn.why.signedOut"],
    ["model with one of two refused", model({ dead: 1, ok: 1 }), "unchecked", "cn.why.someSignedOut"],
    ["model with a status omher does not know", model({ unknown: 1 }), "unchecked", "cn.why.keySaved"],
    ["model at its limit", model({ exhausted: 1 }), "unchecked", "cn.why.keySaved"],

    ["Claude Code signed in", agent({ login_expires_at: "2027-01-27T00:00:00Z" }), "connected", "cn.why.cli"],
    ["Codex signed in, no expiry", agent({}), "connected", "cn.why.cli"],
    ["agent signed out", agent({ logged_in: false }), "signin", "cn.why.noAccount"],
    ["Claude Code past its expiry", agent({ login_expires_at: "2026-12-27T11:59:00Z" }), "expired", "cn.why.expired"],
    ["agent that gave no answer", agent(null), "unchecked", "cn.why.notAsked"],
    ["agent still asked", agent(undefined), "unchecked", "cn.why.notAsked"],
    ["agent read from its file only", agent({ from_file: true }), "unchecked", "cn.why.notAsked"],

    ["GitHub account confirmed", gh("success"), "connected", "cn.why.gh"],
    ["GitHub with no account", gh("", ""), "signin", "cn.why.noAccount"],
    ["GitHub account GitHub refused", gh("error", "octocat", "refused"), "signin", "cn.why.ghRefused"],
    ["GitHub account GitHub answered otherwise", gh("error", "octocat", "other"), "error", "cn.why.ghOther"],
    ["GitHub offline", gh("error", "octocat", "unreachable"), "unchecked", "cn.why.ghUnreachable"],
    ["GitHub timed out", gh("timeout", "octocat", "unreachable"), "unchecked", "cn.why.ghUnreachable"],
    ["GitHub failed without a why (an older shell)", gh("error"), "unchecked", "cn.why.ghUnreachable"],
    ["GitLab exit 0", { kind: "gitlab", signed_in: true }, "connected", "cn.why.glab"],
    ["GitLab any other exit", { kind: "gitlab", signed_in: false }, "unchecked", "cn.why.glabNo"],

    ["manager unlocked", manager({ unlocked: true }), "unlocked", "cn.why.unlocked"],
    ["manager locked", manager(), "locked", "cn.why.locked"],
    ["manager turned off", manager({ enabled: false }), "off", "cn.why.off"],
    ["plugin key missing", plugin({ missing: ["WEATHER_KEY"], missing_n: 1 }), "signin", "cn.why.missing"],
    ["plugin key missing under a name omher does not show", plugin({ missing_n: 1 }), "signin", "cn.why.missingSome"],
    ["plugin key saved", plugin({ saved: 1 }), "unchecked", "cn.why.keySaved"],
    ["plugin with only an optional key, not set", plugin({ optional: ["WEATHER_KEY"], optional_n: 1 }), "unchecked", "cn.why.noneNeeded"],
    ["plugin with a needed key missing beside an optional one", plugin({ missing: ["A_KEY"], missing_n: 1, optional: ["B_KEY"], optional_n: 1 }), "signin", "cn.why.missing"],
    ["plugin turned off", plugin({ enabled: false, missing: ["WEATHER_KEY"], missing_n: 1 }), "off", "cn.why.off"],

    ["source of a bot that is off", { kind: "unread", why: "offline" }, "unchecked", "cn.why.offline"],
    ["source that did not answer", { kind: "unread", why: "timeout" }, "unchecked", "cn.why.timeout"],
    ["source that failed", { kind: "unread", why: "failed" }, "unchecked", "cn.why.failed"],
    ["source this Hermes lacks", { kind: "unread", why: "unsupported" }, "unchecked", "cn.why.unsupported"],
    ["source without Hermes", { kind: "unread", why: "missing" }, "unchecked", "cn.why.noHermes"],
  ])("%s", (_name, fact, state, why) => {
    expect(decide(fact, NOW)).toMatchObject({ state, why });
  });

  it("a used-up limit is a note, only when nothing else is left to use", () => {
    const at = decide(model({ exhausted: 1, resets_at: 1_798_372_800 }));
    expect(at.limit).toEqual({ until: 1_798_372_800 });
    expect(limitText(at)).toContain("Hermes tries it again");
    expect(limitText(decide(model({ exhausted: 1 })))).toBe("The limit is used up.");
    expect(decide(model({ exhausted: 1, ok: 1 })).limit).toBeUndefined();
    expect(limitText(decide(model({ ok: 1 })))).toBe("");
  });

  it("a saved key does not read as a fault, and a locked manager asks for nothing", () => {
    expect(stateText(decide(model({ ok: 1 })))).toBe("Key saved · not checked");
    expect(stateText(decide(model({ dead: 1, ok: 1 })))).toBe("Key saved · not checked");
    expect(stateText(decide(plugin({ saved: 1 })))).toBe("Key saved · not checked");
    expect(stateText(decide(plugin({ optional: ["B_KEY"], optional_n: 1 })))).toBe("Optional key not set");
    expect(stateText(decide(manager({ unlocked: true })))).toBe("Unlocked");
    expect(stateText(decide(model({ dead: 1 })))).toBe("Sign-in needed");
    const got = groups(services(reads([answer("kami", "managers", [{ id: "onepassword", name: "1Password", enabled: true, unlocked: false }])]), ["kami"]));
    expect(got.map((g) => g.id)).toEqual(["managers"]);
    expect(stateText(got[0].rows[0].verdict)).toBe("Locked");
  });

  it("says what is missing by name, and the bot that asks most speaks for a service", () => {
    expect(whyText(decide(plugin({ missing: ["A_KEY", "B_KEY"], missing_n: 2 })))).toBe("Not set yet: A_KEY, B_KEY");
    expect(worst([decide(app({ live: "connected" })), decide(app({ live: "failed" })), decide(app({ needs_auth: true }))]).state).toBe("error");
    expect(worst([decide(app({ config: "disabled" })), decide(app({ live: "connected" }))]).state).toBe("connected");
  });
});

const answer = (bot: string, source: ConnectionSource, rows: object[], why = ""): ConnectionsAnswer =>
  ({ bot, source, why, checked_at: 1000, rows }) as ConnectionsAnswer;
const { kind: _a, ...notion } = app({ live: "connected" }) as Extract<Fact, { kind: "app" }>;
const { kind: _m, ...router } = model({ ok: 1 }) as Extract<Fact, { kind: "model" }>;
const { kind: _g, ...discord } = messenger("failed") as Extract<Fact, { kind: "messenger" }>;
const none = { busy: false, at: 0, value: null };
const reads = (list: ConnectionsAnswer[], more: Partial<Reads> = {}): Reads => ({
  bots: Object.fromEntries(list.map((a) => [readKey(a.bot, a.source), { busy: false, answer: a, last: a }])),
  github: none,
  gitlab: none,
  ...more,
});

describe("the list", () => {
  const full = reads(
    [
      answer("kami", "messengers", [discord]),
      answer("kami", "apps", [notion, { ...notion, id: "old", config: "disabled" }]),
      answer("miko", "apps", [{ ...notion, live: "", live_why: "offline" }]),
      answer("kami", "models", [router]),
      answer("miko", "plugins", [], "offline"),
    ],
    {
      github: { busy: false, at: 1000, value: { installed: true, accounts: [{ host: "github.com", login: "octocat", active: true, state: "success", scopes: [] }] } },
      gitlab: { busy: false, at: 1000, value: { installed: false, signed_in: false } },
    },
  );
  const all = services(full, ["kami", "miko"]);

  it("puts what needs the person first, folds what is off, and shows no service twice", () => {
    const got = groups(all);
    expect(got.map((g) => g.id)).toEqual(["needs", "apps", "models", "code", "plugins", "off"]);
    expect(got[0].rows.map((s) => s.name)).toEqual(["Discord"]);
    const keys = got.flatMap((g) => g.rows.map((s) => s.key));
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys.length).toBe(all.length);
  });

  it("makes one row of a service two bots use, and picks one bot when asked", () => {
    const n = all.find((s) => s.id === "notion")!;
    expect(n.entries.map((e) => [e.bot, e.verdict.state])).toEqual([["kami", "connected"], ["miko", "unchecked"]]);
    expect(n.verdict.state).toBe("unchecked");
    expect(services(full, ["kami"]).find((s) => s.id === "notion")!.verdict.state).toBe("connected");
  });

  it("a source that fails takes its own rows only, and they keep their names as not checked", () => {
    const failed = answer("kami", "apps", [], "timeout");
    const kept: Reads = { ...full, bots: { ...full.bots, [readKey("kami", "apps")]: { busy: false, answer: failed, last: full.bots["kami/apps"].answer } } };
    const got = services(kept, ["kami"]);
    expect(got.find((s) => s.id === "notion")!.verdict).toMatchObject({ state: "unchecked", why: "cn.why.timeout" });
    expect(got.find((s) => s.name === "Discord")!.verdict.state).toBe("error");
    // nothing known yet: one line for the source
    expect(services(reads([failed]), ["kami"]).map((s) => [s.name, s.verdict.state])).toEqual([["Apps could not be read", "unchecked"]]);
  });

  it("leaves out gh and glab when they are not installed, and says when gh could not be read", () => {
    expect(all.some((s) => s.id === "gitlab")).toBe(false);
    expect(services(reads([], { github: { busy: false, at: 5, value: null } }), [])[0].verdict).toMatchObject({ state: "unchecked", why: "cn.why.failed" });
    expect(services(reads([], { github: { busy: false, at: 5, value: { installed: true, read: false, accounts: [] } } }), [])[0].verdict.state).toBe("unchecked");
    expect(services(reads([], { github: { busy: false, at: 5, value: { installed: true, read: true, accounts: [] } } }), [])[0].verdict.state).toBe("signin");
    expect(services(reads([]), [])).toEqual([]);
  });

  it("reads Claude Code and Codex as the account new sessions start with", () => {
    const st = (logged_in: boolean) => ({ logged_in, email: null, plan: null, method: null });
    const group = (cli: "claude" | "codex", active: string | null) => ({ cli, installed: true, active, accounts: [] });
    const status = { "claude:default": st(true), "codex:default": st(false), "codex:work": st(true) };
    expect(activeLogin("claude", [group("claude", "default")], status)).toEqual(st(true));
    expect(activeLogin("codex", [group("codex", "work")], status)).toEqual(st(true));
    expect(activeLogin("codex", [group("codex", "default")], status)).toEqual(st(false));
    expect(activeLogin("codex", [group("codex", null)], status)).toBeUndefined();
    expect(activeLogin("codex", null, status)).toBeUndefined();
  });

  it("finds by name, bot, account and state", () => {
    const name = (b: string) => ({ kami: "Kami", miko: "Miko" })[b] ?? b;
    const hits = (q: string) => all.filter((s) => found(s, q, name)).map((s) => s.name);
    expect(hits("octo")).toEqual(["GitHub"]);
    expect(hits("miko notion")).toEqual(["Notion"]);
    expect(hits("error")).toEqual(["Discord"]);
    expect(hits("nothing")).toEqual([]);
  });

  it("draws rows, the empty, loading and no-match lines, and one service", () => {
    const draw = (rows: typeof all, q = "", busy = false) =>
      renderToStaticMarkup(<ServiceList all={rows} q={q} busy={busy} botName={(b) => b} onOpen={() => {}} />);
    expect(draw(all).match(/data-testid="cn-row"/g)).toHaveLength(all.length);
    expect(draw(all)).toContain("Messenger · kami"); // outside its group a row says what it is
    expect(draw(all)).not.toContain("App · kami, miko");
    expect(draw(all)).toContain("OpenRouter");
    expect(draw(all)).toMatch(/<time dateTime="1970-01-01T00:16:40.000Z"[^>]*><span aria-hidden="true">[^<]+ ago<\/span><span class="vh">Checked [A-Z]/);
    expect(draw([], "", true)).toContain("cn-loading");
    expect(draw([])).toContain("No connected services.");
    expect(draw(all, "zzz")).toContain("cn-no-match");
    expect(draw(all, "", true)).not.toContain("cn-loading"); // what was read stays while it reads again
    const one = renderToStaticMarkup(
      <ServiceView s={all.find((s) => s.id === "notion")!} botName={(b) => b} link={null} busy={false} onAgain={() => {}} onBack={() => {}} />,
    );
    expect(one).toContain("The bot is connected to it now.");
    expect(one).toContain("The bot is off.");
    expect(one).toContain("Checked ");
    const weather = answer("kami", "plugins", [{ id: "weather", enabled: true, saved: 1, missing: [], missing_n: 0, optional: ["B_KEY"], optional_n: 1 }]);
    const [plug] = services(reads([weather]), ["kami"]);
    expect(groups([plug]).map((g) => g.id)).toEqual(["plugins"]);
    expect(renderToStaticMarkup(<ServiceView s={plug} botName={(b) => b} link={null} busy={false} onAgain={() => {}} onBack={() => {}} />)).toContain("Optional key not set · B_KEY");
  });
});
