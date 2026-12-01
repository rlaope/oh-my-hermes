// One bot's spec (name, face, role, speech style, where it connects, whose logins) and the steps that make it real
// after Hermes made the profile. `bots.create` is the one step that makes the bot (its role goes with it as Hermes' own
// `--description`); each later step is one fixed action: the picture (`bots.set_avatar`), the template's apply line,
// the first message (role and style, rule 3's `chat.send`) and the connect terminal (`hermes -p <bot> gateway setup`).
// A step that fails leaves the bot as it is and is written down here as pending, in this computer's storage for the
// app (`omher.pendingSteps`, bot -> its pending steps), so the bot's page shows it with Retry / Forget. A convenience
// only: an empty or unreadable store offers nothing. The edits a bot's page sends later (role, speech style) are built
// here too, and so is the typed-name check of Delete bot (BOUNDARY rule 76).
import { isFaceId, type FaceId } from "../ui/Avatar";
import { CONNECTS, oneLine, PROFILE_NAME, quoted, roleMessage, STYLE_LINE, STYLES, type Connect, type Style } from "../addbot/templates";

/** What a person asks for when they make a bot; edits change one field of it at a time. */
export interface BotSpec {
  name: string;
  /** A built-in face, or null for the face the name gets (an uploaded picture is not kept in a spec). */
  face: FaceId | null;
  role: string;
  style: Style | null;
  own: string;
  connect: Connect;
  /** Separate logins (`--isolated-auth`). */
  separate: boolean;
  /** An OMH bot template id, "" for none. */
  template: string;
}

/** The steps after `bots.create`, in the order they run. `create` (with its `description`) is the bridge's own run. */
export const STEP_IDS = ["picture", "template", "message", "connect"] as const;
export type StepId = (typeof STEP_IDS)[number];
export type Place = Exclude<Connect, "none">;

export type PendingStep =
  | { id: "picture"; face: FaceId }
  | { id: "template"; template: string }
  | { id: "message"; role: string; style: Style | null; own: string }
  | { id: "connect"; place: Place };

const TEMPLATE_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;

/** The steps a spec needs after its bot was made: a picture only when it is not the face the name gets anyway. */
export function stepsOf(spec: BotSpec, nameFace: FaceId): PendingStep[] {
  const out: PendingStep[] = [];
  if (spec.face && spec.face !== nameFace) out.push({ id: "picture", face: spec.face });
  if (spec.template) out.push({ id: "template", template: spec.template });
  if (roleMessage(spec.role, spec.style, spec.own)) out.push({ id: "message", role: oneLine(spec.role), style: spec.style, own: oneLine(spec.own) });
  if (spec.connect !== "none") out.push({ id: "connect", place: spec.connect });
  return out;
}

/** One stored step, checked field by field; anything else is null (dropped). */
export function parseStep(v: unknown): PendingStep | null {
  if (!v || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  switch (o.id) {
    case "picture":
      return isFaceId(o.face) ? { id: "picture", face: o.face } : null;
    case "template":
      return typeof o.template === "string" && TEMPLATE_ID.test(o.template) ? { id: "template", template: o.template } : null;
    case "message": {
      const style = o.style === null || (typeof o.style === "string" && (STYLES as readonly string[]).includes(o.style)) ? (o.style as Style | null) : undefined;
      if (typeof o.role !== "string" || typeof o.own !== "string" || style === undefined) return null;
      return { id: "message", role: oneLine(o.role), style, own: oneLine(o.own) };
    }
    case "connect":
      return typeof o.place === "string" && o.place !== "none" && (CONNECTS as readonly string[]).includes(o.place) ? { id: "connect", place: o.place as Place } : null;
    default:
      return null;
  }
}

// ---- the store: `omher.pendingSteps`, migrated once from New bot's `omher.pendingTemplates` -------------------------

export const PENDING_STEPS_KEY = "omher.pendingSteps";
/** The older store (bot -> template id): read once into the new one, then removed. */
export const OLD_TEMPLATES_KEY = "omher.pendingTemplates";

export type StepStore = Record<string, PendingStep[]>;

/** A raw store (and the old template store, when there is one) as checked steps: each bot's steps once per id. */
export function parseStore(raw: unknown, oldTemplates: unknown = null): StepStore {
  const out: StepStore = {};
  const add = (bot: string, step: PendingStep | null) => {
    if (!step) return;
    const list = (out[bot] ??= []);
    if (!list.some((s) => s.id === step.id)) list.push(step);
  };
  if (raw && typeof raw === "object" && !Array.isArray(raw))
    for (const [bot, steps] of Object.entries(raw)) if (Array.isArray(steps)) for (const s of steps) add(bot, parseStep(s));
  if (oldTemplates && typeof oldTemplates === "object" && !Array.isArray(oldTemplates))
    for (const [bot, template] of Object.entries(oldTemplates)) add(bot, parseStep({ id: "template", template }));
  for (const bot of Object.keys(out)) if (!out[bot].length) delete out[bot];
  return out;
}

const json = (s: string | null): unknown => {
  try {
    return s ? JSON.parse(s) : null;
  } catch {
    return null;
  }
};

export function readSteps(): StepStore {
  try {
    const old = localStorage.getItem(OLD_TEMPLATES_KEY);
    const all = parseStore(json(localStorage.getItem(PENDING_STEPS_KEY)), json(old));
    if (old !== null) {
      writeSteps(all);
      localStorage.removeItem(OLD_TEMPLATES_KEY);
    }
    return all;
  } catch {
    return {};
  }
}

function writeSteps(all: StepStore): void {
  try {
    localStorage.setItem(PENDING_STEPS_KEY, JSON.stringify(all));
  } catch {
    /* storage refused: the page simply offers nothing later */
  }
  if (typeof window !== "undefined") window.dispatchEvent(new Event(STEPS_EVENT));
}

/** Fired on this window after the store changed, so an open bot page shows it. */
export const STEPS_EVENT = "omher:pending-steps";

export function pendingSteps(bot: string): PendingStep[] {
  return readSteps()[bot] ?? [];
}

/** Write `step` down for `bot`, in place of a step of the same id. */
export function addPendingStep(bot: string, step: PendingStep): void {
  const all = readSteps();
  all[bot] = [...(all[bot] ?? []).filter((s) => s.id !== step.id), step];
  writeSteps(all);
}

export function clearPendingStep(bot: string, id: StepId): void {
  const all = readSteps();
  const rest = (all[bot] ?? []).filter((s) => s.id !== id);
  if (rest.length) all[bot] = rest;
  else delete all[bot];
  writeSteps(all);
}

/** Every step of `bot` (a deleted bot). */
export function forgetBot(bot: string): void {
  const all = readSteps();
  if (!(bot in all)) return;
  delete all[bot];
  writeSteps(all);
}

// ---- the bot page's edits: one message each, fixed sentences with the person's line quoted -------------------------

/** Change role: the bot writes it into its SOUL.md and sets its Hermes profile description itself, with Hermes' own
 *  `hermes profile describe <bot> --text` (Hermes 0.23.5); omher runs neither. */
export function roleChangeMessage(bot: string, role: string): string {
  const r = oneLine(role);
  if (!r || !PROFILE_NAME.test(bot)) return "";
  return (
    `Your role is now: ${quoted(r)}. Update your SOUL.md with your own tools, and set your Hermes profile description ` +
    `to the same line with Hermes' own \`hermes profile describe ${bot} --text\` command.`
  );
}

/** Change speech style: the bot writes it into its SOUL.md itself. */
export function styleChangeMessage(style: Style | null, own = ""): string {
  const o = oneLine(own);
  const line = style && style !== "own" ? STYLE_LINE[style] : style === "own" && o ? quoted(o) : "";
  if (!line) return "";
  return `Speak in this style from now on: ${line}. Update your SOUL.md with your own tools.`;
}

// ---- Delete bot: the typed name -------------------------------------------------------------------------------------

/** Whether what the person typed is the bot's profile name exactly: no trimming, no case folding, no Unicode
 *  normalising (a lookalike letter is another name). The bridge checks the same text again. */
export function confirmMatches(typed: string, name: string): boolean {
  return typed.length > 0 && typed === name;
}

/** Why Delete bot is not offered or cannot run now, or null: never `default` (Hermes' main profile), never a bot on
 *  another computer (rule 31), never in remote-only mode (rule 47), never while omher runs a turn for it. */
export type DeleteBlock = "default" | "remote_bot" | "server" | "working";

export function deleteBlock(bot: { name: string; is_default: boolean; host?: unknown }, opts: { server: boolean; working: boolean }): DeleteBlock | null {
  if (bot.is_default || bot.name === "default") return "default";
  if (bot.host || bot.name.includes(":")) return "remote_bot";
  if (opts.server) return "server";
  if (opts.working) return "working";
  return null;
}
