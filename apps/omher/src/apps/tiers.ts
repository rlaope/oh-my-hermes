// The Apps page's groups and names: which of Hermes' MCP catalog entries and integration skills are surfaced first
// (the tiers of the platform list), each one's display name and mark, and what a card offers for each state. Pure
// data and functions, so the page and its tests read the same thing.
import type { AppRow, AppSkill, AppState, McpRuntimeServer } from "../lib/protocol";
import { matchesSearch, searchKey } from "../lib/textMatch";

export type Tier = "work" | "ops" | "more";
export const TIERS: readonly Tier[] = ["work", "ops", "more"];

/** Tier 1: shipped by Hermes and surfaced first (catalog entries and bundled skills). */
const WORK = new Set([
  "notion", "linear", "atlassian", "figma", "sentry", "gitlab", "todoist", "asana", "clickup",
  "google-workspace", "obsidian", "apple-notes", "apple-reminders", "microsoft-office", "teams-meeting-pipeline",
  "himalaya", "email-inbox-triage", "meeting-action-items", "agentmail", "siyuan", "box",
]);
/** Tier 2: in the catalog, ops and data. */
const OPS = new Set([
  "datadog", "grafana", "betterstack", "vercel", "netlify", "cloudflare", "railway", "supabase", "neon",
  "prisma-postgres", "motherduck", "circleci", "buildkite", "semgrep", "amplitude", "mixpanel", "airtable", "dropbox",
  "miro", "intercom", "fireflies", "monday", "stripe", "postman", "context7", "deepwiki",
]);

export function tierOf(name: string): Tier {
  return WORK.has(name) ? "work" : OPS.has(name) ? "ops" : "more";
}

/** Product names as their makers write them; any other entry's own name, capitalised, with spaces for `-` and `_`. */
const TITLES: Record<string, string> = {
  atlassian: "Jira and Confluence",
  betterstack: "Better Stack",
  circleci: "CircleCI",
  clickup: "ClickUp",
  context7: "Context7",
  deepwiki: "DeepWiki",
  gitlab: "GitLab",
  "google-workspace": "Google Workspace",
  "hugging_face": "Hugging Face",
  "apple-notes": "Apple Notes",
  "apple-reminders": "Apple Reminders",
  "microsoft-office": "Microsoft Office",
  "microsoft-learn": "Microsoft Learn",
  "teams-meeting-pipeline": "Microsoft Teams meetings",
  himalaya: "Email (IMAP/SMTP)",
  "email-inbox-triage": "Inbox triage",
  "meeting-action-items": "Meeting action items",
  agentmail: "AgentMail",
  siyuan: "SiYuan",
  motherduck: "MotherDuck",
  "prisma-postgres": "Prisma Postgres",
  "n8n-official": "n8n",
  paypal: "PayPal",
  "wordpress-com": "WordPress.com",
  "aws-knowledge": "AWS Knowledge",
  "twilio-docs": "Twilio Docs",
  "twelve-data": "Twelve Data",
  "comfy-cloud": "Comfy Cloud",
  "unreal-engine": "Unreal Engine",
  alltrails: "AllTrails",
};

export function titleOf(name: string): string {
  if (TITLES[name]) return TITLES[name];
  const words = name.replace(/[-_]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

/** What a sentence or a button calls an app: a server of the bot's own by its name in the config, since two of them can
 *  share a title (`team-wiki`, `team_wiki`) and Remove deletes the one it names; a catalog entry by its title. */
export const calledOf = (app: Pick<AppRow, "name" | "custom">): string => (app.custom ? app.name : titleOf(app.name));

/** The service mark a card draws (brandIcons.tsx); anything else draws the globe. */
const MARKS: Record<string, string> = {
  notion: "notion",
  linear: "linear",
  figma: "figma",
  "google-workspace": "google",
  himalaya: "gmail",
};
export const markOf = (name: string): string => MARKS[name] ?? name;

/** What `hermes mcp` takes from omher (the bridge's MCP_NAME); a server named otherwise in the config only shows its state. */
const RUNS = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** A name that can stand in a command the person copies into a shell: a plugin chose it, so nothing a shell reads. */
export const inCommand = (name: string) => /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(name);

/** The files' state with what the bot's gateway saw: a sign-in it had rejected needs a new one, whatever token file is
 *  there, and a server it is connected to needs none. Not added, turned off and unreadable stay what the files say. */
export function liveState(state: AppState, live?: McpRuntimeServer | null): AppState {
  if (!live || (state !== "installed" && state !== "needs_signin")) return state;
  if (live.needs_auth) return "needs_signin";
  return live.connected ? "installed" : state;
}

/** What an app's card offers: Connect, Sign in (again) and Remove, each only where it means something. A state
 *  omher could not read offers nothing, and neither does an install only a terminal can answer (the card shows its
 *  command). */
export function actionsOf(app: Pick<AppRow, "name" | "auth" | "state" | "terminal" | "device">): ("install" | "login" | "remove")[] {
  if (!RUNS.test(app.name)) return [];
  // a device-code sign-in shows its code only in a terminal: the card shows `hermes mcp login` instead of Sign in
  const login = app.auth === "oauth" && !app.device ? (["login"] as const) : [];
  switch (app.state) {
    case "available":
      // a value Hermes can only ask in a terminal: Connect would always fail, so the card shows the command instead
      return app.terminal ? [] : ["install"];
    case "needs_signin":
      return [...login, "remove"];
    case "installed":
      return [...login, "remove"];
    case "disabled":
      return ["remove"];
    default:
      return [];
  }
}

export type Card =
  | { kind: "mcp"; tier: Tier; app: AppRow }
  | { kind: "skill"; tier: Tier; skill: AppSkill };

/** The page's sections in order (work, ops, more), each card sorted with what the bot already has first, then by
 *  name; `query` keeps the cards whose name, title or description has it. Empty sections are left out. */
export function sections(apps: AppRow[], skills: AppSkill[], query = ""): { tier: Tier; cards: Card[] }[] {
  const q = searchKey(query.trim());
  const hit = (name: string, desc: string) => matchesSearch(q, name, titleOf(name), desc);
  const cards: Card[] = [
    ...apps.filter((a) => hit(a.name, a.description)).map((app): Card => ({ kind: "mcp", tier: tierOf(app.name), app })),
    ...skills.filter((s) => hit(s.name, s.description)).map((skill): Card => ({ kind: "skill", tier: tierOf(skill.name), skill })),
  ];
  const nameOf = (c: Card) => (c.kind === "mcp" ? c.app.name : c.skill.name);
  const has = (c: Card) => (c.kind === "mcp" ? c.app.state !== "available" : c.skill.state !== "available");
  return TIERS.map((tier) => ({
    tier,
    cards: cards
      .filter((c) => c.tier === tier)
      .sort((a, b) => Number(has(b)) - Number(has(a)) || titleOf(nameOf(a)).localeCompare(titleOf(nameOf(b)))),
  })).filter((s) => s.cards.length > 0);
}
