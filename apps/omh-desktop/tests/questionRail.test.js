import test from "node:test"
import assert from "node:assert/strict"
import { questionCard, questionRail, questions } from "../ui/questionRail.js"
import { transcript } from "../ui/render.js"
import { conversation } from "../ui/state.js"

const chat = rows => Object.assign(conversation({}), { messages: rows })
const ask = (text, extra) => ({ role: "user", text, ...extra })
const say = (text, extra) => ({ role: "assistant", text, ...extra })
const rows = [ask("What is left?", { timestamp: 1798800000 }), say("Checking."), { role: "tool", name: "terminal", args: "{}", text: "ok" },
  say("**Two** things: `a` and [b](https://x.y).\n```\nsecret code\n```"), ask("Retry", { display_kind: "auto_continue" }),
  ask("<b>Next</b>"), say("The turn failed.", { display_kind: "failed_turn" })]

test("the rail has one dot per question the owner asked, tied to its row in the chat", () => {
  const c = chat(rows)
  assert.deepEqual(questions(c).map(q => q.index), [0, 5])
  const html = questionRail(c)
  assert.equal(html.match(/<button/g).length, 2)
  assert.match(html, /aria-label="Question 2 of 2: &lt;b&gt;Next&lt;\/b&gt;"/)
  for (const { index } of questions(c)) assert.match(transcript(c), new RegExp('data-question="' + index + '"'))
  assert.match(questionRail(chat(rows.slice(0, 4))), /^<div [^>]*><\/div>$/)
})

test("a card shows the question, the last answer as plain text, the place and the date", () => {
  const html = questionCard(chat(rows), 0)
  assert.match(html, /<strong>What is left\?<\/strong><p>Two things: a and b\.<\/p>/)
  assert.match(html, /<span>1\/2<\/span><time>.*2027/)
  const next = questionCard(chat(rows), 5)
  assert.match(next, /&lt;b&gt;Next/)
  assert.doesNotMatch(next, /<p>|<time>|failed/)
  assert.equal(questionCard(chat(rows), 99), "")
})

test("a very long chat keeps the newest hundred dots and their real numbers", () => {
  const html = questionRail(chat(Array.from({ length: 130 }, (_, i) => ask("Q" + i))))
  assert.equal(html.match(/<button/g).length, 100)
  assert.match(html, /Question 31 of 130: Q30/)
})

test("pasted logs do not slow the rail down", () => {
  const c = chat(Array.from({ length: 100 }, () => ask("[32m ok [0m line\n".repeat(1500))))
  const began = performance.now()
  questionRail(c)
  assert.ok(performance.now() - began < 100)
})
