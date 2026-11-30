import { describe, expect, it } from "vitest";
import { askingNow, clickForward, closeAsk, forwardFor, forwardPort, forgetRemembered, isPending, isRemembered, peerOf, remember, setForwardHost, type ForwardHost } from "./forward";
import { peerRemoved } from "./links";

describe("which links go through a peer forward (rule 63)", () => {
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

/** A shell whose Open ends when the test says. */
function slowHost() {
  const calls: string[] = [];
  let finish: (ok: boolean) => void = () => {};
  const host: ForwardHost = {
    open: (peer, url) => {
      calls.push(`${peer} ${url}`);
      return new Promise<string>((res, rej) => {
        finish = (ok) => (ok ? res(url) : rej(new Error("channel 2: open failed: connect failed: Connection refused")));
      });
    },
    list: async () => [],
    stop: async () => {},
  };
  return { host, calls, finish: (ok: boolean) => finish(ok) };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

describe("a click on a peer forward (rule 63)", () => {
  it("a second click while a remembered Open runs starts nothing, and the card says it is opening", async () => {
    forgetRemembered();
    const s = slowHost();
    setForwardHost(s.host);
    remember("mac-mini");
    const req = { peer: "mac-mini", port: 5173, url: "http://localhost:5173/", at: null };
    const first = clickForward(req);
    await tick();
    expect(isPending("mac-mini", 5173)).toBe(true);
    expect(askingNow()?.opening).toBe(true);
    await clickForward({ ...req });
    await clickForward({ ...req });
    expect(s.calls).toEqual(["mac-mini http://localhost:5173/"]);
    s.finish(true);
    await first;
    expect(isPending("mac-mini", 5173)).toBe(false);
    expect(askingNow()).toBeNull();
    // a failure then shows the card with why
    const again = clickForward(req);
    await tick();
    s.finish(false);
    await again;
    expect(askingNow()?.error).toBe("channel 2: open failed: connect failed: Connection refused");
    closeAsk(askingNow()!);
    forgetRemembered();
  });

  it("an Open that ends late never closes a newer card", async () => {
    forgetRemembered();
    const s = slowHost();
    setForwardHost(s.host);
    remember("mac-mini");
    const opening = clickForward({ peer: "mac-mini", port: 5173, url: "http://localhost:5173/", at: null });
    await tick();
    // another computer's link asks meanwhile
    const b = { peer: "box", port: 8000, url: "http://localhost:8000/", at: null };
    await clickForward(b);
    expect(askingNow()).toBe(b);
    s.finish(true);
    await opening;
    expect(askingNow()).toBe(b);
    // closing an old card leaves the newer one too
    closeAsk({ ...b });
    expect(askingNow()).toBe(b);
    closeAsk(b);
    expect(askingNow()).toBeNull();
    forgetRemembered();
  });

  it("a remembered Open that fails after its card was replaced and closed still says why", async () => {
    forgetRemembered();
    const s = slowHost();
    setForwardHost(s.host);
    remember("mac-mini");
    const opening = clickForward({ peer: "mac-mini", port: 5173, url: "http://localhost:5173/", at: null });
    await tick();
    const b = { peer: "box", port: 8000, url: "http://localhost:8000/", at: null };
    await clickForward(b);
    closeAsk(b); // the person answered the other card
    expect(askingNow()).toBeNull();
    s.finish(false);
    await opening;
    expect(askingNow()?.peer).toBe("mac-mini");
    expect(askingNow()?.error).toBe("channel 2: open failed: connect failed: Connection refused");
    closeAsk(askingNow()!);
    // while another card asks, the failure does not take its place
    const again = clickForward({ peer: "mac-mini", port: 5173, url: "http://localhost:5173/", at: null });
    await tick();
    await clickForward(b);
    s.finish(false);
    await again;
    expect(askingNow()).toBe(b);
    closeAsk(b);
    forgetRemembered();
  });

  it("removing a computer forgets its remembered Open", () => {
    forgetRemembered();
    remember("mac-mini");
    remember("box");
    peerRemoved("mac-mini");
    expect(isRemembered("mac-mini")).toBe(false);
    expect(isRemembered("box")).toBe(true);
    forgetRemembered();
  });
});
