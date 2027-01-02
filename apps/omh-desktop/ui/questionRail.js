// A dot for each question, down the left edge of the chat. It shows where you are and takes you to any of them.
import { esc } from "./art.js"
import { historyWorkflow } from "./render.js"

const MOST = 100
// A pasted log can be huge, and only its start is ever shown.
const plain = text => String(text || "").slice(0, 1200).replace(/```[\s\S]*?(```|$)/g, " ").replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
  .replace(/^[\s>#*+-]+/gm, "").replace(/[*`|]+/g, "").replace(/\s+/g, " ").trim()

export function questions(c) {
  const found = []
  c.messages.forEach((row, index) => {
    if (row.role !== "user" || ["auto_continue", "failed_turn"].includes(row.display_kind)) return
    const workflow = row.history && historyWorkflow(row.text, row.display_kind)
    const text = workflow ? workflow.prompt : row.text
    if (typeof text === "string" && text.trim()) found.push({ index, text })
  })
  return found
}

export function questionRail(c) {
  // Always drawn, so the chat and the composer keep their nodes when the first dots appear.
  const found = questions(c), all = found.length > 1 ? found : []
  const from = Math.max(0, all.length - MOST)
  return '<div class="questionRail" role="navigation" aria-label="Questions in this chat">' + all.slice(from).map(({ index, text }, i) =>
    '<button type="button" tabindex="-1" data-patch-key="question-' + index + '" data-question-jump="' + index +
    '" aria-label="' + esc("Question " + (from + i + 1) + " of " + all.length + ": " + plain(text).slice(0, 80)) + '"></button>'
  ).join("") + "</div>"
}

export function questionCard(c, index) {
  const all = questions(c), at = all.findIndex(question => question.index === index)
  if (at < 0) return ""
  const turn = c.messages.slice(index + 1, all[at + 1]?.index)
  const answer = turn.findLast(row => row.role === "assistant" && !row.display_kind && row.text?.trim())
  const stamp = c.messages[index].timestamp
  const date = new Date(stamp < 1e11 ? stamp * 1000 : stamp)
  return "<strong>" + esc(plain(all[at].text).slice(0, 160)) + "</strong>" +
    (answer ? "<p>" + esc(plain(answer.text).slice(0, 260)) + "</p>" : "") +
    "<footer><span>" + (at + 1) + "/" + all.length + "</span>" + (stamp > 0 && !isNaN(date) ? "<time>" +
      esc(date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })) + "</time>" : "") + "</footer>"
}

export function attachQuestionRail(app, { chat, show, still }) {
  const card = document.getElementById?.("questionCard")
  let frame = 0, timer = 0, owner = null
  const dots = () => [...app.querySelectorAll("[data-question-jump]")]
  const row = index => app.querySelector('.threadCanvas [data-question="' + index + '"]')
  const hide = () => { clearTimeout(timer); if (card) card.hidden = true }
  function sync() {
    frame = 0
    const scroller = app.querySelector(".content"), all = dots()
    if (!scroller || !all.length) return hide()
    const box = scroller.getBoundingClientRect(), line = box.top + box.height * .35
    const end = scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop < 8
    let current = all.at(-1)
    // A question folded away above the page has no row, so the first drawn one below the line decides.
    if (!end) {
      const rows = new Map([...scroller.querySelectorAll("[data-question]")].map(el => [el.dataset.question, el]))
      const drawn = all.filter(dot => rows.has(dot.dataset.questionJump))
      current = drawn.findLast(dot => rows.get(dot.dataset.questionJump).getBoundingClientRect().top <= line) || drawn[0] || current
    }
    for (const dot of all) {
      dot.tabIndex = dot === current ? 0 : -1
      if (dot === current) dot.setAttribute("aria-current", "true")
      else dot.removeAttribute("aria-current")
    }
  }
  const later = () => {
    // The card belongs to the chat it was opened in.
    if (owner !== chat()) { owner = chat(); hide() }
    if (app.querySelector?.("[data-question-jump]")) frame ||= requestAnimationFrame(sync)
    else hide()
  }
  function preview(dot) {
    clearTimeout(timer)
    const html = card && questionCard(chat(), +dot.dataset.questionJump)
    if (!html || !dot.isConnected) return hide()
    card.innerHTML = html
    card.hidden = false
    const at = dot.getBoundingClientRect()
    card.style.left = Math.round(at.right + 10) + "px"
    card.style.top = Math.round(Math.max(12, Math.min(innerHeight - card.offsetHeight - 12, at.top + at.height / 2 - card.offsetHeight / 2))) + "px"
  }
  function jump(index) {
    hide()
    if (!row(index)) show()
    const target = row(index), scroller = app.querySelector(".content")
    if (!target || !scroller) return
    scroller.scrollTo({ top: scroller.scrollTop + target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 24,
      behavior: still() ? "auto" : "smooth" })
  }
  const dotOf = event => event.target.closest?.("[data-question-jump]")
  app.addEventListener("click", event => { const dot = dotOf(event); if (dot) jump(+dot.dataset.questionJump) })
  app.addEventListener("pointerover", event => {
    const dot = dotOf(event)
    clearTimeout(timer)
    if (dot) timer = setTimeout(() => preview(dot), card?.hidden ? 90 : 0)
    else if (card && !card.hidden) timer = setTimeout(hide, 120)
  })
  app.addEventListener("pointerleave", hide)
  app.addEventListener("focusin", event => { const dot = dotOf(event); if (dot?.matches(":focus-visible")) preview(dot) })
  app.addEventListener("focusout", event => { if (dotOf(event)) hide() })
  app.addEventListener("keydown", event => {
    const dot = dotOf(event), step = { ArrowUp: -1, ArrowDown: 1 }[event.key]
    if (!dot || !step) return
    event.preventDefault()
    const all = dots()
    all[all.indexOf(dot) + step]?.focus()
  })
  app.addEventListener("scroll", event => { if (event.target.matches?.(".content")) { hide(); later() } }, { capture: true, passive: true })
  return { sync: later }
}
