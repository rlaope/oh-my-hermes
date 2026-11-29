import { describe, expect, it } from "vitest";
import { forwardFor, forwardPort, forgetRemembered, isRemembered, peerOf, remember } from "./forward";

describe("which links go through a peer forward (rule 62)", () => {
  it("takes http(s) on localhost, 127.0.0.1 or [::1] with a written port from 1024 to 65535", () => {
    expect(forwardPort("http://localhost:5173/")).toBe(5173);
    expect(forwardPort("https://127.0.0.1:8000/docs?x=1#y")).toBe(8000);
    expect(forwardPort("http://[::1]:3000/")).toBe(3000);
    expect(forwardPort("HTTP://LOCALHOST:5173/")).toBe(5173); // as new URL reads it, which the page sends
    expect(forwardPort("http://localhost:1024")).toBe(1024);
    expect(forwardPort("http://localhost:65535")).toBe(65535);
  });

  it("refuses lookalikes, user names, missing or low ports and other schemes", () => {
    for (const bad of [
      "http://localhost.evil.com:5173/",
      "http://127.0.0.1.nip.io:5173/",
      "http://localhost:80@evil/",
      "http://localhost:5173@evil.com/",
      "http://user:pw@localhost:5173/",
      "http://evil.com/?u=http://localhost:5173/",
      "http://localhost/",
      "http://localhost:80/",
      "https://localhost:443/",
      "http://localhost:1023/",
      "http://localhost:65536/",
      "ws://localhost:5173/",
      "ftp://localhost:5173/",
      "file://localhost/etc/passwd",
      "http://0.0.0.0:5173/",
      "http://192.168.1.4:5173/",
      "not a url",
    ]) {
      expect(forwardPort(bad), bad).toBeNull();
    }
  });

  it("applies only in a peer bot's chat or thread", () => {
    expect(peerOf("mac-mini:mini")).toBe("mac-mini");
    expect(peerOf("kami")).toBeNull();
    expect(peerOf(null)).toBeNull();
    expect(forwardFor("http://localhost:5173/", "mac-mini:mini", "chat")).toEqual({ peer: "mac-mini", port: 5173 });
    // a bot on this computer: the link opens as written
    expect(forwardFor("http://localhost:5173/", "kami", "chat")).toBeNull();
    // not a chat or thread
    expect(forwardFor("http://localhost:5173/", "mac-mini:mini", "session")).toBeNull();
    expect(forwardFor("http://localhost:5173/", "mac-mini:mini", "tasks")).toBeNull();
    // a link that does not apply
    expect(forwardFor("https://example.com/", "mac-mini:mini", "chat")).toBeNull();
    expect(forwardFor("http://localhost:80/", "mac-mini:mini", "chat")).toBeNull();
  });

  it("remembers Open per computer in memory only", () => {
    forgetRemembered();
    expect(isRemembered("mac-mini")).toBe(false);
    remember("mac-mini");
    expect(isRemembered("mac-mini")).toBe(true);
    expect(isRemembered("box")).toBe(false);
    forgetRemembered();
    expect(isRemembered("mac-mini")).toBe(false);
  });
});
