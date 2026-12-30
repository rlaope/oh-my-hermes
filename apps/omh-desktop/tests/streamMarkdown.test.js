import assert from "node:assert/strict"
import test from "node:test"
import { markdown, streamMarkdown, transcript } from "../ui/render.js"
import { rememberCopiedId } from "../ui/serviceLinks.js"

// Keep the identity of each inserted fragment so we can verify a completed
// prefix survives, as well as comparing the full markup after every paint.
function prose() {
  const fragments = []
  return {
    fragments,
    get innerHTML() { return fragments.map(part => part.html).join("") },
    set innerHTML(html) {
      this.replaceChildren()
      this.insertAdjacentHTML("beforeend", html)
    },
    replaceChildren() { fragments.length = 0 },
    get lastElementChild() { return fragments.at(-1) || null },
    insertAdjacentHTML(where, html) {
      assert.equal(where, "beforeend")
      if (html) fragments.push({ html, remove() { fragments.pop() } })
    },
  }
}

test("partial markdown agrees with a fresh render at every character, including incomplete fences", () => {
  const text = [
    "  ", "# Title", "", "A **bold** [link](https://github.com/test) and <text>.",
    "| x | y |", " |---|---| ", "| `a` | b |", ">", "- next", "", "```js", "if (x < 2) {",
    "  print('&')", "}", "```", "", "**after**", "  indented", "`code`", "끝 🙌", "more\r\nlines",
    "another\u2028```raw", "unchanged", "```", "final line", "",
  ].join("\n")
  for (const step of [1, 7, 36]) {
    const block = prose()
    for (let n = 0; n < text.length + step; n += step) {
      const next = text.slice(0, n)
      streamMarkdown(block, next)
      assert.equal(block.innerHTML, markdown(next), "step " + step + " at " + n)
    }
  }
})

test("keep finished nodes and discard stale output on edits, truncation or table continuation", () => {
  const block = prose()
  streamMarkdown(block, "First\nSecond")
  const first = block.fragments[0]
  streamMarkdown(block, "First\nSecond plus **more**\nThird")
  assert.equal(block.fragments[0], first)
  for (const text of ["First\nSecond plus **more**\n", "First", "| A |\nB", "| A |\n| B |", "New\ntext", ""]) {
    streamMarkdown(block, text)
    assert.equal(block.innerHTML, markdown(text))
  }
})

test("newly copied IDs can change badges in earlier lines of a streaming reply", () => {
  const id = "123456789123456789"
  const chat = { messages: [], running: true }
  const block = prose()
  rememberCopiedId(chat, "discord", id)
  chat.messages.push({ role: "user", text: id }, { role: "assistant", text: id + "\nReply", streaming: true })
  transcript(chat)
  streamMarkdown(block, chat.messages[1].text, chat)
  assert.match(block.innerHTML, /data-service="discord"/)
  rememberCopiedId(chat, "telegram", id)
  streamMarkdown(block, chat.messages[1].text + "!", chat)
  assert.doesNotMatch(block.innerHTML, /data-service=/)
})
