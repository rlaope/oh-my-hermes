import test from "node:test"
import assert from "node:assert/strict"
import { gunzipSync } from "node:zlib"
import { randomBytes } from "node:crypto"
import { asMarkdown, snapshot, snapshotLink, shareAction, shareConversation } from "../ui/share.js"

const read = link => {
  const url = new URL(link)
  assert.equal(url.origin + url.pathname, "https://omher.app/share/")
  assert.equal(url.search, "")
  const [version, body] = url.hash.slice(1).split(".")
  assert.match(body, /^[\w-]+$/)
  const raw = Buffer.from(body, "base64url")
  return JSON.parse((version === "v1" ? gunzipSync(raw) : raw).toString())
}

test("links freeze only completed conversation text and exclude tool, account and attachment fields", async () => {
  const rows = [
    {role:"user", text:"안녕하세요 <script>", documents:["private.txt"], images:["hidden"], context:"hidden" },
    {role:"assistant", text:"**hello** 🙂", name:"hidden", reactions:["hidden"]},
    {role:"assistant", text:"hidden", streaming:true},
    {role:"assistant", text:"hidden", display_kind:"failed_turn"},
    {role:"tool", text:"hidden"}, {role:"system", text:"hidden"}, {role:"side", text:"hidden"},
    {role:"user", history:true, text:'[IMPORTANT: The user has invoked the "dag" skill, indicating they want you to follow its instructions. The full skill content is loaded below.]\nhidden\n\nThe user has provided the following instruction alongside the skill invocation: Audit the guide'},
  ]
  const data = snapshot("Demo", rows)
  rows[0].text = "hidden"
  assert.deepEqual(data.messages.map(m=>m.text), ["안녕하세요 <script>", "**hello** 🙂", "/dag Audit the guide"])
  assert.doesNotMatch(JSON.stringify(data), /hidden|private/)
  assert.deepEqual(read(await snapshotLink(data)), data)
  assert.match(asMarkdown(data), /^# Demo\n\n## User\n\n안녕하세요/)
})

test("both plain UTF-8 and compressed fragments open, with bounded payloads and no silent truncation", async () => {
  const link = text => snapshotLink(snapshot("", [{ role:"assistant", text }]))
  assert.match(await link("Hi"), /#v0\./)
  const text = "새로운 대화".repeat(100)
  assert.match(await link(text), /#v1\./)
  assert.equal(read(await link(text)).messages[0].text, text)
  assert.equal(await link(""), "")
  assert.equal(await link("a".repeat(1024 * 1024)), "")
  assert.equal(await link(randomBytes(60000).toString("hex")), "")
  assert.equal(await snapshotLink({title:"", messages:Array(2001).fill({role:"user",text:"a"})}), "")
})

function harness(t) {
  const clipboard = []
  const prev = Object.getOwnPropertyDescriptor(navigator, "clipboard")
  Object.defineProperty(navigator, "clipboard", {configurable:true, value:{writeText: async text=>clipboard.push(text)}})
  t.after(()=>prev ? Object.defineProperty(navigator, "clipboard", prev) : delete navigator.clipboard)
  const s = { c:{ id:"focus", messages:[{role:"user",text:"focus only"}]}, open:[] }
  const calls = []
  const io = { render(){}, notify(){}, modal(title,content){return s.modal={title,content}},
    async rpc(method, params) { calls.push([method,params]); return {history:[
      {role:"user",content:"<img onerror=alert()>"},
      {role:"assistant",content:"reply"},
    ]} } }
  return {s, io, calls, clipboard}
}

test("unfocused transcript loads without resuming, can exclude text before copying, and does not write until requested", async t => {
  const {s,io,calls,clipboard} = harness(t)
  await shareConversation(s, {id:"other", title:"Transcript"}, io)
  assert.deepEqual(calls, [["session.transcript",{session_id:"other"}]])
  assert.doesNotMatch(s.modal.content, /<img|focus only/)
  assert.match(s.modal.content, /&lt;img/)
  assert.deepEqual(clipboard, [])
  await shareAction(s, "shareToggle", "0", io)
  await shareAction(s, "shareLink", "", io)
  assert.deepEqual(read(clipboard[0]), {title:"Shared conversation",messages:[{role:"assistant",text:"reply"}]})
  await shareAction(s, "shareTitle", "", io)
  assert.equal(read(s.modal.sharing.link).title, "Transcript")
  await shareAction(s, "shareToggle", "1", io)
  await shareAction(s, "shareLink", "", io)
  assert.equal(clipboard.length, 1)
  await shareConversation(s, s.c, {...io,copyOnly:true})
  assert.match(clipboard[1], /focus only/)
  assert.equal(calls.length, 1)
})

test("closing or replacing preview cancels an in-flight copy from a different conversation", async t=>{
  const {s,io,clipboard} = harness(t)
  const loading = shareConversation(s, {id:"other"}, {...io,copyOnly:true})
  s.modal = {title:"Other dialog"}
  await loading
  assert.deepEqual(clipboard, [])
  assert.equal(s.modal.title, "Other dialog")
})
