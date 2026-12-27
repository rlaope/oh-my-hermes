import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Account, AccountGroup, UsageWindow } from "../../lib/protocol";
import type { LoginStatus } from "./native";

const NOW = 1_800_000_000;
const shown: { tag: string }[] = [];
let notify = true;
let groups: AccountGroup[] = [];
const disk = new Map<string, string>();
const switched: string[] = [];
const notes: string[] = [];
let onSwitch = (_cli: string, _id: string) => {};
let sessions: { agent: string; status: string; account?: string; model?: string }[] = [];

vi.mock("../../state/store", () => ({
  getStore: () => ({
    actions: {
      accounts: async () => ({ groups }),
      setActiveAccount: async (cli: string, id: string, auto?: boolean) => {
        expect(auto).toBe(true); // so the bridge can refuse a second one, and tell the other pages
        switched.push(`${cli}:${id}`);
        onSwitch(cli, id);
      },
      systemNote: (text: string) => void notes.push(text),
    },
  }),
  notifyEnabled: () => notify,
  useStore: () => ({ conn: "open" }),
}));
vi.mock("../../lib/notify", () => ({ showNote: async (n: { tag: string }) => void shown.push(n) }));
vi.mock("./native", () => ({ accountHost: () => ({ clis: async () => ({ codex: true }), status: () => askStatus(), version: async () => null }) }));
vi.mock("../../sessions/sessions", () => ({ getSessions: () => ({ getState: () => ({ list: sessions }) }) }));

let askStatus: () => Promise<LoginStatus | null> = async () => null;
const acc = (id: string): Account => ({
  id,
  label: "",
  email: "",
  state: "ready",
  usage: { id: "codex", state: "ok", source_mtime: NOW, windows: [{ label: "5 hours", used_percent: 20, resets_at: NOW + 1800 }] },
});
const setAccounts = (n: number) => {
  groups = [{ cli: "codex", installed: true, active: "none", accounts: Array.from({ length: n }, (_, i) => acc(`id${i}`)) }];
};

beforeEach(() => {
  shown.length = 0;
  switched.length = 0;
  notes.length = 0;
  sessions = [];
  notify = true;
  askStatus = async () => null;
  onSwitch = () => {};
  disk.clear();
  // The notification assertions below check English text, including after module reloads.
  disk.set("omher.lang", "en");
  vi.useFakeTimers();
  vi.setSystemTime(NOW * 1000);
  vi.stubGlobal("localStorage", { getItem: (k: string) => disk.get(k) ?? null, setItem: (k: string, v: string) => void disk.set(k, v) });
});

describe("the CLI's word about a login", () => {
  it("is absent while the CLI is still asked, and null once it gave none or nobody asks that CLI", async () => {
    vi.resetModules();
    const { accountGroups, accountStatuses, reloadAccounts } = await import("./useAccounts");
    setAccounts(1);
    groups = [...groups, { cli: "grok", installed: true, active: "default", accounts: [acc("default")] }];
    let answer = (_: LoginStatus | null) => {};
    askStatus = () => new Promise((r) => (answer = r));
    const done = reloadAccounts();
    await vi.waitFor(() => expect(accountGroups()).not.toBeNull());
    expect(accountStatuses()).toEqual({});
    answer(null);
    await done;
    expect(accountStatuses()).toEqual({ "codex:id0": null, "grok:default": null });
    askStatus = async () => Promise.reject(new Error("no answer"));
    await reloadAccounts();
    expect(accountStatuses()["codex:id0"]).toBeNull();
  });

  const login = (logged_in: boolean): LoginStatus => ({ logged_in, email: null, plan: null, method: null });

  it("is asked again after a read that was running when the person signed in", async () => {
    vi.resetModules();
    const { accountStatuses, reloadAccounts } = await import("./useAccounts");
    setAccounts(1);
    const answers: ((s: LoginStatus) => void)[] = [];
    askStatus = () => new Promise((r) => answers.push(r));
    void reloadAccounts();
    await vi.waitFor(() => expect(answers).toHaveLength(1)); // the CLI was asked, then the sign-in ends
    const after = reloadAccounts();
    expect(reloadAccounts()).toBe(after); // asks that wait share one read
    answers[0](login(false));
    await vi.waitFor(() => expect(answers).toHaveLength(2));
    answers[1](login(true));
    await after;
    expect(accountStatuses()["codex:id0"]?.logged_in).toBe(true);
    expect(answers).toHaveLength(2);
  });

  it("can be asked alone: the latest ask wins, and no account is switched", async () => {
    vi.resetModules();
    const { accountStatuses, reloadAccounts, reloadLogins } = await import("./useAccounts");
    await reloadLogins(); // nothing read yet: nothing to ask
    setAccounts(2);
    await reloadAccounts();
    groups[0].active = "id0";
    groups[0].accounts[0].usage!.windows[0].used_percent = 99;
    const answers: ((s: LoginStatus) => void)[] = [];
    askStatus = () => new Promise((r) => answers.push(r));
    const all = reloadAccounts(true);
    await vi.waitFor(() => expect(answers).toHaveLength(2));
    const alone = reloadLogins();
    expect(answers).toHaveLength(4);
    answers.slice(2).forEach((a) => a(login(true)));
    await alone;
    answers.slice(0, 2).forEach((a) => a(login(false)));
    await all;
    expect(accountStatuses()["codex:id0"]?.logged_in).toBe(true);
    expect(switched).toEqual([]);
  });

  it("asked ten times at once, runs once and then once more", async () => {
    vi.resetModules();
    const { reloadAccounts, reloadLogins } = await import("./useAccounts");
    setAccounts(3);
    await reloadAccounts();
    const answers: ((s: LoginStatus) => void)[] = [];
    askStatus = () => new Promise((r) => answers.push(r));
    const asks = Array.from({ length: 10 }, () => reloadLogins());
    expect(answers).toHaveLength(3); // one run asks each of the three accounts
    answers.splice(0).forEach((a) => a(login(false)));
    await vi.waitFor(() => expect(answers).toHaveLength(3));
    answers.splice(0).forEach((a) => a(login(true)));
    await Promise.all(asks);
    expect(answers).toHaveLength(0);
  });
});

describe("lapse notice across reloads", () => {
  it("tells each of 101 live pairs once, not again on the next reload", async () => {
    const { reloadAccounts } = await import("./useAccounts");
    setAccounts(101);
    await reloadAccounts();
    expect(shown).toHaveLength(101);
    await reloadAccounts();
    expect(shown).toHaveLength(101);
  });

  it("records nothing while Notify me is off, so turning it on before the reset still tells once", async () => {
    const { reloadAccounts } = await import("./useAccounts");
    setAccounts(1);
    notify = false;
    await reloadAccounts();
    expect(shown).toHaveLength(0);
    notify = true;
    await reloadAccounts();
    expect(shown).toHaveLength(1);
    await reloadAccounts();
    expect(shown).toHaveLength(1);
  });
});

// The in-use account and two others, each with one fresh reading (a window that resets in 3 hours, so no lapse notice).
const used = (id: string, pct: number, windows: UsageWindow[] = []): Account => ({
  id,
  label: id,
  email: "",
  state: "ready",
  usage: { id: "codex", state: "ok", source_mtime: NOW, windows: [{ label: "5 hours", used_percent: pct, resets_at: NOW + 3 * 3600 }, ...windows] },
});
const setGroup = (cli: AccountGroup["cli"], active: string, accounts: Account[]) => {
  groups = [{ cli, installed: true, active, accounts: accounts.map((a) => (a.id === active ? { ...a, state: "active" } : a)) }];
};

describe("auto-switch at the threshold", () => {
  it("Codex: one automatic switch at most every 300 seconds, by the clock", async () => {
    const { reloadAccounts } = await import("./useAccounts");
    setGroup("codex", "a", [used("a", 95), used("b", 10), used("c", 10)]);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b"]);
    expect(notes).toHaveLength(1);
    expect(notes[0]).toMatch(/^Switched Codex to b for new sessions \(a at 95%, resets .+\)$/);
    // b fills up at once: held for 300 s after the last switch
    setGroup("codex", "b", [used("a", 10), used("b", 95), used("c", 10)]);
    vi.setSystemTime((NOW + 299) * 1000);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b"]);
    vi.setSystemTime((NOW + 300) * 1000);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b", "codex:a"]);
  });

  // the account in use is at its limit; b resets first but is itself nearly full, so the next check would go on to c
  const limitedFirst = (active: string) => {
    const at = (id: string, pct: number, hours: number): Account => {
      const a = used(id, pct);
      a.usage!.windows[0].resets_at = NOW + hours * 3600;
      return a;
    };
    setGroup("claude", active, [at("a", 100, 3), at("b", 95, 1), at("c", 10, 4)]);
    groups[0].accounts[0].state = "limited"; // the bridge's word, in use or not
  };

  it.each(["while the read still runs", "after it"])("Claude Code: a limited account moves once, though the switch itself has the accounts read again (%s)", async (when) => {
    vi.resetModules();
    const { accountGroups, reloadAccounts } = await import("./useAccounts");
    disk.set("omher.resetfirst", JSON.stringify({ claude: true }));
    limitedFirst("a");
    let again: Promise<void> | undefined;
    onSwitch = (_, id) => {
      limitedFirst(id);
      if (when !== "after it") again = reloadAccounts(true);
    };
    await reloadAccounts();
    if (when === "after it") again = reloadAccounts(true);
    await again;
    expect(switched).toEqual(["claude:b"]);
    expect(notes).toHaveLength(1);
    expect(accountGroups()?.[0].active).toBe("b"); // and it was read
    // the next check of its own is free to move on, as before
    await reloadAccounts();
    expect(switched).toEqual(["claude:b", "claude:c"]);
  });

  it("Claude Code: another ask that waits behind a switch does not switch again either, and a refused switch leaves no trace", async () => {
    vi.resetModules();
    const { reloadAccounts } = await import("./useAccounts");
    disk.set("omher.resetfirst", JSON.stringify({ claude: true }));
    limitedFirst("a");
    onSwitch = () => {
      throw new Error("refused");
    };
    await reloadAccounts();
    expect(notes).toHaveLength(0);
    let again: Promise<void> | undefined;
    onSwitch = (_, id) => {
      limitedFirst(id);
      again = reloadAccounts(); // a sign-in that ends just now
    };
    await reloadAccounts();
    await again;
    expect(switched).toEqual(["claude:b", "claude:b"]);
    expect(notes).toHaveLength(1);
  });

  it("no account with room: said once per episode, not on every poll nor when the fullest window changes, and again for the next episode", async () => {
    const { reloadAccounts } = await import("./useAccounts");
    setGroup("claude", "a", [used("a", 93), used("b", 88)]);
    await reloadAccounts();
    await reloadAccounts();
    expect(switched).toEqual([]);
    expect(notes).toHaveLength(1);
    expect(notes[0]).toMatch(/^Claude Code: no other account has room, so new sessions stay on a \(at 93%, resets .+\)$/);
    // the weekly window passes the 5-hour one as the fullest: the same episode, nothing more said
    setGroup("claude", "a", [used("a", 93, [{ label: "Weekly", used_percent: 96, resets_at: NOW + 90 * 3600 }]), used("b", 88)]);
    await reloadAccounts();
    expect(notes).toHaveLength(1);
    // the window resets (nothing to move), then fills again: a new episode, told again
    setGroup("claude", "a", [used("a", 5), used("b", 88)]);
    await reloadAccounts();
    const next = used("a", 94);
    next.usage!.windows[0].resets_at = NOW + 8 * 3600;
    setGroup("claude", "a", [next, used("b", 88)]);
    await reloadAccounts();
    expect(notes).toHaveLength(2);
  });

  it("Codex: the 300-second hold outlives a reload (saved on this computer), and a saved time in the future holds nothing", async () => {
    vi.resetModules();
    let { reloadAccounts } = await import("./useAccounts");
    setGroup("codex", "a", [used("a", 95), used("b", 10), used("c", 10)]);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b"]);
    // a reload of the app: module memory is gone, the store is kept
    vi.resetModules();
    ({ reloadAccounts } = await import("./useAccounts"));
    setGroup("codex", "b", [used("a", 10), used("b", 95), used("c", 10)]);
    vi.setSystemTime((NOW + 100) * 1000);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b"]);
    vi.setSystemTime((NOW + 300) * 1000);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b", "codex:a"]);
    // a clock set back: the saved time is ahead of now and is ignored
    disk.set("omher.lastswitch", JSON.stringify({ codex: NOW + 9999 }));
    vi.resetModules();
    ({ reloadAccounts } = await import("./useAccounts"));
    setGroup("codex", "a", [used("a", 95), used("b", 10), used("c", 10)]);
    await reloadAccounts();
    expect(switched).toEqual(["codex:b", "codex:a", "codex:b"]);
  });

  it("Claude Code: a full Opus week moves new sessions only while an Opus session runs on that account", async () => {
    const { reloadAccounts } = await import("./useAccounts");
    const opus: UsageWindow = { label: "Weekly (Opus)", used_percent: 100, resets_at: NOW + 40 * 3600, model: "opus" };
    setGroup("claude", "default", [used("default", 30, [opus]), used("work", 10)]);
    sessions = [{ agent: "claude", status: "running", account: "work", model: "claude-opus-4-5" }];
    await reloadAccounts();
    expect(switched).toEqual([]);
    sessions = [{ agent: "claude", status: "running", model: "claude-opus-4-5" }];
    await reloadAccounts();
    expect(switched).toEqual(["claude:work"]);
  });
});
