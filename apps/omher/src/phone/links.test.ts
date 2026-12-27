import { describe, expect, it } from "vitest";
import { whyNot } from "./links";

describe("a link on the phone page", () => {
  it.each(["https://example.com/a?b=c#d", "HTTP://Example.com", " https://github.com/acme/site/pull/7 ", "http://192.168.0.4:3000/", "https://localhost.example.com/", "https://127.example.com/"])("%s opens", (url) =>
    expect(whyNot(url)).toBeNull());
  it.each(["http://localhost:3000/", "https://LOCALHOST./", "http://app.localhost/", "http://127.0.0.1:8080/", "http://127.1/", "http://2130706433/", "http://0.0.0.0/", "http://[::1]:5173/"])("%s is the computer's own", (url) =>
    expect(whyNot(url)).toBe("phone.linkOnComputer"));
  it.each(["mailto:a@example.com", "tel:123", "javascript:alert(1)", "data:text/html,x", "file:///etc/hosts", "blob:https://example.com/1", "https://user:pw@example.com/", "https://github.com@example.com/", "/settings", "//example.com/", "#top", ""])("%s stays closed", (url) =>
    expect(whyNot(url)).toBe("phone.webLinksOnly"));
  it("a terminal is on the computer", () => expect(whyNot("omher://terminal/abcdef2345")).toBe("phone.onComputer"));
});
