// The one table of tool verbs: the step list's past tense (`act`) and the running line's (`live`) come from the same
// row, so a tool is never named in one and raw in the other. A tool not listed reads as its own name with underscores
// spaced, in both. A computer_use step reads as computerSteps.ts words it, a browser step as browserSteps.ts does.
import { t, type Key } from "../../i18n";

const VERBS: Record<string, { act: Key; live: Key }> = {
  terminal: { act: "act.ran", live: "live.running" },
  read_file: { act: "act.read", live: "live.reading" },
  search_files: { act: "act.searched", live: "live.searching" },
  web_search: { act: "act.searchedWeb", live: "live.searchingWeb" },
  web_extract: { act: "act.read", live: "live.reading" },
  write_file: { act: "act.edited", live: "live.editing" },
  patch: { act: "act.edited", live: "live.editing" },
  lsp_rename: { act: "act.renamed", live: "live.renaming" },
  delegate_task: { act: "act.asked", live: "live.asking" },
  skill_view: { act: "act.usedSkill", live: "live.usingSkill" },
  skill_use: { act: "act.usedSkill", live: "live.usingSkill" },
  browser_navigate: { act: "act.opened", live: "live.opening" },
  browser_cdp: { act: "act.br.cdp", live: "live.br.cdp" },
  message_agent: { act: "act.messaged", live: "live.messaging" },
  vision_analyze: { act: "act.vision", live: "live.vision" },
  omh_remember: { act: "act.remembered", live: "live.remembering" },
  omh_memory: { act: "act.remembered", live: "live.remembering" },
  memory: { act: "act.remembered", live: "live.remembering" },
  clarify: { act: "act.clarified", live: "live.clarifying" },
  todo: { act: "act.todo", live: "live.todo" },
  todo_list: { act: "act.todo", live: "live.todo" },
  process_manage: { act: "act.process", live: "live.process" },
  execute_code: { act: "act.code", live: "live.code" },
  image_generate: { act: "act.image", live: "live.image" },
};

const spaced = (name: string) => name.replace(/_/g, " ");

/** The step list's verb ("Ran", "Analyzed image"); an unknown tool's own name, underscores spaced. */
export const stepVerb = (name: string) => (VERBS[name] ? t(VERBS[name].act) : spaced(name));

/** The running line's verb ("Running", "Analyzing image"); an unknown tool's own name, underscores spaced. */
export const liveVerb = (name: string) => (VERBS[name] ? t(VERBS[name].live) : spaced(name));
