import { describe, expect, it, vi } from "vitest";
import type { ComponentUpdate } from "../lib/protocol";
import { componentReleaseUrl, createComponentUpdates } from "./componentUpdates";

const DAY = 24 * 60 * 60 * 1000;
const omh: ComponentUpdate = { installed: "5.0.1", available: "5.0.2", source: "npm", status: "available" };
const inspected: ComponentUpdate = { ...omh, available: null, status: "unchecked" };
const hermes: ComponentUpdate = { installed: "1.0.3", available: "1.0.4", source: "source", status: "available" };
function memory() {
  const values = new Map<string, string>();
  return {
    getItem: (k: string) => values.get(k) ?? null,
    setItem: (k: string, v: string) => { values.set(k, v); },
    removeItem: (k: string) => { values.delete(k); },
    clear: () => values.clear(),
    get length() { return values.size; },
    key: (n: number) => [...values.keys()][n] ?? null,
  } satisfies Storage;
}

describe("installation update notices", () => {
  it("leaves a fresh chat alone and restores only an opted-in or cached component", async () => {
    const store = memory();
    const request = vi.fn().mockResolvedValue(inspected);
    const fresh = createComponentUpdates(request, store);
    await fresh.inspect("omh", "sidebar");
    await fresh.inspect("hermes", "sidebar");
    await fresh.tick("omh");
    expect(request).not.toHaveBeenCalled();
    store.setItem("omher.components.v1.omh", JSON.stringify({ background: true }));
    const optedIn = createComponentUpdates(request, store);
    request.mockResolvedValueOnce(inspected).mockResolvedValueOnce(omh);
    await optedIn.inspect("omh", "sidebar");
    await optedIn.inspect("hermes", "sidebar");
    expect(request.mock.calls).toEqual([
      [{ component: "omh", mode: "inspect" }],
      [{ component: "omh", mode: "background" }],
    ]);
    expect(optedIn.get().omh.visible).toBe(true);
  });

  it("inspects on opening Settings and reuses the last check only for the matching installation", async () => {
    const store = memory();
    const request = vi.fn().mockResolvedValue(inspected);
    const ctl = createComponentUpdates(request, store, () => 100);
    await ctl.inspect("omh");
    expect(request.mock.calls).toEqual([[{ component: "omh", mode: "inspect" }]]);
    request.mockResolvedValueOnce(omh);
    await ctl.check("omh");
    expect(ctl.get().omh).toMatchObject({ checkedAt: 100, visible: true, stale: false });
    const next = createComponentUpdates(request, store, () => 500);
    expect(next.get().omh.visible).toBe(false);
    await next.inspect("omh", "sidebar");
    expect(next.get().omh).toMatchObject({ checkedAt: 100, visible: true, stale: false });
    request.mockResolvedValueOnce({ ...inspected, installed: "5.0.2" });
    await next.inspect("omh");
    expect(next.get().omh).toMatchObject({ checkedAt: 100, installed: "5.0.2", visible: false, stale: true });
  });

  it("dismisses only one version, including across relaunches", async () => {
    const store = memory();
    const request = vi.fn().mockResolvedValueOnce(omh).mockResolvedValueOnce(hermes);
    const ctl = createComponentUpdates(request, store);
    await Promise.all([ctl.check("omh"), ctl.check("hermes")]);
    expect(Object.values(ctl.get()).filter((r) => r.visible)).toHaveLength(2);
    ctl.dismiss("omh");
    expect(ctl.get().omh.visible).toBe(false);
    expect(ctl.get().hermes.visible).toBe(true);
    const next = createComponentUpdates(request, store);
    request.mockResolvedValueOnce(omh).mockResolvedValueOnce({ ...omh, available: "5.1.0" });
    await next.check("omh");
    expect(next.get().omh.visible).toBe(false);
    await next.check("omh");
    expect(next.get().omh.visible).toBe(true);
  });

  it("retains a stale success through a failure or unsupported source and clears it on removal", async () => {
    const request = vi.fn().mockResolvedValueOnce(omh).mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(hermes).mockResolvedValueOnce({ ...inspected, status: "unsupported", source: "unknown" })
      .mockResolvedValueOnce({ ...inspected, installed: null, status: "missing" });
    const ctl = createComponentUpdates(request, null, () => 500);
    await ctl.check("omh");
    await ctl.check("omh");
    expect(ctl.get().omh).toMatchObject({ status: "failed", stale: true, checkedAt: 500, available: "5.0.2", visible: false });
    await ctl.check("hermes");
    expect(ctl.get().hermes.visible).toBe(true);
    await ctl.check("omh");
    expect(ctl.get().omh).toMatchObject({ status: "unsupported", stale: true, visible: false });
    await ctl.check("omh");
    expect(ctl.get().omh).toMatchObject({ status: "missing", installed: null, checkedAt: null, available: null, visible: false });
  });

  it("checks at most daily in the background after opt-in, while manual checks bypass the cache", async () => {
    let now = DAY;
    const request = vi.fn().mockResolvedValue(omh);
    const ctl = createComponentUpdates(request, null, () => now);
    await ctl.tick("omh");
    expect(request).not.toHaveBeenCalled();
    await ctl.background("omh", true);
    await ctl.tick("omh");
    expect(request.mock.calls).toEqual([[{ component: "omh", mode: "background" }]]);
    now += DAY;
    await Promise.all([ctl.tick("omh"), ctl.tick("omh")]);
    await ctl.check("omh");
    expect(request).toHaveBeenCalledTimes(3);
    expect(request).toHaveBeenLastCalledWith({ component: "omh", mode: "manual" });
    await ctl.background("omh", false);
    now += DAY;
    await ctl.tick("omh");
    expect(ctl.get().omh).toMatchObject({ stale: true, visible: false });
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("ignores a late answer after opting out and never counts a disabled or current component", async () => {
    let resolve!: (value: ComponentUpdate) => void;
    const request = vi.fn().mockReturnValueOnce(new Promise<ComponentUpdate>((r) => { resolve = r; }))
      .mockResolvedValueOnce({ ...inspected, status: "disabled" })
      .mockResolvedValueOnce({ ...hermes, status: "current", installed: hermes.available });
    const ctl = createComponentUpdates(request, null);
    const pending = ctl.background("omh", true);
    await ctl.background("omh", false);
    resolve(omh);
    await pending;
    expect(ctl.get().omh).toMatchObject({ visible: false, checking: false, background: false, checkedAt: null });
    await ctl.inspect("omh");
    await ctl.check("hermes");
    expect(Object.values(ctl.get()).some((row) => row.visible)).toBe(false);
    expect(ctl.get().hermes.checkedAt).toEqual(expect.any(Number));
  });

  it("builds release notes from the respective repository and an encoded stable version", () => {
    expect(componentReleaseUrl("omh", "5.0.2")).toBe("https://github.com/rlaope/oh-my-hermes/releases/tag/v5.0.2");
    expect(componentReleaseUrl("hermes", "1.0.4")).toBe("https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.4");
  });
});
