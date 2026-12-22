import { describe, expect, it } from "vitest";
import { crashDetails } from "./crash";

describe("crashDetails: what Copy details puts on the clipboard after a part of the app stops", () => {
  it("names the part, the error and where in the tree it was thrown", () => {
    const e = new TypeError("Cannot read properties of undefined (reading 'title')");
    const { text, head } = crashDetails("panel", e, "\n    at RunHead (http://127.0.0.1:5307/src/runs/RunHead.tsx:12:5)\n    at Details");
    expect(text.split("\n")[0]).toBe("omher: the panel stopped");
    expect(head).toBe("TypeError: Cannot read properties of undefined (reading 'title')");
    expect(text).toContain("at RunHead (http://127.0.0.1:5307/src/runs/RunHead.tsx:12:5)");
    expect(text).toContain("at Details");
  });

  it("carries no secret: a link's query and fragment go, and so does anything shaped like a token", () => {
    const e = new Error("connect failed: https://omher.example.org/pair?code=8f3a#k=Zm9vYmFyYmF6cXV4cXV1eHF1dXhxdXV4");
    const { text } = crashDetails("main", e, "at Remote (https://omher.example.org/app.js?t=1#token=abcdefabcdefabcdefabcdefabcdef12)");
    expect(text).toContain("https://omher.example.org/pair");
    expect(text).not.toContain("code=8f3a");
    expect(text).not.toContain("Zm9vYmFy");
    expect(text).not.toContain("abcdefabcdefabcdefabcdef");
    expect(text).not.toContain("#");
    const bare = crashDetails("main", new Error("bad token 3f9c2a7be1d04c55a9e6f0b8c1d2e3f4a5b6c7d8"), "").text;
    expect(bare).not.toMatch(/[0-9a-f]{24}/);
    expect(bare).toContain("bad token …");
  });

  it("carries no secret kept in a link's path, a ws link's query, a link's password, or after a word that names it", () => {
    const text = (m: string) => crashDetails("main", new Error(m), "").text;
    expect(text("GET https://host/s/0123456789abcdef0123456789abcdef/app.js")).not.toContain("0123456789abcdef0123");
    const sample = "synthetic-path-" + "x7".repeat(12);
    expect(text(`tg https://example.invalid/bot000:${sample}/sendMessage`)).not.toContain(sample);
    expect(text("relay wss://o.org/relay?token=0123456789abcdef")).not.toContain("0123456789abcdef");
    expect(text("bridge ws://127.0.0.1:5308/?token=dev")).not.toContain("token=dev");
    expect(text("login https://user:hunter2pass@host.example/x")).not.toContain("hunter2pass");
    expect(text("Bearer abc/DEF0123ghiJKL456mno+pq==")).not.toContain("DEF0123");
    expect(text("password: hunter2")).not.toContain("hunter2");
    // a word that only sounds like one leaves the sentence alone
    expect(text("missing key for item")).toContain("missing key for item");
    // what is left still says what went wrong and where
    expect(text("relay wss://o.org/relay?token=0123456789abcdef")).toContain("wss://o.org/relay");
  });

  it("keeps a long stack short: twelve frames of the component stack at most", () => {
    const stack = Array.from({ length: 40 }, (_, i) => `    at Frame${i}`).join("\n");
    const { text } = crashDetails("sidebar", new Error("x"), stack);
    expect(text).toContain("at Frame11");
    expect(text).not.toContain("at Frame12");
  });

  it("reads a value that is not an Error too", () => {
    expect(crashDetails("main", "a string was thrown", "").head).toBe("a string was thrown");
    expect(crashDetails("main", undefined, "").head).toBe("undefined");
  });
});
