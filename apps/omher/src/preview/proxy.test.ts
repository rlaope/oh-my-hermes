import { afterEach, describe, expect, it, vi } from "vitest";
import { buildPreviewFrameUrl, isSameOriginPreviewUrl, startPreviewProxySession, stopPreviewProxy } from "./proxy";

describe("buildPreviewFrameUrl", () => {
  it("accepts http and https loopback or remote preview proxy URLs", () => {
    const httpRes = buildPreviewFrameUrl("http://127.0.0.1:43210/?__omher_token=abc123", "/dashboard?tab=1");
    expect(httpRes).toEqual({
      src: "http://127.0.0.1:43210/dashboard?tab=1&__omher_token=abc123",
      origin: "http://127.0.0.1:43210",
    });

    const httpsRes = buildPreviewFrameUrl("https://omher.example.com/preview/5173/abcdefghijklmnop12345678/", "/settings");
    expect(httpsRes).toEqual({
      src: "https://omher.example.com/preview/5173/abcdefghijklmnop12345678/settings",
      origin: "https://omher.example.com",
    });
  });

  it("accepts same-origin relative /preview/ paths and flags them for iframe sandboxing", () => {
    const rel = buildPreviewFrameUrl("/preview/3000/abcdefghijklmnop12345678/", "/app?x=1");
    expect(rel).toEqual({
      src: "/preview/3000/abcdefghijklmnop12345678/app?x=1",
      origin: "http://localhost",
    });
    expect(isSameOriginPreviewUrl("/preview/3000/abcdefghijklmnop12345678/")).toBe(true);
    expect(isSameOriginPreviewUrl("http://127.0.0.1:43210/?__omher_token=abc123")).toBe(false);
  });

  it("keeps the resolved address on its origin and within the session path", () => {
    const base = "/preview/5173/abcdefghijklmnop12345678/";
    expect(buildPreviewFrameUrl(base, "/../file")).toBeNull();
    expect(buildPreviewFrameUrl(base, "/%2e%2e/file")).toBeNull();
    expect(buildPreviewFrameUrl("http://127.0.0.1:3100/?__omher_token=test", "/\\other.invalid/path")).toBeNull();
    expect(buildPreviewFrameUrl(base, "/a/../b")?.src).toBe(base + "b");
  });

  it("rejects non-http(s) schemes and protocol-relative paths", () => {
    expect(buildPreviewFrameUrl("javascript:alert(1)", "/")).toBeNull();
    expect(buildPreviewFrameUrl("file:///etc/passwd", "/")).toBeNull();
    expect(buildPreviewFrameUrl("//evil.example/preview/3000/abcdefghijklmnop12345678/", "/")).toBeNull();
  });
});

describe("preview transitions", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("orders close and reopen after a late start, without blocking a different port", async () => {
    const calls: string[] = [];
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    vi.stubGlobal("window", { __TAURI_INTERNALS__: {
      invoke: async (method: string, { port }: { port: number }) => {
        calls.push(method + "/" + port);
        if (calls.length === 1) await pending;
        return "http://127.0.0.1:" + port;
      },
    }, location: { origin: "tauri://localhost" } });
    const first = startPreviewProxySession(4100);
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    const close = stopPreviewProxy(4100);
    const again = startPreviewProxySession(4100);
    await startPreviewProxySession(4200);
    const before = [...calls];
    release();
    await Promise.all([first, close, again]);
    expect(before).toEqual(["preview_proxy_start/4100", "preview_proxy_start/4200"]);
    expect(calls).toEqual([...before, "preview_proxy_stop/4100", "preview_proxy_start/4100"]);
  });

  it("lets a retry run after a startup error", async () => {
    const invoke = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce("http://127.0.0.1:4101");
    vi.stubGlobal("window", { __TAURI_INTERNALS__: { invoke } });
    const first = startPreviewProxySession(4101);
    const retry = startPreviewProxySession(4101);
    await expect(first).rejects.toThrow("offline");
    await expect(retry).resolves.toMatchObject({ url: "http://127.0.0.1:4101" });
  });
});
