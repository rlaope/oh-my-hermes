import { describe, expect, it } from "vitest";
import { websiteUrl } from "./chatPreview";

describe("websites in chat", () => {
  it("keeps the path, query and fragment on a public site", () => {
    expect(websiteUrl("HTTPS://Example.com/Docs?q=1#headline")).toBe("https://example.com/Docs?q=1#headline");
  });
  it.each(["http://127.0.0.1:5000", "http://localhost./", "http://[::1]", "http://192.168.1.1",
    "http://2130706433", "https://tauri.localhost/", "https://user@example.com", "file:///tmp/report.md",
    "omher://terminal/session", "javascript:void(0)", "a relative link"])("keeps %s out of the website preview", (value) => {
    expect(websiteUrl(value)).toBeNull();
  });
});
