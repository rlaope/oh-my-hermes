import test from "node:test"
import assert from "node:assert/strict"
import { transcript } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"
import { snapshot } from "../ui/share.js"
import { settingsPage } from "../ui/controls.js"

const note = text => ({role:"assistant", text})
const prompt = {role:"user", text:"How is the release going?"}
const tool = {role:"tool", name:"read_file", args:'{"path":"/docs/README.md"}', finished:true, text:"OK"}
const count = html => (html.match(/class="answer progressNote"/g) || []).length

test("compact progress keeps each exact reply and its controls in order", () => {
  const c = conversation({})
  c.id = "local"
  c.messages = [prompt, {...note("가이드를 확인합니다."), row_id:7}, tool, note("Found the command."),
    note("Verifying the build."), {...tool, status:"failed"}, note("The build failed.")]
  const original = structuredClone(c.messages)
  const html = transcript(c)
  assert.equal(count(html), 3)
  assert.match(html, /가이드를 확인합니다\..*copy:1.*upvote:1.*README.md.*Found the command\..*copy:3.*Verifying the build\..*copy:4.*The build failed\..*copy:6/s)
  assert.match(html, /class="answer"><div class="prose"><div>The build failed\./)
  assert.equal((html.match(/data-action="fork"/g) || []).length, 1)
  assert.deepEqual(c.messages, original)
  assert.equal(snapshot("", c.messages).messages.length, 5)
  assert.equal(transcript(c, undefined, false), html.replaceAll("answer progressNote", "answer"))
})

test("the last response, questions, media, code, warnings and side questions stay at full size", () => {
  const c = conversation({})
  c.messages = [prompt, note("First answer"), tool, prompt, note("Proceed?"), note("계속할까요？"),
    note("Check\nDetails"), note("## Heading"), note("x".repeat(241)), note("- a list"),
    {...note("Needs a decision"), display_kind:"clarification"},
    {...note("See picture"), images:["image.png"]}, note("Done"), {role:"notice", text:"Warning"},
    note("After"), {role:"side", question:"Why?", text:"An aside"}, note("Last"), tool]
  const html = transcript(c)
  assert.equal(count(html), 0)
  assert.match(html, /Warning/)
  assert.match(html, /An aside/)
})

test("live streaming stays directly patchable and a reused final answer regains full emphasis", () => {
  const c = conversation({})
  observe(c, "message.start", {turn_id:"t"})
  observe(c, "message.delta", {turn_id:"t", text:"Done."})
  assert.match(transcript(c), /class="answer streaming"><div class="prose">/)
  observe(c, "message.interim", {turn_id:"t", text:"Done.", already_streamed:true})
  assert.equal(count(transcript(c)), 1)
  observe(c, "tool.start", {turn_id:"t", name:"read_file", args:tool.args})
  assert.equal(count(transcript(c)), 1)
  observe(c, "message.complete", {turn_id:"t", text:"Done.", response_reused:true})
  assert.equal(count(transcript(c)), 0)
  assert.equal(c.messages.filter(m => m.text === "Done.").length, 1)
})

test("restored progress respects turn boundaries, even with folded older turns", () => {
  const c = conversation({history:Array.from({length:12}, () => [prompt, note("Reading"), tool, note("Verified")]).flat()})
  assert.equal(count(transcript(c)), 6)
  c.showEarlier = true
  assert.equal(count(transcript(c)), 12)
  assert.match(transcript(c), /copy:47/)
  for (const enabled of [true,false]) {
    const html = settingsPage({page:"general", compactUpdates:enabled, c, env:{}, connection:{}})
    assert.ok(html.includes("Compact progress updates"))
    assert.match(html, new RegExp('data-action="compactUpdates"[^>]*aria-pressed="' + enabled + '"'))
  }
})
