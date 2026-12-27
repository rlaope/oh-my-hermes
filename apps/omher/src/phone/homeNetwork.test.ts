import { afterEach, describe, expect, it, vi } from "vitest";
import { askNetwork, mayBeHome, networkBlocked } from "./homeNetwork";

afterEach(() => vi.unstubAllGlobals());

describe("the home network permission", () => {
  it("is for a computer that may be on the home network", () => {
    for (const h of ["studio.local", "Studio.local.", "studio", "studio.lan", "10.0.0.4", "192.168.0.9", "172.16.0.1", "172.31.9.9", "169.254.1.1", "fe80::1", "2001:db8::5"]) expect(mayBeHome(h), h).toBe(true);
    for (const h of ["100.64.0.2", "studio.tail1234.ts.net", "fd7a:115c:a1e0::1", "[fd7a:115c:a1e0::1]", "8.8.8.8", "172.32.0.1", "192.169.0.1"]) expect(mayBeHome(h), h).toBe(false);
  });

  it("is asked for once per try, only when it is missing, and any answer goes on", async () => {
    let may = false;
    const page = new EventTarget() as EventTarget & { omhAndroid?: object };
    const ask = vi.fn(() => void setTimeout(() => page.dispatchEvent(new Event("omh-network"))));
    page.omhAndroid = { mayReachNetwork: () => may, askNetwork: ask };
    vi.stubGlobal("window", page);
    await askNetwork("100.64.0.2");
    expect(ask).not.toHaveBeenCalled();
    await askNetwork("studio.local"); // refused
    expect(ask).toHaveBeenCalledTimes(1);
    expect(networkBlocked("studio.local")).toBe(true);
    may = true;
    await askNetwork("studio.local");
    expect(ask).toHaveBeenCalledTimes(1);
    expect(networkBlocked("studio.local")).toBe(false);
    page.omhAndroid = {}; // an older app, or a computer
    await askNetwork("studio.local");
    expect(networkBlocked("studio.local")).toBe(false);
  });
});
