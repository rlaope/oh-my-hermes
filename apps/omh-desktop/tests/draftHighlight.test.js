import test from "node:test"
import assert from "node:assert/strict"
import { getEventListeners } from "node:events"
import { syncDraftHighlight } from "../ui/draftHighlight.js"

function editor() {
  const mirror = {
    classList: { contains: name => name === "draftHighlight" },
    innerHTML: "",
    get firstChild() { return !!this.innerHTML },
    replaceChildren() { this.innerHTML = "" },
  }
  const field = Object.assign(new EventTarget(), {
    previousElementSibling: mirror, value: "$review 한글\n", scrollTop: 42, scrollLeft: 0,
    selectionStart: 8, selectionEnd: 10,
  })
  return { field, mirror }
}

test("a highlighted draft follows native scrolling and leaves text and selection intact", () => {
  const { field, mirror } = editor()
  const html = '<span class="skillToken">$review</span> 한글\n'
  syncDraftHighlight(field, html)
  assert.equal(mirror.innerHTML, html + "\u200b")
  assert.equal(mirror.scrollTop, 42)
  syncDraftHighlight(field, html)
  assert.equal(getEventListeners(field, "scroll").length, 1)
  field.scrollTop = 72
  field.scrollLeft = 3
  field.dispatchEvent(new Event("scroll"))
  assert.deepEqual([mirror.scrollTop, mirror.scrollLeft], [72, 3])
  assert.equal(field.value, "$review 한글\n")
  assert.deepEqual([field.selectionStart, field.selectionEnd], [8, 10])
})

test("composition or a plain draft restores native text until a new match", () => {
  const { field, mirror } = editor()
  syncDraftHighlight(field, "")
  assert.equal(getEventListeners(field, "scroll").length, 0)
  syncDraftHighlight(field, '<span class="skillToken">$review</span> 한글\n')
  syncDraftHighlight(field, "")
  assert.equal(mirror.innerHTML, "")
  assert.equal(getEventListeners(field, "scroll").length, 0)
  field.value = "/dag 테스트"
  const html = '<span class="commandToken">/dag</span> 테스트'
  syncDraftHighlight(field, html)
  assert.equal(mirror.innerHTML, html)
  assert.equal(getEventListeners(field, "scroll").length, 1)
})
