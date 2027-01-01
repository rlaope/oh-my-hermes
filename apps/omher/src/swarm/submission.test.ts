import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("Swarm outbox", () => {
  it("resumes a lost start across reloads with no raw content and forgets acknowledged keys", async () => {
    const saved = new Map<string, string>();
    vi.stubGlobal("localStorage", {getItem: (k: string) => saved.get(k) ?? null, setItem: (k: string, v: string) => saved.set(k, v)});
    const team = ["lead", "ssh:reviewer"];
    const hosts = new Map([["ssh:reviewer", "workstation"]]);
    const goal = "sensitive goal";
    const first = await (await import("./submission")).startKey(goal, team, hosts);
    expect(JSON.stringify([...saved])).not.toMatch(/sensitive|reviewer|workstation/);
    vi.resetModules();
    const {startKey, clearStart} = await import("./submission");
    expect(await startKey(goal, team, hosts)).toBe(first);
    clearStart(first);
    const second = await startKey(goal, team, hosts);
    expect(second).not.toBe(first);
    clearStart(first);
    expect(await startKey(goal, team, hosts)).toBe(second);
    expect(await startKey(goal, team, new Map())).not.toBe(second);
    clearStart();
    expect(JSON.stringify([...saved])).not.toContain(second);
  });
});
