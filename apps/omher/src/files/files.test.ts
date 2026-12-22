import { beforeEach, describe, expect, it } from "vitest";
import { clearDrafts, getDraft } from "../app/drafts";
import {
  FILES_MAX_BYTES,
  appendQuoteToDraft,
  detectViewerKind,
  pdfRenderScale,
  formatBytes,
  formatFileQuote,
  getRecentClosed,
  getRememberedFile,
  parseCallout,
  parseLineJump,
  pushRecentClosed,
  readChunkedFile,
  setRememberedFile,
  stepPdfPage,
  tableToCsv,
  tableToMarkdown,
} from "./utils";

describe("src/files/utils", () => {
  beforeEach(() => {
    clearDrafts();
  });

  it("parses :line, #L10-L20 and reversed line jumps cleanly", () => {
    expect(parseLineJump(":42", 100)).toEqual({ start: 42, end: 42 });
    expect(parseLineJump("#L10-L20", 100)).toEqual({ start: 10, end: 20 });
    expect(parseLineJump("25-12", 100)).toEqual({ start: 12, end: 25 });
    expect(parseLineJump("500", 80)).toEqual({ start: 80, end: 80 });
    expect(parseLineJump("nope")).toBeNull();
  });

  it("formats path:L10-L20 quotes and appends to unsent draft without overwriting existing text", () => {
    const src = ["a", "b", "c", "d", "e"].join("\n");
    const quote = formatFileQuote("src/app.ts", src, { start: 2, end: 4 });
    expect(quote).toBe("`src/app.ts:L2-L4`\n```ts\nb\nc\nd\n```");

    appendQuoteToDraft("kami", "Check this:");
    const combined = appendQuoteToDraft("kami", quote);
    expect(combined).toContain("Check this:");
    expect(combined).toContain("`src/app.ts:L2-L4`");
    expect(getDraft("kami")).toBe(combined);
  });

  it("detects viewer kinds across code, markdown, image, pdf, audio, video and binary", () => {
    expect(detectViewerKind("README.md", "text/markdown", "text")).toBe("markdown");
    expect(detectViewerKind("src/index.ts", "text/typescript", "text")).toBe("code");
    expect(detectViewerKind("shot.webp", "image/webp", "binary")).toBe("image");
    expect(detectViewerKind("spec.pdf", "application/pdf", "binary")).toBe("pdf");
    expect(detectViewerKind("clip.mp3", "audio/mpeg", "binary")).toBe("audio");
    expect(detectViewerKind("demo.mp4", "video/mp4", "binary")).toBe("video");
    expect(detectViewerKind("archive.bin", "application/octet-stream", "binary")).toBe("binary");
  });

  it("parses GitHub alert callouts and formats tables as CSV and Markdown", () => {
    expect(parseCallout("[!WARNING]\nWatch out")).toEqual({ kind: "warning", rest: "Watch out" });
    expect(parseCallout("Plain quote")).toBeNull();

    const rows = [
      ["Name", "Note"],
      ["Alpha, 1", 'Say "hi"'],
    ];
    expect(tableToCsv(rows)).toBe('Name,Note\n"Alpha, 1","Say ""hi"""');
    expect(tableToMarkdown(rows)).toBe("| Name | Note |\n| --- | --- |\n| Alpha, 1 | Say \"hi\" |");
  });

  it("reassembles chunked reads", async () => {
    const p1 = Buffer.from("hello ").toString("base64");
    const p2 = Buffer.from("world").toString("base64");
    const pcts: number[] = [];
    const { bytes, mime } = await readChunkedFile(
      async (offset) => ({
        kind: "binary",
        path: "a.bin",
        base64: p2,
        offset,
        length: 5,
        size: 11,
        eof: true,
        mime: "application/octet-stream",
      }),
      {
        kind: "binary",
        path: "a.bin",
        base64: p1,
        offset: 0,
        length: 6,
        size: 11,
        eof: false,
        mime: "application/octet-stream",
      },
      (p) => pcts.push(p),
    );
    expect(new TextDecoder().decode(bytes)).toBe("hello world");
    expect(mime).toBe("application/octet-stream");
    expect(pcts[pcts.length - 1]).toBe(100);
  });

  it("tracks per-target remembered file, recent closed list, and byte formatting", () => {
    setRememberedFile("bot:a", "src/x.ts");
    expect(getRememberedFile("bot:a")).toBe("src/x.ts");
    pushRecentClosed("bot:a", "src/x.ts");
    pushRecentClosed("bot:a", "README.md");
    expect(getRecentClosed("bot:a")).toEqual(["README.md", "src/x.ts"]);
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KiB");
  });

  it("fits a PDF page to the requested width within the bitmap and edge limits", () => {
    expect(pdfRenderScale({ width: 360, height: 432 }, 720, 4_194_304)).toBe(2);
    expect(pdfRenderScale({ width: 256, height: 256 }, 8192, 4_194_304)).toBe(8);
    expect(pdfRenderScale({ width: 32, height: 4096 }, 512, 4_194_304)).toBe(1);
    expect(() => pdfRenderScale({ width: 0, height: 256 }, 512, 4_194_304)).toThrow();
  });

  it("pdf viewer steps through every page", () => {
    // next (the step its button takes) walks every page and stops on the last; previous walks back to the first
    const walk = (from: number, delta: -1 | 1) => [1, 2, 3].reduce((seen) => [...seen, stepPdfPage(seen[seen.length - 1], delta, 3)], [from]);
    expect(walk(1, 1)).toEqual([1, 2, 3, 3]);
    expect(walk(3, -1)).toEqual([3, 2, 1, 1]);
  });

  it("refuses a file over 25 MiB", async () => {
    let reads = 0;
    const reader = async () => {
      reads++;
      return { kind: "binary" as const, path: "big.pdf", base64: "", offset: 0, length: 0, size: FILES_MAX_BYTES + 1, eof: false, mime: "application/pdf" };
    };
    // told by the first chunk: refused with the code FileViewer shows as files.tooBig, and nothing more is read
    const first = { ...(await reader()), base64: Buffer.from("%PDF-1.4").toString("base64"), length: 8 };
    reads = 0;
    await expect(readChunkedFile(reader, first)).rejects.toMatchObject({ code: "too_big" });
    expect(reads).toBe(0);
    // told by the first read: refused the same way, never cut short at the cap
    await expect(readChunkedFile(reader)).rejects.toMatchObject({ code: "too_big" });
    expect(reads).toBe(1);
  });
});
