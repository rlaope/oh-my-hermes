import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetMedia, loadedMedia, loadMedia, showMedia } from "./Media";
import type { MediaFile } from "../../lib/protocol";

const png = (path: string): MediaFile => ({ path, name: path.split("/").pop()!, mime: "image/png", size: 1, data_base64: "AA==" });

afterEach(() => forgetMedia());

describe("a file the bot sent is read once", () => {
  it("a tile that mounts again gets the picture without asking the bridge", async () => {
    const read = vi.fn(async (_b: string, p: string) => png(p));
    const first = await loadMedia(read, "kami", "/w/a.png", false);
    const again = await loadMedia(read, "kami", "/w/a.png", false);
    expect(read).toHaveBeenCalledTimes(1);
    expect(again.url).toBe(first.url);
    expect(loadedMedia("kami", "/w/a.png", false)?.url).toBe(first.url);
    // the bytes are not kept twice: the blob holds them
    expect(first.file.data_base64).toBeUndefined();
  });

  it("two tiles of the same file at once share one read", async () => {
    const read = vi.fn(async (_b: string, p: string) => png(p));
    const [a, b] = await Promise.all([loadMedia(read, "kami", "/w/a.png", false), loadMedia(read, "kami", "/w/a.png", false)]);
    expect(read).toHaveBeenCalledTimes(1);
    expect(a.url).toBe(b.url);
  });

  it("another bot, or name-and-size only, is its own read", async () => {
    const read = vi.fn(async (_b: string, p: string) => png(p));
    await loadMedia(read, "kami", "/w/a.png", false);
    await loadMedia(read, "frieren", "/w/a.png", false);
    await loadMedia(read, "kami", "/w/a.png", true);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("a failed read is not kept: Retry asks again", async () => {
    let fail = true;
    const read = vi.fn(async (_b: string, p: string) => {
      if (fail) throw new Error("unavailable");
      return png(p);
    });
    await expect(loadMedia(read, "kami", "/w/a.png", false)).rejects.toThrow("unavailable");
    expect(loadedMedia("kami", "/w/a.png", false)).toBeUndefined();
    fail = false;
    await loadMedia(read, "kami", "/w/a.png", false);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("past 48 files the oldest goes, but never one still on screen", async () => {
    const revoke = vi.spyOn(URL, "revokeObjectURL");
    const read = vi.fn(async (_b: string, p: string) => png(p));
    showMedia("kami", "/w/0.png", false, true); // the first tile is still showing
    for (let i = 0; i < 50; i++) await loadMedia(read, "kami", `/w/${i}.png`, false);
    expect(loadedMedia("kami", "/w/0.png", false)).toBeDefined();
    expect(loadedMedia("kami", "/w/1.png", false)).toBeUndefined();
    expect(revoke).toHaveBeenCalled();
    showMedia("kami", "/w/0.png", false, false); // it scrolls away: kept while there is room
    expect(loadedMedia("kami", "/w/0.png", false)).toBeDefined();
    await loadMedia(read, "kami", "/w/50.png", false); // the next file read: now the oldest one goes
    expect(loadedMedia("kami", "/w/0.png", false)).toBeUndefined();
    expect(loadedMedia("kami", "/w/3.png", false)).toBeDefined();
    revoke.mockRestore();
  });
});
