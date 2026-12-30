import { describe, expect, it } from "vitest";
import { appFailed, appSite, inNetwork, nameFits } from "./apps";

describe("app keys", () => {
  it("takes no address that Hermes would fill in, that is not https, or that reaches a cloud machine's settings", () => {
    for (const ok of ["mcp.example.com/a", "https://x.example/?k=%24%7BA%7D", "http://localhost:3000/mcp", "http://127.0.0.1:1", "http://[::1]:9/", "https://192.168.0.4/m", "https://100.100.100.201/", "https://[fd00::1]/", "https://[64:ff9b::808:808]/"])
      expect(appSite(ok), ok).not.toBeNull();
    for (const bad of ["", "https://x.example/?k=${OPENAI_API_KEY}", "https://x.example/$HOME", "https://x.example/{a}", "http://x.example", "https://me:pw@x.example",
      "https://x.example\\@evil.example", "https://x.example/a b", "https://169.254.169.254/", "https://2852039166/", "https://0xa9fea9fe/", "https://0251.0376.0251.0376/",
      "https://[fe80::1]/", "https://[::ffff:169.254.169.254]/", "https://0.0.0.0/", "https://0/", "https://[::]/",
      "https://[fd00:ec2::254]/", "https://[fd20:ce::254]/", "https://100.100.100.200/", "https://1684301000/", "https://168.63.129.16", "https://[64:ff9b::a9fe:a9fe]/", "https://[2002:a9fe:a9fe::]/",
      "https://[::169.254.169.254]/", "https://[::ffff:100.100.100.200]/", "https://metadata.google.internal/", "https://metadata.goog./"])
      expect(appSite(bad), bad).toBeNull();
  });
  it("names a computer in the person's own network, and no other", () => {
    for (const yes of ["https://10.0.0.1", "https://172.16.0.1", "https://172.31.255.1", "https://192.168.1.2:8443", "https://100.64.0.1", "https://[fd00::1]", "https://nas", "https://nas.local", "https://nas.local.", "https://a.home.arpa"])
      expect(inNetwork(yes), yes).toBe(true);
    for (const no of ["https://mcp.linear.app", "https://172.32.0.1", "https://8.8.8.8", "https://100.128.0.1", "http://localhost:1", "http://127.0.0.1", "http://[::1]", "https://[2001:db8::1]", "https://local.example.com"])
      expect(inNetwork(no), no).toBe(false);
  });
  it("takes a plain name only", () => {
    for (const ok of ["a", "my-app_2", "x".repeat(64)]) expect(nameFits(ok)).toBe(true);
    for (const bad of ["", "My", "-a", "_a", "a.b", "a b", "x".repeat(65)]) expect(nameFits(bad)).toBe(false);
  });
  it("says that nothing changed only for the failures it knows", () => {
    for (const code of ["refused", "exists", "name_taken", "bad_address", "leads_inside", "locked"]) expect(appFailed(code).kind).toBe("nothing");
    for (const code of ["changed", "not_found"]) expect(appFailed(code).kind).toBe("changed");
    for (const code of ["key_only", "no_key", "timeout", "unknown", "constructor"]) expect(appFailed(code).kind).toBe("unknown");
  });
});
