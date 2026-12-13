import { Terminal } from "@xterm/xterm";
import { describe, expect, it, vi } from "vitest";
import { isTermMediaPath, termMediaKind, unpackTermMedia } from "../../lib/termMedia";
import { attachMediaOverlay, isGifBase64, parseInlineGif, parseOmherMedia } from "./media-overlay";

describe("termMedia helpers", () => {
  it("recognizes passive image, GIF, and video paths and rejects scripts/SVG", () => {
    expect(termMediaKind("/tmp/hero.png")).toBe("image");
    expect(termMediaKind("out/photo.JPEG")).toBe("image");
    expect(termMediaKind("./anim.gif")).toBe("gif");
    expect(termMediaKind("~/videos/demo.mp4")).toBe("video");
    expect(termMediaKind("clip.mov")).toBe("video");
    expect(termMediaKind("clip.webm")).toBe("video");
    for (const bad of ["icon.svg", "page.html", "run.sh", ".png", "README", "notes.txt"]) {
      expect(isTermMediaPath(bad), bad).toBe(false);
    }
  });

  it("unpacks framed binary term_media_read payloads", () => {
    const meta = new TextEncoder().encode(JSON.stringify({ name: "a.png", kind: "image", mime: "image/png", size: 4, mtime_ms: 123 }));
    const body = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    const buf = new ArrayBuffer(4 + meta.byteLength + body.byteLength);
    const dv = new DataView(buf);
    dv.setUint32(0, meta.byteLength, false);
    new Uint8Array(buf, 4, meta.byteLength).set(meta);
    new Uint8Array(buf, 4 + meta.byteLength).set(body);

    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    let revoked = "";
    URL.createObjectURL = () => "blob:test-media";
    URL.revokeObjectURL = (u) => {
      revoked = u;
    };
    try {
      const loaded = unpackTermMedia(buf);
      expect(loaded).not.toBeNull();
      expect(loaded?.name).toBe("a.png");
      expect(loaded?.kind).toBe("image");
      expect(loaded?.size).toBe(4);
      loaded?.revoke();
      expect(revoked).toBe("blob:test-media");
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  });
});

describe("media-overlay OSC 1337 parsers", () => {
  const GIF_1X1 = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  const PNG_1X1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==";

  it("listens for scroll and requests layout only while a media marker is live", async () => {
    const term = new Terminal({ cols: 40, rows: 4, scrollback: 5, allowProposedApi: true });
    const scroll = vi.fn(term.onScroll);
    Object.defineProperty(term, "onScroll", { value: scroll });
    let id = 0;
    const frame = vi.fn((_layout: FrameRequestCallback) => ++id);
    const cancel = vi.fn();
    const createElement = () => Object.assign(new EventTarget(), { dataset: {}, style: {}, remove: vi.fn(), setAttribute: vi.fn(), appendChild: vi.fn() });
    const screen = createElement();
    Object.defineProperty(term, "element", { value: { querySelector: () => screen } });
    vi.stubGlobal("document", Object.assign(new EventTarget(), { createElement }));
    vi.stubGlobal("requestAnimationFrame", frame);
    vi.stubGlobal("cancelAnimationFrame", cancel);
    const overlay = attachMediaOverlay(term, null);
    const write = (text: string) => new Promise<void>((done) => term.write(text, done));
    const lines = "hello 한글\r\n".repeat(100);
    const gif = "\x1b]1337;File=inline=1:" + GIF_1X1 + "\x07";
    try {
      await write(lines);
      expect(scroll).not.toHaveBeenCalled();
      expect(frame).not.toHaveBeenCalled();
      await write(gif);
      expect(overlay.count).toBe(1);
      expect(scroll).toHaveBeenCalledOnce();
      await write("\r\n");
      expect(frame).toHaveBeenCalledOnce();
      frame.mock.calls[0][0](0);
      await write("\r\n");
      expect(frame).toHaveBeenCalledTimes(2);
      await write(lines); // the marker leaves scrollback before its pending frame
      expect(overlay.count).toBe(0);
      expect(cancel).toHaveBeenCalledWith(2);
      expect(frame).toHaveBeenCalledTimes(2);
      await write(gif);
      expect(overlay.count).toBe(1);
      expect(scroll).toHaveBeenCalledTimes(2);
      expect(frame).toHaveBeenCalledTimes(3);
    } finally {
      overlay.dispose();
      vi.unstubAllGlobals();
      term.dispose();
    }
  });

  it("detects GIF base64 prefixes and leaves PNGs to @xterm/addon-image", () => {
    expect(isGifBase64(GIF_1X1)).toBe(true);
    expect(isGifBase64(PNG_1X1)).toBe(false);
    const parsed = parseInlineGif(`File=inline=1;width=32;height=10:${GIF_1X1}`);
    expect(parsed).not.toBeNull();
    expect(parsed?.cols).toBe(32);
    expect(parsed?.rows).toBe(10);
    expect(parseInlineGif(`File=inline=1:${PNG_1X1}`)).toBeNull();
    expect(parseInlineGif(`File=inline=0:${GIF_1X1}`)).toBeNull();
  });

  it("parses OmherMedia payloads and rejects unsafe paths", () => {
    const b64 = btoa("/Users/demo/out/demo.mp4");
    expect(parseOmherMedia(`OmherMedia=path=${b64};cols=48;rows=12;col=2`)).toEqual({
      path: "/Users/demo/out/demo.mp4",
      cols: 48,
      rows: 12,
      col: 2,
    });
    expect(parseOmherMedia(`OmherMedia=path=${btoa("/tmp/x.svg")}`)).toBeNull();
    expect(parseOmherMedia(`OmherMedia=path=${btoa("/tmp/bad\n.png")}`)).toBeNull();
    expect(parseOmherMedia("File=inline=1:abc")).toBeNull();
  });
});
