import { afterEach, describe, expect, it, vi } from "vitest";

const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

import { decodeBase64Bytes, saveBase64Download, saveBytesDownload } from "./saveDownload";

function stubBrowserDom(winExtra: Record<string, unknown> = {}) {
  const clicked: Array<{ href: string; download: string }> = [];
  const createObjectURL = vi.fn(() => "blob:mock-room-attachment");
  const revokeObjectURL = vi.fn();
  const win = {
    setTimeout: (fn: () => void) => setTimeout(fn, 0),
    ...winExtra,
  };
  const doc = {
    body: { appendChild: vi.fn() },
    createElement: vi.fn(() => {
      const a = {
        href: "",
        download: "",
        click() {
          clicked.push({ href: a.href, download: a.download });
        },
        remove: vi.fn(),
      };
      return a;
    }),
  };
  vi.stubGlobal("window", win);
  vi.stubGlobal("document", doc);
  vi.spyOn(URL, "createObjectURL").mockImplementation(createObjectURL);
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(revokeObjectURL);
  return { clicked, createObjectURL, revokeObjectURL };
}

describe("saveDownload", () => {
  afterEach(() => {
    invokeMock.mockReset();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("invokes native save_download with raw bytes and encoded filename in the desktop app", async () => {
    vi.stubGlobal("window", { __TAURI_INTERNALS__: {} });
    invokeMock.mockResolvedValueOnce(true);

    const saved = await saveBase64Download("보고서 final #1.pdf", "application/pdf", btoa("hello pdf"));
    expect(saved).toBe(true);
    expect(invokeMock).toHaveBeenCalledTimes(1);
    const [cmd, body, opts] = invokeMock.mock.calls[0];
    expect(cmd).toBe("save_download");
    expect(body).toBeInstanceOf(Uint8Array);
    expect(Array.from(body as Uint8Array)).toEqual(Array.from(new TextEncoder().encode("hello pdf")));
    expect(opts).toEqual({
      headers: { "x-name": encodeURIComponent("보고서 final #1.pdf") },
    });
  });

  it("returns false when the native Save dialog is cancelled", async () => {
    vi.stubGlobal("window", { __TAURI_INTERNALS__: {} });
    invokeMock.mockResolvedValueOnce(false);

    const saved = await saveBase64Download("notes.txt", "text/plain", btoa("hi"));
    expect(saved).toBe(false);
  });

  it("propagates native save failures so the UI can show an error message", async () => {
    vi.stubGlobal("window", { __TAURI_INTERNALS__: {} });
    invokeMock.mockRejectedValueOnce(new Error("cannot write file: permission denied"));

    await expect(saveBase64Download("notes.txt", "text/plain", btoa("hi"))).rejects.toThrow("permission denied");
  });

  it("falls back to Blob anchor download in plain browser and remote phone pages", async () => {
    const { clicked, createObjectURL } = stubBrowserDom();

    const saved = await saveBase64Download("report.txt", "text/plain", btoa("browser payload"));
    expect(saved).toBe(true);
    expect(invokeMock).not.toHaveBeenCalled();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clicked).toEqual([{ href: "blob:mock-room-attachment", download: "report.txt" }]);

    // Even when __TAURI_INTERNALS__ is shimmed by phone.js, phone pages (__OMHER_RELAY__) use the browser download path.
    const phone = stubBrowserDom({ __TAURI_INTERNALS__: {}, __OMHER_RELAY__: "wss://example" });
    const phoneSaved = await saveBytesDownload("phone.txt", "text/plain", new TextEncoder().encode("phone payload"));
    expect(phoneSaved).toBe(true);
    expect(invokeMock).not.toHaveBeenCalled();
    expect(phone.clicked).toEqual([{ href: "blob:mock-room-attachment", download: "phone.txt" }]);
  });

  it("rejects empty or invalid base64 payloads", async () => {
    expect(() => decodeBase64Bytes("")).toThrow("empty");
    expect(() => decodeBase64Bytes("   ")).toThrow("empty");
    await expect(saveBase64Download("empty.txt", "text/plain", "")).rejects.toThrow("empty");
    await expect(saveBytesDownload("empty.txt", "text/plain", new Uint8Array())).rejects.toThrow("empty");
  });
});
