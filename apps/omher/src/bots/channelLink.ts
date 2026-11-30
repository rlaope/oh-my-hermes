// Where to reply › Paste a channel link: the platform, workspace/server id and channel id read from a Slack or Discord
// channel URL, from the text only (nothing is fetched, so a parsed id is not proof the app can reach that channel).
// Ids follow the bridge's write rule (ROUTE_WRITE_ID: letters, digits, `._:-`, never leading with `-`, `.` or `:`).

export interface ChannelLink {
  platform: "slack" | "discord";
  guild: string | null;
  chat: string;
}

const ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/;
const SLACK_CHANNEL = /^[CG][A-Z0-9]{2,}$/; // public (C) and private (G) channels; D is a DM, never a route here
const SLACK_TEAM = /^[TE][A-Z0-9]{2,}$/;
const SNOWFLAKE = /^\d{5,25}$/;

/** The channel a pasted link names, or null when it is not a Slack or Discord channel link. */
export function parseChannelLink(text: string): ChannelLink | null {
  let url: URL;
  try {
    url = new URL(text.trim());
  } catch {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const host = url.hostname.toLowerCase();
  const parts = url.pathname.split("/").filter(Boolean);
  if (host === "discord.com" || host === "ptb.discord.com" || host === "canary.discord.com" || host === "discordapp.com") {
    // /channels/<guild>/<channel>[/<message>]; `@me` is a direct message, not a server channel
    if (parts[0] !== "channels" || parts.length < 3) return null;
    const [guild, chat] = [parts[1], parts[2]];
    if (!SNOWFLAKE.test(guild) || !SNOWFLAKE.test(chat)) return null;
    return { platform: "discord", guild, chat };
  }
  if (host === "app.slack.com") {
    // /client/<team>/<channel>[/...]
    if (parts[0] !== "client" || parts.length < 3) return null;
    const [guild, chat] = [parts[1], parts[2]];
    if (!SLACK_TEAM.test(guild) || !SLACK_CHANNEL.test(chat)) return null;
    return { platform: "slack", guild, chat };
  }
  if (host.endsWith(".slack.com")) {
    // <workspace>.slack.com/archives/<channel>[/p<ts>]: the link names no team id
    if (parts[0] !== "archives" || parts.length < 2 || !SLACK_CHANNEL.test(parts[1])) return null;
    return { platform: "slack", guild: null, chat: parts[1] };
  }
  return null;
}

/** Whether an id is one the bridge writes into a route. */
export const routeId = (v: string): boolean => ID.test(v);
