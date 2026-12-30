import { btn, esc, icon } from "./art.js"

// Answers live only on the pending card, never on the current thread or disk.
function draft(card, index) {
  card.replies ??= []
  return (card.replies[index] ??= { picked: [], text: "" })
}

export function interviewInput(card, field) {
  const root = field.closest(".interview")
  if (!card || root?.dataset.key !== String(card.request_id) || card.sending) return
  const i = Number(field.dataset.question)
  const q = card.questions[i]
  if (!q || Object.hasOwn(q, "locked")) return
  const state = draft(card, i)
  const group = field.closest("fieldset")
  if (field.type === "text") {
    state.text = field.value
    if (!q.multi_select && state.text.trim()) {
      state.picked = []
      const radio = group.querySelector("input:checked")
      if (radio) radio.checked = false
    }
  } else {
    state.picked = Array.from(group.querySelectorAll("input:checked"), (el) => Number(el.value))
    if (!q.multi_select && state.picked.length) {
      state.text = ""
      const input = group.querySelector("input[type=text]")
      if (input) input.value = ""
    }
  }
}

export function interviewAnswers(card, focus = (index) => {}) {
  const answers = Object.create(null)
  for (const [i, q] of card.questions.entries()) {
    if (Object.hasOwn(q, "locked")) continue
    const { picked, text } = draft(card, i)
    const values = picked.map((n) => q.choices[n])
    if (!q.omh_closed_choices && text.trim()) values.push(text.trim())
    if (!values.length) {
      focus(i)
      throw Error("Answer question " + (i + 1) + " before replying.")
    }
    answers[q.qid] = q.multi_select ? [...new Set(values)] : values[0]
  }
  return answers
}

function optionLabel(choice) {
  const label = choice.replace(/\s*\(Recommended\)\s*$/i, "")
  const [title, ...detail] = label.split(" — ")
  return (
    "<span>" +
    esc(title || choice) +
    (label !== choice ? '<small class="recommended">Recommended</small>' : "") +
    (detail.length ? '<small class="optionDescription">' + esc(detail.join(" — ")) + "</small>" : "") +
    "</span>"
  )
}

function question(card, q, i) {
  const state = draft(card, i)
  const lead = card.questions.length > 1 ? '<span class="questionIndex">' + (i + 1) + "</span>" : ""
  const legend =
    "<legend>" +
    lead +
    esc(q.question) +
    (q.multi_select ? "<small>Choose any that apply</small>" : "") +
    "</legend>"
  const opts = (q.choices || [])
    .map(
      (value, n) =>
        '<label><input type="' +
        (q.multi_select ? "checkbox" : "radio") +
        '" id="option-' +
        i +
        "-" +
        n +
        '" data-question="' +
        i +
        '" name="q' +
        i +
        '" value="' +
        n +
        '"' +
        (state.picked.includes(n) ? " checked" : "") +
        ">" +
        optionLabel(value) +
        "</label>",
    )
    .join("")
  const placeholder = q.choices?.length
    ? q.multi_select
      ? "Add a custom answer"
      : "Or type your answer"
    : "Your answer"
  const other = q.omh_closed_choices
    ? ""
    : '<input id="other-' +
      i +
      '" data-question="' +
      i +
      '" type="text" value="' +
      esc(state.text) +
      '" aria-label="' +
      placeholder +
      '" placeholder="' +
      placeholder +
      '">'
  return (
    '<fieldset id="q' +
    i +
    '">' +
    legend +
    (Object.hasOwn(q, "locked")
      ? "<small>" + (q.locked == null ? "Skipped" : "Already answered") + "</small>"
      : opts + other) +
    "</fieldset>"
  )
}

export function interview(card) {
  const count = card.questions.length
  return (
    '<section class="decision interview" data-key="' +
    esc(card.request_id) +
    '" aria-label="Questions from Hermes"><div class="interviewBody scroll">' +
    card.questions.map((q, i) => question(card, q, i)).join("") +
    '</div><div class="row interviewFooter">' +
    icon("chat") +
    "<small>" +
    count +
    (count === 1 ? " question" : " questions") +
    "</small>" +
    btn(
      "decision:skip",
      count === 1 ? "Skip" : "Skip all",
      "end",
      "Decline this interview request",
      card.sending,
    ) +
    btn("decision", "Reply", "primary", "Send answers (⌘ Enter)", card.sending) +
    "</div></section>"
  )
}
