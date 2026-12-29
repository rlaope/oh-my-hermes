import { esc } from "./art.js"
import { toolSummary } from "./activity.js"
import { dictating } from "./dictation.js"

// A hint is private to one live turn. It is never part of a message, a saved
// draft, or a session snapshot. A connection or tab change invalidates it.
const hints = new WeakMap()
export const clearPrompt = c => hints.delete(c)

function safe(text) {
  if (typeof text !== "string" || /[\p{C}\u2028\u2029]/u.test(text)) return ""
  const line = text.trim()
  // Desktop also expands $skill within prose. A later catalog refresh must
  // not turn an apparently ordinary hint into a command on Enter.
  if (/^[!/$]|(?:^|\s)\$[\p{L}\p{N}_]/u.test(line) || [...line].length > 120) return ""
  return line
}

function nextStep(text) {
  // Trust only an explicit next-step label in prose, never code examples.
  let fence = "", heading = false
  for (const line of text.split("\n")) {
    const trimmed = line.trim()
    const marker = trimmed.match(/^(`{3,}|~{3,})/)?.[0]
    if (marker && !fence) { fence = marker; continue }
    if (fence) {
      if (marker?.startsWith(fence) && marker === trimmed) fence = ""
      continue
    }
    if (!trimmed) continue
    const label = trimmed.replace(/^#{1,6}\s+/, "").replaceAll("**", "")
    const match = label.match(/^(?:next steps?|다음 단계|다음 작업)\s*(?:[:：]\s*(.*))?$/i)
    const item = match?.[1] || (heading && label.match(/^(?:[-*]|1[.)])\s+(.+)$/)?.[1])
    if (item) return safe(item)
    heading = !!match
  }
  return ""
}

function localHint(c) {
  const last = c.messages.at(-1)
  const answer = last?.role === "assistant" ? last.text : ""
  const user = c.messages.findLast(m => m.role === "user")
  const ko = /[가-힣]/.test(user?.text || answer)
  const { dag, todos = [] } = c.tasks
  if (dag?.status === "paused") return ko ? "일시 중지된 DAG를 이어서 진행해 주세요" : "Resume the paused DAG"
  if (dag?.status === "blocked") return ko ? "DAG가 막힌 원인과 해결 방법을 알려주세요" : "Explain what blocked the DAG and how to resolve it"
  const todo = todos.find(t => t.status === "in_progress") || todos.find(t => t.status === "pending")
  const step = safe(todo?.content) || nextStep(answer)
  if (step) return safe(ko ? "다음 단계를 진행해 주세요 · " + step : "Continue with the next step — " + step) || step
  // Only this turn's observed file changes and test failures count. Do not
  // turn arbitrary output, a command, or the assistant's claims into input.
  let changed = false, tested = false
  for (let i = c.messages.length - 1; i >= (c.turnStart ?? 0); i--) {
    const row = c.messages[i]
    if (row.role === "user" || row.history) break
    if (row.role !== "tool") continue
    const { name, phase, action, result } = toolSummary(row, c.info.cwd)
    if (action.glyph === "term" && /(?:^|\s)(?:pytest|unittest|(?:npm|pnpm|cargo|go) test)(?:\s|$)/.test(action.subject)) {
      if (!tested && phase === "failed") return ko ? "실패한 테스트의 원인을 찾아 수정하고 다시 실행해 주세요" : "Find the cause of the test failure, fix it and rerun the tests"
      if (phase === "done") tested = true
    }
    if (phase === "done" && !result.no_change && ["write_file", "edit_file", "patch"].includes(name)) {
      changed = true
      break
    }
  }
  if (!changed) return ""
  if (tested) return ko ? "변경 사항에서 놓친 예외 케이스를 검토해 주세요" : "Review the changes for missed edge cases"
  return ko ? "변경 사항을 검토하고 관련 테스트를 실행해 주세요" : "Review the changes and run the relevant tests"
}

function blocked(c) {
  return c.running || c.interruption || c.readOnly || c.gap || c.decisions.length || c.pasting || c.activeAgents.size ||
    ["active", "armed", "running", "waiting"].includes(c.tasks.persistent?.status)
}

export function offerPrompt(s, c, p) {
  clearPrompt(c)
  if (c !== s.c || !c.id || s.promptHints === false || p.prompt_hints !== true || blocked(c) || dictating() ||
      (!c.pending && (c.draft || c.files.length)) || p.error || p.partial || p.paused ||
      (p.status && p.status !== "complete")) return
  const text = safe(p.next_prompt) || localHint(c)
  if (text) hints.set(c, { text, epoch: s.epoch, profile: s.profile, id: c.stored })
}

export function activePrompt(s) {
  const c = s.c, offer = hints.get(c)
  if (!offer) return ""
  if (s.promptHints === false || !s.connected || s.offline || s.restoring || s.updating ||
      offer.epoch !== s.epoch || offer.profile !== s.profile || offer.id !== c.stored || blocked(c) ||
      (!c.pending && (c.draft || c.files.length)) || dictating()) {
    clearPrompt(c)
    return ""
  }
  if (s.menu || s.page || s.modal || s.busy || c.pending) return ""
  return offer.text
}

export function promptMarkup(text) {
  return '<span class="nextPrompt"><span>' + esc(text) + '</span><kbd>Tab</kbd></span>'
}

export function promptKey(s, e, edit, fit) {
  if (e.target?.id !== "draft" || e.target.value || e.isComposing || e.keyCode === 229 ||
      e.altKey || e.metaKey || e.ctrlKey || e.shiftKey || !["Tab", "Escape"].includes(e.key)) return false
  const text = activePrompt(s)
  if (!text) return false
  e.preventDefault()
  if (!e.repeat) {
    clearPrompt(s.c)
    if (e.key === "Tab") edit(text)
    else fit()
  }
  return true
}
