// Add bot › New bot: the name rule and the one message a template sends (BOUNDARY rule 44). The bridge checks the
// name again and runs Hermes' own `hermes -p default profile create <name> --no-alias`; the page only shapes what it
// sends.

/** Hermes' profile id grammar (`hermes_constants.PROFILE_ID_RE`), the one `validate_profile_name` checks. */
export const PROFILE_NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
/** Names Hermes keeps for itself (`hermes_cli/profiles.py` `_RESERVED_NAMES`); `default` is the main profile. */
export const PROFILE_RESERVED: readonly string[] = ["hermes", "default", "test", "tmp", "root", "sudo"];
/** OMH's own TUI runtime profile (`TUI_PROFILE`): neither `omh update` nor `omh apply --profile` gives it OMH's skills. */
export const OMH_PROFILES: readonly string[] = ["omh-tui"];
/** OMH's one-profile registration (`omh apply --profile`): the command the page shows, never runs. */
export const skillSyncCmd = (bot: string) => `omh apply --profile ${bot}`;
/** The skill that applies a template, as the `/command` Hermes registers for it. */
export const APPLY_SKILL = "omh-bot-template";
/** A template id as OMH's catalog writes it. */
const TEMPLATE_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;

/** Hermes reads a typed name trimmed and lowercased (`normalize_profile_name`); the page shows that name. */
export function normalizeName(raw: string): string {
  return raw.trim().toLowerCase();
}

export type NameCheck = "ok" | "empty" | "rule" | "reserved" | "omh" | "taken";

/** Whether `name` (already normalized) can be a new bot: Hermes' own rule, then the bots this computer has. */
export function checkName(name: string, taken: Iterable<string>): NameCheck {
  if (!name) return "empty";
  if (!PROFILE_NAME.test(name)) return "rule";
  if (PROFILE_RESERVED.includes(name)) return "reserved";
  if (OMH_PROFILES.includes(name)) return "omh";
  for (const t of taken) if (t === name) return "taken";
  return "ok";
}

/**
 * The one message sent to the new bot's main chat: the skill's own `/command`, so the bot loads it whatever the router
 * picks, and the template id; the skill does the rest with the bot's approvals. Built here from the id alone, never
 * from text the catalog sent. The same text as OMH's `apply_message` (tests/test_omher_boundary.py pins both).
 */
export function applyMessage(templateId: string): string {
  if (!TEMPLATE_ID.test(templateId)) throw new Error(`not a template id: ${templateId}`);
  return `/${APPLY_SKILL} Apply the bot template \`${templateId}\` to this bot.`;
}

// ---- New bot's role, speech style and first message (plan B2) ----------------------------------------------------

/** The longest role line or own style: Hermes' `--description` gets the role, the first message both. */
export const LINE_MAX = 200;
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g;

/** What the person typed as one line: control characters and line breaks made spaces, spaces collapsed, trimmed. */
export function oneLine(raw: string): string {
  return raw.replace(CONTROL, " ").replace(/\s+/g, " ").trim();
}

export type LineCheck = "ok" | "empty" | "long" | "dash";

/** Whether a role line (already `oneLine`) can go to Hermes as `--description`: the bridge refuses the same. */
export function checkLine(line: string): LineCheck {
  if (!line) return "empty";
  if ([...line].length > LINE_MAX) return "long";
  if (line.startsWith("-")) return "dash";
  return "ok";
}

/** The speech style chips; `own` takes the person's line. */
export const STYLES = ["polite", "casual", "english", "own"] as const;
export type Style = (typeof STYLES)[number];

/** The fixed English the first message carries for each chip. */
export const STYLE_LINE: Record<Exclude<Style, "own">, string> = {
  polite: "plain and polite (formal polite speech when you write Korean)",
  casual: "friendly and casual (informal speech when you write Korean)",
  english: "short, plain English",
};

/** The person's own text inside the message: one line, double quotes made single, at most LINE_MAX characters. */
export function quoted(raw: string): string {
  return `"${[...oneLine(raw).replace(/"/g, "'")].slice(0, LINE_MAX).join("")}"`;
}

/**
 * The role and style part of the new bot's one first message, or "" when there is neither: fixed English sentences and
 * the person's own text quoted on one line, so it never starts with `/` and never runs a command. The bot writes it into
 * its own SOUL.md with its own tools and approvals; omher writes no profile file.
 */
export function roleMessage(role: string, style: Style | null, ownStyle = ""): string {
  const parts: string[] = [];
  const r = oneLine(role);
  if (r) parts.push(`Your role: ${quoted(r)}.`);
  const own = style === "own" ? oneLine(ownStyle) : "";
  if (style && style !== "own") parts.push(`Speak in this style: ${STYLE_LINE[style]}.`);
  else if (own) parts.push(`Speak in this style: ${quoted(own)}.`);
  if (!parts.length) return "";
  parts.push(`Write ${parts.length === 2 ? "both" : "this"} into your SOUL.md with your own tools, then greet me and ask what to work on first.`);
  return parts.join(" ");
}

/** The one first message: a template's apply line first (its `/command` must lead), then the role and style part. */
export function firstMessage(template: string, role: string, style: Style | null, ownStyle = ""): string {
  const rest = roleMessage(role, style, ownStyle);
  return template ? [applyMessage(template), rest].filter(Boolean).join(" ") : rest;
}

/** What Create sends as `bots.create`: the name, and only when set the role line and Separate logins. */
export function createParams(name: string, role: string, separate: boolean): { name: string; description?: string; isolated_auth?: true } {
  const line = oneLine(role);
  const check = checkLine(line);
  if (check === "long" || check === "dash") throw new Error(`not a role line Hermes takes: ${check}`);
  return { name, ...(line ? { description: line } : {}), ...(separate ? { isolated_auth: true as const } : {}) };
}

/** Where a new bot is connected after Create: Hermes' own `hermes -p <bot> gateway setup` asks which and for its token. */
export const CONNECTS = ["none", "slack", "discord", "telegram"] as const;
export type Connect = (typeof CONNECTS)[number];
/** The command the connect terminal runs, shown when no terminal can be opened (a plain browser, a server). */
export const gatewaySetupCmd = (bot: string) => `hermes -p ${bot} gateway setup`;
