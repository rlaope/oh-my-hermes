import { describe, expect, it } from "vitest";
import { clipboardImages, type ClipboardRead } from "./clipboardImages";

const item = (parts: Record<string, Uint8Array<ArrayBuffer>>) => ({
  types: Object.keys(parts),
  getType: async (type: string) => new Blob([parts[type]], { type }),
});
const holding = (...items: ReturnType<typeof item>[]): ClipboardRead => Promise.resolve(items);

describe("the terminal keys paste a clipboard image", () => {
  it("reads every item that holds an image into a file named for its type, and skips the rest", async () => {
    const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    const svg = new TextEncoder().encode("<svg/>");
    const got = await clipboardImages(
      holding(item({ "text/plain": new TextEncoder().encode("hello") }), item({ "text/html": new Uint8Array([1]), "image/png": png }), item({ "image/svg+xml": svg })),
    );
    expect(got.kind).toBe("files");
    if (got.kind !== "files") return;
    expect(got.files.map((f) => f.name)).toEqual(["clipboard-1.png", "clipboard-2.svgxml"]);
    expect(await got.files[0].read()).toEqual(png);
    expect(await got.files[1].read()).toEqual(svg);
  });

  it("tells an empty clipboard from a browser that has no clipboard read or refuses it", async () => {
    expect(await clipboardImages(holding(item({ "text/plain": new Uint8Array([104]) })))).toEqual({ kind: "empty" });
    expect(await clipboardImages(holding())).toEqual({ kind: "empty" });
    expect(await clipboardImages(undefined)).toEqual({ kind: "unavailable" });
    const refused: ClipboardRead = Promise.reject(new DOMException("Read permission denied.", "NotAllowedError"));
    expect(await clipboardImages(refused)).toEqual({ kind: "unavailable" });
  });
});
