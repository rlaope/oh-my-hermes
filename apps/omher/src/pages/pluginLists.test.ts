import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PluginRow } from "../lib/protocol";
import { CHANGE_WINDOW_MS, createPluginLists } from "./pluginLists";

const row = (name: string): PluginRow =>
  ({
    name, key: name, title: "", version: "1", source: "user", enabled: true, tier: "community", category: "tools",
    catalog_name: name, tools: 1, hooks: 0, update_available: false, needs_env: [],
  }) as unknown as PluginRow;

/** A fake `plugins.list`: every call waits until the test answers or fails it. */
function fakeRead() {
  const calls: { bot: string; ok: (rows: PluginRow[]) => void; fail: (e: unknown) => void }[] = [];
  const read = (bot: string) => new Promise<PluginRow[]>((ok, fail) => calls.push({ bot, ok, fail }));
  return { calls, read };
}
const flush = () => new Promise<void>((r) => setTimeout(r, 0));

describe("plugin lists", () => {
  it("shows the last known list at once on a revisit and refreshes it behind", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read, () => 1000);
    lists.show("kami");
    expect(lists.get("kami")).toMatchObject({ rows: null, since: 1000 });
    f.calls[0].ok([row("a")]);
    await flush();
    expect(lists.get("kami")).toMatchObject({ rows: [row("a")], since: null, failed: false });
    // open again: the known rows stay while one read refreshes them
    lists.show("kami");
    expect(f.calls).toHaveLength(2);
    expect(lists.get("kami").rows).toEqual([row("a")]);
    expect(lists.get("kami").since).toBe(1000);
    f.calls[1].ok([row("a"), row("b")]);
    await flush();
    expect(lists.get("kami").rows?.map((r) => r.name)).toEqual(["a", "b"]);
  });

  it("a bot with no known list has none, and showing it while its read runs starts no second read", () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    expect(lists.get("friren")).toEqual({ rows: null, failed: false, error: null, since: null });
    lists.show("friren");
    lists.show("friren");
    expect(f.calls).toHaveLength(1);
  });

  it("a late answer for one bot lands on that bot only", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    lists.show("kami");
    lists.show("friren"); // the person switched bots before kami answered
    f.calls[1].ok([row("f")]);
    await flush();
    f.calls[0].ok([row("k")]); // kami's answer comes late
    await flush();
    expect(lists.get("friren").rows).toEqual([row("f")]);
    expect(lists.get("kami").rows).toEqual([row("k")]);
  });

  it("a failure keeps the last known list and says it failed; the next answer clears it", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    lists.show("kami");
    f.calls[0].ok([row("a")]);
    await flush();
    lists.reread("kami");
    const err = { code: "bot_offline", message: "kami is offline" };
    f.calls[1].fail(err);
    await flush();
    expect(lists.get("kami")).toMatchObject({ rows: [row("a")], failed: true, error: err, since: null });
    lists.reread("kami");
    f.calls[2].ok([]);
    await flush();
    expect(lists.get("kami")).toMatchObject({ rows: [], failed: false, error: null });
  });

  it("a first read that fails leaves no list, not an empty one", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    lists.show("kami");
    f.calls[0].fail({ code: "disconnected" });
    await flush();
    expect(lists.get("kami")).toMatchObject({ rows: null, failed: true });
  });

  describe("change events", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("one bridge-side install (plugin.added then plugins.update) is one read", async () => {
      const f = fakeRead();
      const lists = createPluginLists(f.read);
      lists.changed("kami");
      lists.changed("kami");
      expect(f.calls).toHaveLength(0);
      await vi.advanceTimersByTimeAsync(CHANGE_WINDOW_MS);
      expect(f.calls.map((c) => c.bot)).toEqual(["kami"]);
    });

    it("changes while a read runs queue one more read after it, never a second one at once", async () => {
      const f = fakeRead();
      const lists = createPluginLists(f.read);
      lists.show("kami");
      lists.reread("kami");
      lists.reread("kami");
      lists.changed("kami");
      await vi.advanceTimersByTimeAsync(CHANGE_WINDOW_MS);
      expect(f.calls).toHaveLength(1);
      f.calls[0].ok([row("old")]);
      await vi.advanceTimersByTimeAsync(0);
      expect(f.calls).toHaveLength(2);
      expect(lists.get("kami").since).not.toBeNull();
      f.calls[1].ok([row("new")]);
      await vi.advanceTimersByTimeAsync(0);
      expect(f.calls).toHaveLength(2);
      expect(lists.get("kami").rows).toEqual([row("new")]);
    });

    it("a bot no longer shown gets no read from a change still waiting, nor from one queued", async () => {
      const f = fakeRead();
      const lists = createPluginLists(f.read);
      lists.changed("kami");
      lists.cancel("kami"); // the person switched bots or left the page inside the window
      await vi.advanceTimersByTimeAsync(CHANGE_WINDOW_MS * 2);
      expect(f.calls).toHaveLength(0);
      lists.show("friren");
      lists.reread("friren"); // queued behind the running read
      lists.cancel("friren");
      f.calls[0].ok([row("f")]);
      await vi.advanceTimersByTimeAsync(0);
      expect(f.calls).toHaveLength(1);
      expect(lists.get("friren").rows).toEqual([row("f")]); // the running read still lands
      // a change after cancel is read as usual
      lists.changed("friren");
      await vi.advanceTimersByTimeAsync(CHANGE_WINDOW_MS);
      expect(f.calls).toHaveLength(2);
    });

    it("the queued read runs after a failure too", async () => {
      const f = fakeRead();
      const lists = createPluginLists(f.read);
      lists.show("kami");
      lists.reread("kami");
      f.calls[0].fail({ code: "timeout" });
      await vi.advanceTimersByTimeAsync(0);
      expect(f.calls).toHaveLength(2);
    });
  });

  it("retry (the bot online, the bridge back) reads only after a failure, once, and not while a read runs", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    lists.show("kami");
    lists.retry("kami"); // running: nothing more
    expect(f.calls).toHaveLength(1);
    f.calls[0].ok([row("a")]);
    await flush();
    lists.retry("kami"); // last read worked: nothing to retry
    expect(f.calls).toHaveLength(1);
    lists.reread("kami");
    f.calls[1].fail({ code: "bot_offline" });
    await flush();
    lists.retry("kami");
    lists.retry("kami"); // a second status event while that retry runs adds nothing
    expect(f.calls).toHaveLength(3);
    f.calls[2].fail({ code: "bot_offline" });
    await flush();
    // a failed retry waits for the next event: nothing reads by itself
    await flush();
    expect(f.calls).toHaveLength(3);
    expect(lists.get("kami")).toMatchObject({ rows: [row("a")], failed: true });
  });

  it("forgets a bot no longer listed, but not while its read runs (no second read beside it)", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    lists.show("kami");
    f.calls[0].ok([row("old")]);
    await flush();
    lists.show("friren");
    lists.keepOnly(new Set(["default"]));
    expect(lists.get("kami").rows).toBeNull(); // added again later: no old rows
    expect(lists.get("friren").since).not.toBeNull();
    lists.show("friren");
    expect(f.calls).toHaveLength(2);
    f.calls[1].ok([row("f")]);
    await flush();
    lists.keepOnly(new Set(["default"]));
    expect(lists.get("friren").rows).toBeNull();
  });

  it("tells subscribers about each change, and stops after unsubscribe", async () => {
    const f = fakeRead();
    const lists = createPluginLists(f.read);
    const seen = vi.fn();
    const off = lists.subscribe(seen);
    lists.show("kami");
    expect(seen).toHaveBeenCalledTimes(1);
    off();
    f.calls[0].ok([]);
    await flush();
    expect(seen).toHaveBeenCalledTimes(1);
  });
});
