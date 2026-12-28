import test from "node:test"
import assert from "node:assert/strict"
import { activePrompt, clearPrompt, offerPrompt, promptKey, promptMarkup } from "../ui/nextPrompt.js"
import { conversation, observe } from "../ui/state.js"
import { syncDraftHighlight } from "../ui/draftHighlight.js"

function live(user = "Review my workspace") {
  const c = conversation({ session_id: "live", stored_id: "saved", history: [{ role: "user", text: user }] })
  observe(c, "message.start", { admission_id: "new" })
  return { c, connected: true, epoch: 7, profile: "work", promptHints: true }
}
function finish(s, payload = {}) {
  const p = { admission_id: "new", text: "Done", prompt_hints: true, ...payload }
  if (observe(s.c, "message.complete", p)) offerPrompt(s, s.c, p)
  return activePrompt(s)
}
const key = (overrides = {}) => ({ target: { id: "draft", value: "" }, key: "Tab", preventDefault() {}, ...overrides })

test("the inert ghost escapes content, uses a small Tab hint and never populates the saved draft", () => {
  const s = live()
  const text = finish(s, { next_prompt: "Review <output> & compare it" })
  const mirror = { classList: { contains: v => v === "draftHighlight" } }
  const editor = Object.assign(new EventTarget(), { value: "", previousElementSibling: mirror })
  syncDraftHighlight(editor, promptMarkup(text))
  assert.match(mirror.innerHTML, /class="nextPrompt".*Review &lt;output&gt; &amp; compare it.*<kbd>Tab<\/kbd>/)
  assert.equal(editor.value, "")
  assert.equal(s.c.draft, "")
  assert.doesNotMatch(JSON.stringify(s.c), /Review <output>/)
})

test("plain Tab inserts once, Escape only dismisses, Enter and modified keys do not consume the hint", () => {
  const s = live()
  const inserted = []
  const edit = text => inserted.push(text)
  const hint = finish(s, { next_prompt: "Run the check" })
  for (const event of [{ key: "Enter" }, { key: "ArrowRight" }, { metaKey: true }, { shiftKey: true },
    { isComposing: true }, { keyCode: 229 }, { target: { id: "answer" } }, { target: { id: "draft", value: "/" } }]) {
    assert.equal(promptKey(s, key(event), edit), false)
    assert.equal(activePrompt(s), hint)
  }
  assert.equal(promptKey(s, key(), edit), true)
  assert.deepEqual(inserted, [hint])
  assert.equal(promptKey(s, key(), edit), false)
  offerPrompt(s, s.c, { prompt_hints: true, next_prompt: hint })
  let refit = false
  assert.equal(promptKey(s, key({ key: "Escape" }), edit, () => { refit = true }), true)
  assert.ok(refit)
  assert.equal(activePrompt(s), "")
  assert.deepEqual(inserted, [hint])
})

test("a new session or connection cannot borrow another chat's suggestion", () => {
  for (const mutate of [s => s.epoch++, s => { s.profile = "other" }, s => { s.c.stored = "other" },
    s => { s.c = conversation({ session_id: "another" }) }, s => { s.offline = true }, s => { s.restoring = true }]) {
    const s = live()
    assert.equal(finish(s, { next_prompt: "Live only" }), "Live only")
    mutate(s)
    assert.equal(activePrompt(s), "")
  }
  const s = live()
  const other = live()
  offerPrompt(s, other.c, { prompt_hints: true, next_prompt: "From another tab" })
  assert.equal(activePrompt(other), "")
})

test("only a successful, idle, writable conversation without drafts and decisions is eligible", () => {
  for (const data of [{ partial: true }, { status: "interrupted" }, { admission_id: "old" }, { paused: true },
    { error: "Oops" }, { prompt_hints: false }]) {
    assert.equal(finish(live(), { next_prompt: "No thanks", ...data }), "")
  }
  for (const data of [{ decisions: [{}] }, { draft: "draft" }, { files: ["a.png"] }, { readOnly: true }, { gap: true },
    { tasks: { persistent: { status: "waiting" } } }, { activeAgents: new Set(["a"]) }]) {
    const s = live()
    Object.assign(s.c, data)
    assert.equal(finish(s, { next_prompt: "No thanks" }), "")
  }
  const s = live()
  s.promptHints = false
  assert.equal(finish(s, { next_prompt: "Disabled" }), "")
})

test("slash, dollar and shell actions cannot be smuggled in a suggestion", () => {
  for (const text of ["/dag go", "  !echo", "$docs", "Review $skill next", "a\nb", "text\u202ejump", "a".repeat(121)]) {
    assert.equal(finish(live(), { next_prompt: text }), "")
  }
  const s = live()
  finish(s, { next_prompt: "Hidden while picking" })
  s.menu = "slash"
  assert.equal(promptKey(s, key(), assert.fail), false)
  clearPrompt(s.c)
  s.menu = ""
  assert.equal(activePrompt(s), "")
})

test("local hints use this chat's language, actionable tasks, explicit next steps and real tool outcomes", () => {
  const korean = live("코드 검토해 주세요")
  korean.c.tasks.todos = [{ status: "completed", content: "테스트" }, { status: "pending", content: "빌드 검증" }]
  assert.match(finish(korean), /다음 단계.*빌드 검증/)
  const dag = live()
  dag.c.tasks.dag = { status: "blocked" }
  assert.match(finish(dag), /blocked the DAG/)
  assert.match(finish(live(), { text: "Done\n### Next steps\n1. Review the changed files" }), /Review the changed files/)
  assert.equal(finish(live(), { text: "Example\n```\nNext step: Not a real task\n```" }), "")
  assert.equal(finish(live()), "")
  const files = live()
  observe(files.c, "tool.complete", { name: "edit_file", result: { success: true } })
  assert.match(finish(files), /run the relevant tests/)
  const failed = live("작업해 주세요")
  observe(failed.c, "tool.complete", { name: "terminal", args: { command: "uv run pytest -q" }, result: { exit_code: 1 } })
  assert.match(finish(failed), /실패한 테스트/)
  const refused = live()
  observe(refused.c, "tool.complete", { name: "write_file", result: { success: false } })
  assert.equal(finish(refused), "")
  const unchanged = live()
  observe(unchanged.c, "tool.complete", { name: "patch", result: { success: true, no_change: true } })
  assert.equal(finish(unchanged), "")
})
