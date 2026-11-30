import { describe, expect, it } from "vitest";
import { parseChannelLink, routeId } from "./channelLink";

describe("parseChannelLink", () => {
  it("reads a Discord server channel, a message link and the other Discord hosts", () => {
    expect(parseChannelLink("https://discord.com/channels/1100000000000000001/1100000000000000010")).toEqual({
      platform: "discord",
      guild: "1100000000000000001",
      chat: "1100000000000000010",
    });
    expect(parseChannelLink(" https://ptb.discord.com/channels/1100000000000000001/1100000000000000010/1200000000000000000 ")?.chat).toBe(
      "1100000000000000010",
    );
    expect(parseChannelLink("https://discordapp.com/channels/1100000000000000001/1100000000000000010")?.platform).toBe("discord");
  });

  it("reads Slack's app link with its team and an archives link without one", () => {
    expect(parseChannelLink("https://app.slack.com/client/T0000000001/C0000000004")).toEqual({ platform: "slack", guild: "T0000000001", chat: "C0000000004" });
    expect(parseChannelLink("https://example.slack.com/archives/G0000000007/p1700000000000100")).toEqual({ platform: "slack", guild: null, chat: "G0000000007" });
  });

  it("refuses DMs, other hosts and anything that is not an id", () => {
    for (const bad of [
      "https://discord.com/channels/@me/1100000000000000010",
      "https://discord.com/channels/1100000000000000001",
      "https://example.slack.com/archives/D0000000001",
      "https://evil.example/channels/1/2",
      "https://app.slack.com/client/T0000000001/C0000000004%3Brm",
      "https://discord.com.evil.example/channels/11000000000/11000000001",
      "javascript:alert(1)",
      "C0000000004",
      "",
    ]) {
      expect(parseChannelLink(bad), bad).toBeNull();
    }
  });

  it("routeId matches the bridge's write rule", () => {
    expect(routeId("C0000000004")).toBe(true);
    for (const bad of ["-p", ".x", ":x", "a b", "a;b", "x".repeat(65)]) expect(routeId(bad), bad).toBe(false);
  });
});
