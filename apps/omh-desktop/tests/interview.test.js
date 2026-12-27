import test from "node:test"
import assert from "node:assert/strict"
import { interview, interviewInput, interviewAnswers } from "../ui/interview.js"

function picker(question) {
  const card = {
    request_id: "request",
    questions: [{ qid: "first", question: "What?", choices: ["a", "b"], ...question }],
  }
  const custom = { type: "text", value: "" }
  const buttons = [0, 1].map((i) => ({
    type: question.multi_select ? "checkbox" : "radio",
    checked: false,
    value: String(i),
  }))
  const group = {
    querySelectorAll: () => buttons.filter((b) => b.checked),
    querySelector: (s) => (s === "input[type=text]" ? custom : buttons.find((b) => b.checked)),
  }
  const edit = (input, key = card.request_id) =>
    interviewInput(card, {
      ...input,
      dataset: { question: "0" },
      closest: (selector) => (selector === "fieldset" ? group : { dataset: { key } }),
    })
  return { card, custom, buttons, edit }
}

test("multi-select keeps checked choices together with typed Korean through repaints", () => {
  const { card, buttons, custom, edit } = picker({ multi_select: true })
  buttons[0].checked = true
  buttons[1].checked = true
  edit(buttons[1])
  custom.value = "추가 항목"
  edit(custom)
  assert.deepEqual(interviewAnswers(card).first, ["a", "b", "추가 항목"])
  const html = interview(card)
  assert.match(html, /value="추가 항목"/)
  assert.equal(html.match(/ checked/g).length, 2)
  buttons[1].checked = false
  edit(buttons[1])
  assert.deepEqual(interviewAnswers(card).first, ["a", "추가 항목"])
})

test("single select and directly typed answers replace each other", () => {
  const { card, buttons, custom, edit } = picker({})
  buttons[0].checked = true
  edit(buttons[0])
  custom.value = "직접 입력"
  edit(custom)
  assert.equal(buttons[0].checked, false)
  assert.equal(interviewAnswers(card).first, "직접 입력")
  buttons[1].checked = true
  edit(buttons[1])
  assert.equal(custom.value, "")
  assert.equal(interviewAnswers(card).first, "b")
})

test("stale input never crosses request IDs, skipped locks stay immutable, unanswered questions are focused", () => {
  const { card, custom, edit } = picker({ choices: [] })
  custom.value = "private"
  edit(custom, "old")
  let missing = -1
  assert.throws(() => interviewAnswers(card, (i) => (missing = i)), /question 1/)
  assert.equal(missing, 0)
  assert.doesNotMatch(interview(card), /private/)
  card.questions.push({ qid: "two", question: "Second", locked: null })
  edit(custom)
  assert.deepEqual({ ...interviewAnswers(card) }, { first: "private" })
  assert.match(interview(card), /Skip all/)
})

test("closed answers have no free input, choice descriptions and recommendation labels are display only", () => {
  const label = "Local — <script> (Recommended)"
  const { card, buttons, edit } = picker({ choices: [label], omh_closed_choices: true })
  buttons[0].checked = true
  edit(buttons[0])
  const html = interview(card)
  assert.match(html, /recommended/)
  assert.match(html, /&lt;script&gt;/)
  assert.doesNotMatch(html, /type="text"|<script>/)
  assert.equal(interviewAnswers(card).first, label)
})
