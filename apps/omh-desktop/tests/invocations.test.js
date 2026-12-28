import assert from "node:assert/strict"
import test from "node:test"
import { commandCatalog, highlight, insertSuggestion, invocation, suggestions, suggestionMenu } from "../ui/invocations.js"

const catalog = commandCatalog({ commands: ["docs","debug","one","two","three","four","five","six","home","123"]
  .map(name => ({name:"/"+name, skill:true, description:"<guide>"})) })

test("color only recognized tokens in the draft and transcript, never interpolate HTML", () => {
  assert.equal(highlight("Use $docs <image>", catalog), 'Use <span class="skillToken">$docs</span> &lt;image&gt;')
  assert.equal(highlight("/docs <tag>", catalog), '<span class="skillToken">/docs</span> &lt;tag&gt;')
  assert.equal(highlight("/dag compare guides", catalog), '<span class="commandToken">/dag</span> compare guides')
  for (const text of ["`$docs`", "$HOME", "$123", "$docs/file", "see /docs", "https://docs", "file$debug", "$unknown", "a/docs"]) {
    assert.equal(highlight(text, catalog), "", text)
    assert.deepEqual(invocation(text,catalog),{text,skill:false})
  }
})

test("map a known skill invocation to one Hermes skill stack, keep commands and ordinary text intact", () => {
  assert.equal(invocation("$docs Compare $debug changes", catalog).text,"/docs /debug Compare changes")
  assert.equal(invocation("Use $docs now",catalog).text,"/docs Use now")
  assert.equal(invocation("/docs /debug compare",catalog).text,"/docs /debug compare")
  assert.equal(invocation("/dag use $docs",catalog).text,"/dag use $docs")
  assert.throws(() => invocation("$one $two $three $four $five $six",catalog),/five skills/)
})
test("complete in place and keep the cursor before following text", () => {
  const pick = suggestions("Read $do today",8,catalog)
  assert.equal(pick.items[0].name,"docs")
  assert.deepEqual(insertSuggestion(pick,0), {value:"Read $docs today",caret:11})
  assert.match(suggestionMenu(pick), /role="option".*\$docs.*&lt;guide&gt;/s)
  assert.ok(suggestions("/da",3,catalog).items.some(item => item.name === "dag"))
  assert.equal(suggestions("see /do",7,catalog),null)
  assert.equal(suggestions("code `$do",9,catalog),null)
  assert.ok(suggestions("$",1,catalog).items.every(item => item.skill))
})
