import { describe, expect, it } from "vitest";
import { connectionFailure, maybeLocalNetwork, needsAttention } from "./tunnel";

const androidRefusal = "Allow local network access for omher in Android Settings to reach this server.";
const unreachable = "Could not reach the SSH server.";
const timedOut = "The SSH handshake timed out.";

describe("local network failures", () => {
  it("names Android's explicit refusal on any platform, for probes and reconnects", () => {
    for (const ios of [false, true]) {
      expect(connectionFailure(androidRefusal, undefined, ios)).toBe("localNetworkDenied");
      expect(connectionFailure(new Error(androidRefusal), "192.168.1.20", ios)).toBe("localNetworkDenied");
    }
    expect(needsAttention("localNetworkDenied")).toBe(true);
  });

  it("never claims a refusal without the native evidence", () => {
    for (const message of [
      "Could not check Android local network access",
      "Allow local network access",
      `Error: ${androidRefusal}`,
      unreachable,
      "Network is unreachable",
      "",
    ]) {
      expect(connectionFailure(message, "192.168.1.20", false)).not.toBe("localNetworkDenied");
      expect(connectionFailure(message, "192.168.1.20", true)).not.toBe("localNetworkDenied");
    }
    expect(connectionFailure(undefined, "192.168.1.20", true)).toBe("connectionFailed");
  });

  it("gives iOS a conditional hint only for an unreachable host that may be on the local network", () => {
    for (const message of [unreachable, timedOut]) {
      expect(connectionFailure(message, "192.168.1.20", true)).toBe("localNetworkHint");
      expect(connectionFailure(new Error(message), "nas.local", true)).toBe("localNetworkHint");
      expect(connectionFailure(message, "hermes.example.com", true)).toBe("localNetworkHint");
      expect(connectionFailure(message, "203.0.113.9", true)).toBe("connectionFailed");
      expect(connectionFailure(message, "192.168.1.20", false)).toBe("connectionFailed");
      expect(connectionFailure(message, undefined, true)).toBe("connectionFailed");
    }
    expect(connectionFailure("Could not establish a secure SSH connection.", "192.168.1.20", true)).toBe("connectionFailed");
    expect(needsAttention("localNetworkHint")).toBe(false);
  });

  it("keeps host key and device key failures ahead of the local network hint", () => {
    const changed = "The SSH host key changed. Verify the server's identity before reconnecting.";
    expect(connectionFailure(changed, "192.168.1.20", true)).toBe("hostKeyChanged");
    expect(connectionFailure("The server refused the SSH key. Check it.", "10.0.0.2", true)).toBe("publicKeyRefused");
    expect(needsAttention("hostKeyChanged")).toBe(true);
    expect(needsAttention("publicKeyRefused")).toBe(true);
    expect(needsAttention("connectionFailed")).toBe(false);
  });

  it("rules out only literal addresses that cannot be on the local network", () => {
    for (const host of ["10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.0.5", "169.254.1.1", "nas.local", "nas.local.",
      " hermes.example.com ", "[fd12:3456::1]", "fe80::1%en0", "fc00::1", "::ffff:192.168.1.2"]) {
      expect(maybeLocalNetwork(host), host).toBe(true);
    }
    for (const host of ["8.8.8.8", "172.32.0.1", "192.169.0.1", "127.0.0.1", "localhost", "::1", "2001:db8::1",
      "fd::1", "fe8::1", "[2606:4700::1111]", "::ffff:8.8.8.8", ""]) {
      expect(maybeLocalNetwork(host), host).toBe(false);
    }
  });
});
